import argparse, json, os, re, subprocess, sys, time
from collections import Counter, defaultdict
from pathlib import Path
from google import genai
from google.genai import types

ROOT = Path(__file__).resolve().parent.parent
DATA, CHAPS, SCRIPTS = ROOT / "data", ROOT / "data" / "chapters", ROOT / "scripts"
GLOSSARY, REPORT = DATA / "glossary.json", DATA / "audit_report.json"

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
UP = "A-ZÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚĂĐĨŨƠƯẠẢẤẦẨẪẬẮẰẲẴẶẸẺẼỀỀỂỄỆỈỊỌỎỐỒỔỖỘỚỜỞỠỢỤỦỨỪỬỮỰỲỴÝỶỸ"
LO = "a-zàáâãèéêìíòóôõùúăđĩũơưạảấầẩẫậắằẳẵặẹẻẽềềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵýỷỹ"
PROPER_RE = re.compile(rf"\b[{UP}][{LO}]+(?:\s+[{UP}][{LO}]+){{1,3}}\b")
PART_MAP = {"thượng": 1, "trung": 2, "hạ": 3}
MAX_APPLY_SEC = 22 * 60

STOP_FIRST = {
    "Nhưng", "Khi", "Thấy", "Còn", "Lúc", "Trong", "Tại", "Sau", "Bởi", "Tuy", "Thế",
    "Cho", "Ngay", "Cùng", "Đúng", "Không", "Chỉ", "Mà", "Nếu", "Dù", "Cả", "Tất",
    "Một", "Hơn", "Ngoài", "Mặt", "Đồng", "Tiếp", "Cuối", "Đột", "Bỗng", "Và", "Hay",
    "Hoặc", "Vì", "Do", "Để", "Với", "Về", "Từ", "Đến", "Qua", "Lên", "Xuống", "Ra",
    "Vào", "Lại", "Đã", "Đang", "Sẽ", "Cũng", "Vẫn", "Đều", "Rất", "Quá", "Thật",
    "Chính", "Mỗi", "Mọi", "Các", "Những", "Người", "Tên", "Gã", "Hắn", "Y", "Nàng",
    "Cô", "Anh", "Ông", "Bà", "Lão", "Tiểu", "Đại", "Chương", "Phần", "Tập", "Quyển",
    "Hai", "Ba", "Bốn", "Năm", "Sáu", "Bảy", "Tám", "Chín", "Mười", "Trăm", "Nghìn", "Vạn"
}

KNOWN_FIXES = {
    "Trương Yết": "Trương Dịch",
    "Trương Dìch": "Trương Dịch",
    "Trương Lịch": "Trương Dịch",
    "Trương Tịch": "Trương Dịch",
    "Sáng Thế Khí": "Sáng Thế Kỷ",
    "Sáng thế khí": "Sáng Thế Kỷ",
    "Sáng Thế Ký": "Sáng Thế Kỷ",
    "Sáng thế ký": "Sáng Thế Kỷ",
    "Đu Wa": "Đỗ Oa",
}


class StopBatch(Exception):
    pass


def safe_json_loads(txt):
    s = (txt or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I).strip()
    try:
        return json.loads(s)
    except Exception:
        m = re.search(r"\{.*\}", s, flags=re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
        return {}


def load_all_chapters():
    items = []
    for p in CHAPS.glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            num = int(d.get("number") or p.stem)
            items.append((num, p, d))
        except Exception as e:
            print(f"[Cảnh báo] Bỏ qua file lỗi {p.name}: {e}")
    items.sort(key=lambda x: x[0])
    return items


def parse_chapter_title(num, title):
    raw = re.sub(r"^(?:(?:chương|chuong|第)\s*\d+\s*(?:chương|章)?\s*[:：.\-–—]*\s*)+", "", (title or "").strip(), flags=re.I).strip()
    m_par = re.search(r"[\(（【]\s*(\d+)\s*[\)）】]\s*$", raw)
    if m_par and 1 <= int(m_par.group(1)) <= 30:
        return raw[:m_par.start()].strip(), int(m_par.group(1))
    m_tth = re.search(r"[\(（【]?\s*(Thượng|Trung|Hạ)\s*[\)）】]?\s*$", raw, flags=re.I)
    if m_tth:
        return raw[:m_tth.start()].strip(), PART_MAP[m_tth.group(1).lower()]
    m_num = re.search(r"(?:^|\s|[-–—:：])(\d+)\s*$", raw)
    if m_num and 1 <= int(m_num.group(1)) <= 20:
        base = raw[:m_num.start()].strip(" -–—:：")
        if base:
            return base, int(m_num.group(1))
    return raw, None


def norm_key(s):
    return re.sub(r"[^\w\s]", "", (s or "").lower()).strip()


def pick_best_casing(names):
    def score(s):
        words = s.split()
        caps = sum(1 for w in words if w and w[0].isupper())
        return (caps, len(s))
    return max(names, key=score)


class AIPool:
    def __init__(self, keys):
        self.pool = self._build_pool(keys)
        self.idx = 0

    def _build_pool(self, keys):
        skip = ("embedding", "imagen", "image", "omni", "veo", "aqa", "tts", "audio", "robotics", "computer-use", "deep-research", "gemma", "vision", "live")
        pool = []
        for ki, key in enumerate(keys, 1):
            c = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=75_000))
            found = []
            try:
                for m in c.models.list():
                    n = getattr(m, "name", "") or ""
                    acts = getattr(m, "supported_actions", None) or []
                    if n and not any(k in n.lower() for k in skip) and (not acts or "generateContent" in acts):
                        found.append(n)
            except Exception as e:
                print(f"[Cảnh báo] Key#{ki} không liệt kê được model: {str(e)[:120]}")
            rank = lambda x: 0 if "pro" in x.lower() else 1 if ("3.6-flash" in x.lower() or "3.5-flash" in x.lower()) else 2 if ("flash" in x.lower() and "lite" not in x.lower()) else 3 if "lite" in x.lower() else 4
            cands = list(dict.fromkeys(sorted(found, key=rank) + ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-flash-latest"]))[:8]
            ok, bak = [], []
            for m_name in cands:
                try:
                    r = c.models.generate_content(model=m_name, contents="OK", config=types.GenerateContentConfig(max_output_tokens=5))
                    if r and (r.text or "").strip():
                        ok.append(m_name)
                        if len(ok) >= 4:
                            break
                except Exception as e:
                    short = str(e).replace("\n", " ")[:120]
                    if any(k in short.lower() for k in ("503", "unavailable", "high demand", "timeout")):
                        bak.append(m_name)
            for m_name in (ok + [m for m in bak if m not in ok][:2]):
                pool.append((c, f"Key#{ki}", m_name))
        if pool:
            print("[AI Pool] Sẵn sàng:", ", ".join(f"{k}:{m}" for _, k, m in pool))
        else:
            print("[Cảnh báo] Không có model Gemini nào khả dụng lúc này.")
        return pool

    def ask_json(self, prompt, temp=0.1):
        cfg = types.GenerateContentConfig(temperature=temp, response_mime_type="application/json")
        tried = 0
        while self.pool:
            c, k_lbl, m_name = self.pool[self.idx % len(self.pool)]
            for i in range(1, 3):
                try:
                    r = c.models.generate_content(model=m_name, contents=prompt, config=cfg)
                    return safe_json_loads(r.text or "{}")
                except Exception as e:
                    short = str(e).replace("\n", " ")[:130]
                    msg = short.lower()
                    if any(k in msg for k in ("429", "resource_exhausted", "quota")):
                        if i == 1 and "day" not in msg and "limit: 0" not in msg:
                            time.sleep(12)
                            continue
                        print(f"  [Hết quota] Bỏ {k_lbl}:{m_name}")
                        self.pool.pop(self.idx % len(self.pool))
                        if self.pool:
                            self.idx %= len(self.pool)
                        break
                    if any(k in msg for k in ("503", "500", "502", "504", "unavailable", "high demand", "overloaded", "timeout", "timed out", "deadline", "connection")):
                        if i < 2:
                            time.sleep(6)
                            continue
                        tried += 1
                        if tried >= len(self.pool):
                            raise StopBatch(f"Quá tải/timeout: {short}")
                        self.idx = (self.idx + 1) % len(self.pool)
                        break
                    if i == 2:
                        raise
                    time.sleep(3)
        raise StopBatch("Hết hạn mức toàn bộ model.")


def build_replacer(replacements):
    clean = {k.strip(): v.strip() for k, v in replacements.items() if k.strip() and v.strip() and k.strip() != v.strip()}
    if not clean:
        return None, {}
    ordered = sorted(clean.keys(), key=len, reverse=True)
    pat = re.compile(r"(?<![^\W\d_])(?:" + "|".join(re.escape(k) for k in ordered) + r")(?![^\W\d_])")
    return pat, clean


def run_audit(chapters):
    print(f"[Audit] Đang quét sâu toàn bộ {len(chapters)} chương thực tế trong kho...")
    counts = Counter()
    first_seen = {}
    hanzi_titles = []
    hanzi_content_chaps = 0
    hanzi_content_paras = 0

    # Đếm tên riêng + đếm các cụm chữ Hán sót
    known_hits = Counter()
    known_pats = {k: re.compile(r"(?<![^\W\d_])" + re.escape(k) + r"(?![^\W\d_])") for k in KNOWN_FIXES}

    for num, _, d in chapters:
        title = d.get("title", "")
        content = d.get("content", "")
        if CJK_RE.search(title):
            hanzi_titles.append((num, title))
        c_paras = [p for p in content.split("\n\n") if CJK_RE.search(p)]
        if c_paras:
            hanzi_content_chaps += 1
            hanzi_content_paras += len(c_paras)

        base, _ = parse_chapter_title(num, title)
        full_txt = f"{base}\n{content}"
        for k, kp in known_pats.items():
            hits = len(kp.findall(full_txt))
            if hits:
                known_hits[k] += hits

        for m in PROPER_RE.finditer(full_txt):
            phrase = m.group(0).strip()
            if phrase.split()[0] in STOP_FIRST:
                continue
            counts[phrase] += 1
            if phrase not in first_seen:
                first_seen[phrase] = num

    print(f"[Audit] Phát hiện {len(hanzi_titles)} tiêu đề sót chữ Hán và {hanzi_content_paras} đoạn nội dung sót chữ Hán (ở {hanzi_content_chaps} chương).")

    keys = [k.strip() for k in re.split(r"[\s,;]+", os.environ["GEMINI_API_KEY"]) if k.strip()]
    ai = AIPool(keys)

    # 1. Quét TOÀN BỘ 3.310+ tiêu đề theo từng lô 200 chương (gối đầu 8 chương để không đứt cụm)
    title_fixes = {}
    if ai.pool:
        win, step = 200, 192
        total = len(chapters)
        for start in range(0, total, step):
            end = min(total, start + win)
            batch = chapters[start:end]
            lines = [f"{num}: {d.get('title', '')}" for num, _, d in batch]
            prompt_t = (
                "Bạn là biên tập viên rà soát tiêu đề tiểu thuyết 'Toàn Cầu Băng Phong: Ta Chế Tạo Phòng An Toàn Tận Thế'.\n"
                "Xem danh sách tiêu đề các chương liên tiếp bên dưới và CHỈ xuất những chương bị 1 trong 3 lỗi sau:\n"
                "1. Còn sót chữ Hán (ví dụ '歐塔塔1', 'Cốc thần thụ课'): dịch sang tiếng Việt chuẩn, khớp tên với các chương kế bên.\n"
                "2. Cụm chương liên tiếp cùng một tên gốc nhưng bị dịch lệch từ/khác kiểu hoặc chương đầu cụm bị mất số (ví dụ: 'Đăng đỉnh hạng nhất' + 'Đăng đỉnh đệ nhất (1)(2)' -> thống nhất thành 'Đăng Đỉnh Đệ Nhất (1)(2)(3)'; 'Dạ Ma Binh Đội' + 'Đội binh Dạ Ma (2)' + 'Đội quân Dạ Ma (3)' -> 'Đội Quân Dạ Ma (1)(2)(3)'; 'Đỗ Oa' + 'Đu Wa (1)(2)' -> 'Đỗ Oa (1)(2)(3)'; 'Sáng thế ký (1)(2)' + 'Sáng Thế Khí (3)' -> 'Sáng Thế Kỷ (1)(2)(3)').\n"
                "3. Lỗi dịch sai âm Hán-Việt rõ ràng ở tiêu đề.\n"
                "QUY TẮC: Đánh số cụm đúng chuẩn 'Chương <số>: <Tên Chuẩn> (1)', '(2)', '(3)'. KHÔNG xuất các chương đã chuẩn và không có lỗi.\n"
                "Trả về DUY NHẤT JSON: {\"fixes\": {\"3248\": \"Chương 3248: Sáng Thế Kỷ (1)\"}}\n\n"
                + "\n".join(lines)
            )
            try:
                res = ai.ask_json(prompt_t, temp=0.1)
                fixes = res.get("fixes") or {}
                batch_nums = {num for num, _, _ in batch}
                safe_min = batch[0][0] if start == 0 else batch[min(3, len(batch) - 1)][0]
                for k_str, new_t in fixes.items():
                    try:
                        kn = int(k_str)
                    except Exception:
                        continue
                    if kn in batch_nums and isinstance(new_t, str) and new_t.strip():
                        if kn >= safe_min or str(kn) not in title_fixes:
                            title_fixes[str(kn)] = new_t.strip()
                print(f"  [Quét tiêu đề {batch[0][0]}-{batch[-1][0]}] Bắt được {len(fixes)} chương cần sửa.")
            except StopBatch as sb:
                print(f"  [Cảnh báo] Dừng quét tiêu đề tại ch.{batch[0][0]}: {sb}")
                break
            except Exception as e:
                print(f"  [Cảnh báo] Lỗi lô tiêu đề {batch[0][0]}-{batch[-1][0]}: {str(e)[:120]}")
            time.sleep(0.8)

    # 2. Quét sâu lỗi dịch lệch tên riêng / thuật ngữ trên top 1.500 cụm (chia 3 lô)
    reps, notes = {}, {}
    for k, hits in known_hits.items():
        reps[k] = KNOWN_FIXES[k]
        notes[k] = f"Lỗi đã xác nhận, xuất hiện {hits} lần."

    frequent = [(p, cnt, first_seen[p]) for p, cnt in counts.most_common() if cnt >= 3]
    by_first = defaultdict(list)
    for p, cnt, fs in frequent[:1500]:
        by_first[p.split()[0]].append((p, cnt, fs))

    grouped_lines = []
    for k in sorted(by_first.keys(), key=lambda x: -len(by_first[x])):
        items_str = "; ".join(f"{p} ({cnt} lần, từ ch.{fs})" for p, cnt, fs in by_first[k][:25])
        grouped_lines.append(f"- Nhóm '{k}': {items_str}")

    if ai.pool:
        chunk_sz = 100
        for i in range(0, min(len(grouped_lines), 300), chunk_sz):
            part_lines = grouped_lines[i : i + chunk_sz]
            prompt_terms = (
                "Bạn là biên tập viên rà soát lỗi dịch thuật tiểu thuyết 'Toàn Cầu Băng Phong: Ta Chế Tạo Phòng An Toàn Tận Thế' (nhân vật chính: Trương Dịch - 張奕).\n"
                "Tìm TẤT CẢ các cặp/nhóm tên riêng, địa danh, dị năng, tổ chức bị dịch KHÔNG NHẤT QUÁN hoặc SAI ÂM HÁN-VIỆT (ví dụ: 'Trương Lịch'/'Trương Yết' -> 'Trương Dịch', 'Sáng Thế Khí'/'Sáng thế ký' -> 'Sáng Thế Kỷ', 'Đu Wa' -> 'Đỗ Oa', 'Biên Quân Võ' -> 'Biên Quân Vũ', 'Ô Mễ Gia' -> 'Omega').\n"
                "QUAN TRỌNG: Không gộp 2 nhân vật khác nhau thật, không thay từ ngắn chung chung.\n"
                "Trả về DUY NHẤT JSON: {\"text_replacements\": {\"Sai\": \"Chuẩn\"}, \"notes\": {\"Sai\": \"Lý do ngắn\"}}\n\n"
                + "\n".join(part_lines)
            )
            try:
                res = ai.ask_json(prompt_terms, temp=0.1)
                for k, v in (res.get("text_replacements") or {}).items():
                    if k and v and k != v and len(k) >= 4:
                        reps.setdefault(k, v)
                for k, v in (res.get("notes") or {}).items():
                    notes.setdefault(k, v)
            except StopBatch as sb:
                print(f"  [Cảnh báo] Dừng quét thuật ngữ: {sb}")
                break
            except Exception as e:
                print(f"  [Cảnh báo] Lỗi lô thuật ngữ: {str(e)[:120]}")
            time.sleep(0.8)

    report_data = {
        "total_chapters_scanned": len(chapters),
        "hanzi_titles_found": len(hanzi_titles),
        "hanzi_content_chapters_found": hanzi_content_chaps,
        "hanzi_content_paragraphs_found": hanzi_content_paras,
        "instructions": "Kiểm tra text_replacements và title_fixes. Xóa dòng không muốn sửa hoặc thêm cặp mới, lưu rồi chạy mode=apply. Khi chạy apply, hệ thống sẽ tự dịch sạch toàn bộ chữ Hán sót ở cả tiêu đề lẫn nội dung.",
        "text_replacements": reps,
        "replacement_notes": notes,
        "title_fixes": dict(sorted(title_fixes.items(), key=lambda x: int(x[0]))),
        "sample_hanzi_titles": [{"num": n, "title": t} for n, t in hanzi_titles[:30]],
    }
    REPORT.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[Audit] Xong! Lưu tại {REPORT}: {len(reps)} cặp từ vựng, {len(title_fixes)} tiêu đề sửa, {hanzi_content_paras} đoạn nội dung sót chữ Hán sẽ được dịch tự động khi apply.")


def fix_remaining_hanzi(chapters, glos, t0):
    keys = [k.strip() for k in re.split(r"[\s,;]+", os.environ.get("GEMINI_API_KEY", "")) if k.strip()]
    chap_by_num = {num: d for num, _, d in chapters}

    hanzi_t_nums = [num for num, _, d in chapters if CJK_RE.search(d.get("title", ""))]
    hanzi_paras = []
    for num, _, d in chapters:
        paras = d.get("content", "").split("\n\n")
        for pi, p in enumerate(paras):
            if CJK_RE.search(p):
                hanzi_paras.append((num, pi, p))

    if not hanzi_t_nums and not hanzi_paras:
        print("[Hanzi] Không còn chữ Hán sót trong kho chương.")
        return 0, 0

    print(f"[Hanzi] Còn {len(hanzi_t_nums)} tiêu đề và {len(hanzi_paras)} đoạn nội dung dính chữ Hán -> bắt đầu dịch sạch...")
    ai = AIPool(keys)
    if not ai.pool:
        return 0, 0

    terms_hint = ", ".join(f"{k}={v}" for k, v in list(glos.get("terms", {}).items())[-120:]) or "張奕=Trương Dịch"
    t_fixed, p_fixed = 0, 0

    # 1. Dịch sạch mọi tiêu đề còn dính chữ Hán (gửi kèm tiêu đề chương trước/sau)
    for i in range(0, len(hanzi_t_nums), 20):
        if time.monotonic() - t0 > MAX_APPLY_SEC:
            break
        batch = hanzi_t_nums[i : i + 20]
        ctx_lines = []
        for num in batch:
            prev_t = chap_by_num.get(num - 1, {}).get("title", "")
            next_t = chap_by_num.get(num + 1, {}).get("title", "")
            cur_t = chap_by_num[num].get("title", "")
            ctx_lines.append(f"- Chương {num}: '{cur_t}' (trước: '{prev_t}' | sau: '{next_t}')")
        prompt = (
            "Dịch sạch hoàn toàn chữ Hán trong các tiêu đề chương truyện dưới đây sang tiếng Việt chuẩn, đồng nhất tên với chương trước/sau.\n"
            f"Từ điển: {terms_hint}\n"
            "Trả về JSON: {\"titles\": {\"3285\": \"Chương 3285: Ô Tháp Tháp (1)\"}}\n\n"
            + "\n".join(ctx_lines)
        )
        try:
            res = ai.ask_json(prompt, temp=0.1)
            for k_str, nt in (res.get("titles") or {}).items():
                kn = int(k_str)
                if kn in chap_by_num and isinstance(nt, str) and nt.strip() and not CJK_RE.search(nt):
                    chap_by_num[kn]["title"] = nt.strip()
                    t_fixed += 1
        except StopBatch as sb:
            print(f"[Hanzi] Tạm dừng dịch tiêu đề do hết quota/quá tải: {sb}")
            return t_fixed, p_fixed
        except Exception as e:
            print(f"[Hanzi] Lỗi lô tiêu đề: {str(e)[:120]}")
        time.sleep(0.6)

    # 2. Dịch sạch các đoạn nội dung còn sót chữ Hán
    para_updates = defaultdict(dict)
    for i in range(0, len(hanzi_paras), 15):
        if time.monotonic() - t0 > MAX_APPLY_SEC:
            print("[Hanzi] Đạt ngưỡng 22 phút -> lưu an toàn các đoạn đã dịch xong.")
            break
        batch = hanzi_paras[i : i + 15]
        payload = {f"{num}_{pi}": txt for num, pi, txt in batch}
        prompt = (
            "Dưới đây là các đoạn văn bản tiếng Việt trong tiểu thuyết bị sót chữ Trung Quốc (chữ Hán).\n"
            "Hãy dịch TOÀN BỘ các chữ Hán bị sót sang tiếng Việt tự nhiên, khớp ngữ cảnh và giữ nguyên phần tiếng Việt xung quanh. Kết quả KHÔNG ĐƯỢC còn bất kỳ chữ Hán nào.\n"
            f"Từ điển: {terms_hint}\n"
            "Trả về DUY NHẤT JSON với đúng các khóa đã cho: {\"id\": \"đoạn văn tiếng Việt hoàn chỉnh\"}\n\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        try:
            res = ai.ask_json(prompt, temp=0.1)
            for num, pi, orig in batch:
                key = f"{num}_{pi}"
                fixed = res.get(key)
                if isinstance(fixed, str) and fixed.strip() and len(fixed) >= max(5, int(len(orig) * 0.4)):
                    if len(CJK_RE.findall(fixed)) < len(CJK_RE.findall(orig)):
                        para_updates[num][pi] = fixed.strip()
                        p_fixed += 1
        except StopBatch as sb:
            print(f"[Hanzi] Tạm dừng dịch nội dung do hết quota/quá tải: {sb}")
            break
        except Exception as e:
            print(f"[Hanzi] Lỗi lô đoạn nội dung {i}: {str(e)[:120]}")
        time.sleep(0.7)

    for num, umap in para_updates.items():
        paras = chap_by_num[num].get("content", "").split("\n\n")
        for pi, new_p in umap.items():
            if pi < len(paras):
                paras[pi] = new_p
        chap_by_num[num]["content"] = "\n\n".join(paras)

    print(f"[Hanzi] Đã dịch sạch {t_fixed} tiêu đề và {p_fixed}/{len(hanzi_paras)} đoạn nội dung dính chữ Hán.")
    return t_fixed, p_fixed


def run_apply(chapters):
    t0 = time.monotonic()
    print(f"[Apply] Bắt đầu sửa hàng loạt trên toàn bộ {len(chapters)} chương thực tế...")
    rep_data = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {}
    glos = json.loads(GLOSSARY.read_text(encoding="utf-8")) if GLOSSARY.exists() else {"genre": "Tiểu thuyết tận thế, dị năng, sinh tồn", "style_rules": [], "terms": {}}

    # Gộp cặp từ sửa từ báo cáo mới + post_fix cũ
    merged_reps = dict(glos.get("post_fix_terms", {}))
    merged_reps.update(rep_data.get("text_replacements", {}))
    pat, clean_reps = build_replacer(merged_reps)

    # Hỗ trợ cả định dạng title_fixes mới và series_title_fixes cũ
    manual_title_map = {}
    for k_num, new_t in (rep_data.get("title_fixes") or {}).items():
        manual_title_map[int(k_num)] = new_t.strip()
    for grp in rep_data.get("series_title_fixes", []):
        for k_num, new_t in (grp.get("chapters") or {}).items():
            manual_title_map[int(k_num)] = new_t.strip()

    # Bước 1: Áp dụng sửa tiêu đề từ báo cáo + thay thế từ vựng
    text_changed_files = 0
    for num, _, d in chapters:
        orig_t, orig_c = d.get("title", ""), d.get("content", "")
        nt = manual_title_map.get(num, orig_t)
        nc = orig_c
        if pat:
            nt = pat.sub(lambda m: clean_reps[m.group(0)], nt)
            nc = pat.sub(lambda m: clean_reps[m.group(0)], nc)
        if nt != orig_t or nc != orig_c:
            d["title"], d["content"] = nt, nc
            text_changed_files += 1

    # Bước 2: Dịch sạch 100% chữ Hán còn sót ở tiêu đề và nội dung
    fix_remaining_hanzi(chapters, glos, t0)

    # Chạy lại hậu kỳ 1 lượt trên text vừa dịch chữ Hán
    if pat:
        for _, _, d in chapters:
            d["title"] = pat.sub(lambda m: clean_reps[m.group(0)], d.get("title", ""))
            d["content"] = pat.sub(lambda m: clean_reps[m.group(0)], d.get("content", ""))

    # Bước 3: Chuẩn hóa toàn bộ cụm chương liền kề trùng tên về dạng Tên Chương (1), (2), (3)...
    parsed = []
    for num, p, d in chapters:
        base, part = parse_chapter_title(num, d.get("title", ""))
        parsed.append({"num": num, "path": p, "data": d, "base": base, "part": part})

    title_fixed_count = 0
    i = 0
    while i < len(parsed):
        j = i + 1
        k0 = norm_key(parsed[i]["base"])
        while j < len(parsed) and k0 and norm_key(parsed[j]["base"]) == k0:
            j += 1
        if j - i >= 2:
            group = parsed[i:j]
            best_name = pick_best_casing([x["base"] for x in group])
            for idx, item in enumerate(group, 1):
                final_t = f"Chương {item['num']}: {best_name} ({idx})"
                if item["data"].get("title") != final_t:
                    item["data"]["title"] = final_t
                    title_fixed_count += 1
        else:
            item = parsed[i]
            clean_single = f"Chương {item['num']}: {item['base']}" if item["part"] == 1 else f"Chương {item['num']}: {item['base']}" + (f" ({item['part']})" if item["part"] else "")
            if item["data"].get("title") != clean_single:
                item["data"]["title"] = clean_single
                title_fixed_count += 1
        i = j

    for _, p, d in chapters:
        p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

    glos.setdefault("post_fix_terms", {})
    glos["post_fix_terms"].update(clean_reps)
    glos.setdefault("terms", {})
    glos["terms"].setdefault("張奕", "Trương Dịch")
    glos["terms"].setdefault("創世紀", "Sáng Thế Kỷ")
    GLOSSARY.write_text(json.dumps(glos, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[Apply] Hoàn tất! Đã sửa từ vựng ở {text_changed_files} chương, chuẩn hóa tiêu đề ở {title_fixed_count} chương.")
    subprocess.run([sys.executable, str(SCRIPTS / "build_site_and_epub.py")], check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["audit", "apply"], required=True)
    args = ap.parse_args()
    chapters = load_all_chapters()
    if not chapters:
        raise RuntimeError("Không tìm thấy file chương nào trong data/chapters/.")
    if args.mode == "audit":
        run_audit(chapters)
    else:
        run_apply(chapters)


if __name__ == "__main__":
    main()