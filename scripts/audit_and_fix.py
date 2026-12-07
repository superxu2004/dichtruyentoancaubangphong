import argparse, json, os, re, subprocess, sys, time
from collections import Counter, defaultdict
from pathlib import Path
from google import genai
from google.genai import types

ROOT = Path(__file__).resolve().parent.parent
DATA, CHAPS, SCRIPTS = ROOT / "data", ROOT / "data" / "chapters", ROOT / "scripts"
GLOSSARY, REPORT, MORE_FLAG = DATA / "glossary.json", DATA / "audit_report.json", ROOT / ".has_more_hanzi"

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


class QuotaExhausted(Exception):
    pass


class BatchTimeout(Exception):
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


def split_sentences_keep_sep(text):
    parts, last = [], 0
    for m in re.finditer(r'[.!?…]["”\'’]?\s+', text):
        parts.append(text[last:m.end()])
        last = m.end()
    if last < len(text):
        parts.append(text[last:])
    return parts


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
    def __init__(self, keys, prefer_fast=False):
        self.prefer_fast = prefer_fast
        self.pool = self._build_pool(keys)
        self.idx = 0

    def _make_cfg(self, temp=0.1, json_mode=True, no_think=False, max_tokens=None):
        kw = {"temperature": temp}
        if json_mode:
            kw["response_mime_type"] = "application/json"
        if max_tokens:
            kw["max_output_tokens"] = max_tokens
        tc = getattr(types, "ThinkingConfig", None)
        if no_think and tc is not None:
            kw["thinking_config"] = tc(thinking_budget=0)
        return types.GenerateContentConfig(**kw)

    def _build_pool(self, keys):
        skip = ("embedding", "imagen", "image", "omni", "veo", "aqa", "tts", "audio", "robotics", "computer-use", "deep-research", "gemma", "vision", "live")
        pool = []
        for ki, key in enumerate(keys, 1):
            c = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=90_000))
            found = []
            try:
                for m in c.models.list():
                    n = getattr(m, "name", "") or ""
                    acts = getattr(m, "supported_actions", None) or []
                    if n and not any(k in n.lower() for k in skip) and (not acts or "generateContent" in acts):
                        found.append(n)
            except Exception as e:
                print(f"[Cảnh báo] Key#{ki} không liệt kê được model: {str(e)[:120]}")

            if self.prefer_fast:
                rank = lambda x: (
                    0 if "lite" in x.lower()
                    else 1 if ("3.8-flash" in x.lower() or "3.6-flash" in x.lower() or "3.5-flash" in x.lower())
                    else 2 if "flash" in x.lower()
                    else 3 if "pro" in x.lower()
                    else 4
                )
            else:
                rank = lambda x: (
                    0 if "pro" in x.lower()
                    else 1 if ("lite" not in x.lower() and ("3.8-flash" in x.lower() or "3.6-flash" in x.lower() or "3.5-flash" in x.lower()))
                    else 2 if ("lite" not in x.lower() and "flash" in x.lower())
                    else 3 if "lite" in x.lower()
                    else 4
                )

            cands = list(dict.fromkeys(sorted(found, key=rank) + ["gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-flash-latest"]))[:8]
            ok, bak = [], []
            for m_name in cands:
                use_no_think = False
                passed = False
                for try_nt in (True, False):
                    try:
                        r = c.models.generate_content(
                            model=m_name,
                            contents="OK",
                            config=self._make_cfg(json_mode=False, no_think=try_nt, max_tokens=5),
                        )
                        if r and (r.text or "").strip():
                            use_no_think = try_nt
                            passed = True
                            break
                    except Exception as e:
                        short = str(e).replace("\n", " ")[:120]
                        low = short.lower()
                        if try_nt and any(k in low for k in ("thinking", "budget", "invalid_argument", "400")):
                            continue
                        if any(k in low for k in ("503", "unavailable", "high demand", "timeout")):
                            bak.append((m_name, False))
                        break
                if passed:
                    ok.append((m_name, use_no_think))
                    if len(ok) >= 4:
                        break
            seen_m = {m for m, _ in ok}
            for m_name, nt in (ok + [(m, n) for m, n in bak if m not in seen_m][:2]):
                pool.append((c, f"Key#{ki}", m_name, nt))

        if pool:
            print("[AI Pool] Sẵn sàng:", ", ".join(f"{k}:{m}{'(nhanh)' if nt else ''}" for _, k, m, nt in pool))
        else:
            print("[Cảnh báo] Không có model Gemini nào khả dụng lúc này.")
        return pool

    def ask_json(self, prompt, temp=0.1):
        tried = 0
        while self.pool:
            c, k_lbl, m_name, nt = self.pool[self.idx % len(self.pool)]
            cfg = self._make_cfg(temp=temp, json_mode=True, no_think=nt)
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
                            time.sleep(15)
                            continue
                        tried += 1
                        if tried >= len(self.pool):
                            raise BatchTimeout(f"Quá tải/timeout: {short}")
                        self.idx = (self.idx + 1) % len(self.pool)
                        break
                    if i == 2:
                        raise
                    time.sleep(3)
        raise QuotaExhausted("Hết hạn mức toàn bộ model.")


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
    ai = AIPool(keys, prefer_fast=False)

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
                "1. Còn sót chữ Hán: dịch sang tiếng Việt chuẩn, khớp tên với các chương kế bên.\n"
                "2. Cụm chương liên tiếp cùng một tên gốc nhưng bị dịch lệch từ/khác kiểu hoặc chương đầu cụm bị mất số.\n"
                "3. Lỗi dịch sai âm Hán-Việt rõ ràng ở tiêu đề.\n"
                "QUY TẮC: Đánh số cụm đúng chuẩn 'Chương <số>: <Tên Chuẩn> (1)', '(2)', '(3)'. KHÔNG xuất các chương đã chuẩn.\n"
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
            except QuotaExhausted as qe:
                print(f"  [Cảnh báo] Dừng quét tiêu đề tại ch.{batch[0][0]}: {qe}")
                break
            except Exception as e:
                print(f"  [Cảnh báo] Bỏ qua lô tiêu đề {batch[0][0]}-{batch[-1][0]}: {str(e)[:120]}")
            time.sleep(0.5)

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
        for i in range(0, min(len(grouped_lines), 300), 100):
            part_lines = grouped_lines[i : i + 100]
            prompt_terms = (
                "Bạn là biên tập viên rà soát lỗi dịch thuật tiểu thuyết 'Toàn Cầu Băng Phong: Ta Chế Tạo Phòng An Toàn Tận Thế' (nhân vật chính: Trương Dịch - 張奕).\n"
                "Tìm TẤT CẢ các cặp/nhóm tên riêng, địa danh, dị năng, tổ chức bị dịch KHÔNG NHẤT QUÁN hoặc SAI ÂM HÁN-VIỆT.\n"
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
            except QuotaExhausted as qe:
                print(f"  [Cảnh báo] Dừng quét thuật ngữ: {qe}")
                break
            except Exception as e:
                print(f"  [Cảnh báo] Lỗi lô thuật ngữ: {str(e)[:120]}")
            time.sleep(0.5)

    report_data = {
        "total_chapters_scanned": len(chapters),
        "hanzi_titles_found": len(hanzi_titles),
        "hanzi_content_chapters_found": hanzi_content_chaps,
        "hanzi_content_paragraphs_found": hanzi_content_paras,
        "instructions": "Kiểm tra text_replacements và title_fixes rồi chạy mode=apply.",
        "text_replacements": reps,
        "replacement_notes": notes,
        "title_fixes": dict(sorted(title_fixes.items(), key=lambda x: int(x[0]))),
        "sample_hanzi_titles": [{"num": n, "title": t} for n, t in hanzi_titles[:30]],
    }
    REPORT.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[Audit] Xong! Lưu tại {REPORT}: {len(reps)} cặp từ vựng, {len(title_fixes)} tiêu đề sửa, {hanzi_content_paras} đoạn nội dung sót chữ Hán.")


def fix_remaining_hanzi(chapters, glos, t0):
    keys = [k.strip() for k in re.split(r"[\s,;]+", os.environ.get("GEMINI_API_KEY", "")) if k.strip()]
    chap_by_num = {num: d for num, _, d in chapters}

    hanzi_t_nums = [num for num, _, d in chapters if CJK_RE.search(d.get("title", ""))]

    chap_splits = {}
    dirty_items = []
    dirty_para_count = 0
    for num, _, d in chapters:
        paras = d.get("content", "").split("\n\n")
        has_dirty = False
        p_sents = []
        for pi, p in enumerate(paras):
            if CJK_RE.search(p):
                has_dirty = True
                dirty_para_count += 1
                sents = split_sentences_keep_sep(p)
                p_sents.append(sents)
                for si, seg in enumerate(sents):
                    if CJK_RE.search(seg):
                        dirty_items.append((num, pi, si, seg))
            else:
                p_sents.append(None)
        if has_dirty:
            chap_splits[num] = (paras, p_sents)

    if not hanzi_t_nums and not dirty_items:
        print("[Hanzi] Không còn chữ Hán sót trong kho chương.")
        return 0, 0, 0, False

    print(f"[Hanzi] Còn {len(hanzi_t_nums)} tiêu đề và {len(dirty_items)} câu dính chữ Hán (trong {dirty_para_count} đoạn) -> bắt đầu dịch tốc độ cao...")
    ai = AIPool(keys, prefer_fast=True)
    if not ai.pool:
        return 0, 0, len(dirty_items), True

    terms_hint = ", ".join(f"{k}={v}" for k, v in list(glos.get("terms", {}).items())[-120:]) or "張奕=Trương Dịch, 創世紀=Sáng Thế Kỷ"
    t_fixed, s_fixed, quota_hit = 0, 0, False

    for i in range(0, len(hanzi_t_nums), 20):
        if time.monotonic() - t0 > MAX_APPLY_SEC:
            break
        batch = hanzi_t_nums[i : i + 20]
        ctx_lines = [
            f"- Chương {num}: '{chap_by_num[num].get('title', '')}' (trước: '{chap_by_num.get(num - 1, {}).get('title', '')}' | sau: '{chap_by_num.get(num + 1, {}).get('title', '')}')"
            for num in batch
        ]
        prompt = (
            "Dịch sạch hoàn toàn chữ Hán trong các tiêu đề chương sau sang tiếng Việt chuẩn, đồng nhất tên với chương trước/sau.\n"
            f"Từ điển: {terms_hint}\n"
            "Trả về JSON: {\"titles\": {\"3285\": \"Chương 3285: Âu Tháp Tháp (1)\"}}\n\n"
            + "\n".join(ctx_lines)
        )
        try:
            res = ai.ask_json(prompt, temp=0.1)
            for k_str, nt in (res.get("titles") or {}).items():
                kn = int(k_str)
                if kn in chap_by_num and isinstance(nt, str) and nt.strip() and not CJK_RE.search(nt):
                    chap_by_num[kn]["title"] = nt.strip()
                    t_fixed += 1
        except QuotaExhausted as qe:
            print(f"[Hanzi] Dừng do hết quota: {qe}")
            return t_fixed, s_fixed, len(dirty_items), True
        except Exception as e:
            print(f"[Hanzi] Bỏ qua lô tiêu đề: {str(e)[:120]}")
        time.sleep(0.3)

    # Gộp lô lớn hơn (tối đa 45 câu hoặc 4.500 ký tự) để giảm nửa số lượt gọi API
    batches, cur_b, cur_len = [], [], 0
    for item in dirty_items:
        seg_len = len(item[3].strip())
        if cur_b and (len(cur_b) >= 45 or cur_len + seg_len > 4500):
            batches.append(cur_b)
            cur_b, cur_len = [item], seg_len
        else:
            cur_b.append(item)
            cur_len += seg_len
    if cur_b:
        batches.append(cur_b)

    print(f"[Hanzi] Đã gom thành {len(batches)} lô (tối đa 45 câu / 4.500 ký tự mỗi lô).")
    touched_chaps = set()
    consec_timeouts = 0

    for bi, batch in enumerate(batches, 1):
        if time.monotonic() - t0 > MAX_APPLY_SEC:
            print(f"[Hanzi] Đạt ngưỡng 22 phút tại lô {bi}/{len(batches)} -> lưu an toàn và chuyển lô tiếp.")
            break
        payload = {f"{num}_{pi}_{si}": seg.strip() for num, pi, si, seg in batch}
        prompt = (
            "Dịch TOÀN BỘ chữ Trung Quốc (chữ Hán) còn sót trong các câu tiếng Việt sau sang tiếng Việt tự nhiên, giữ nguyên phần tiếng Việt xung quanh. Không để sót bất kỳ chữ Hán nào.\n"
            f"Từ điển: {terms_hint}\n"
            "Trả về DUY NHẤT JSON với đúng các khóa đã cho:\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        try:
            res = ai.ask_json(prompt, temp=0.1)
            consec_timeouts = 0
            for num, pi, si, orig_seg in batch:
                key = f"{num}_{pi}_{si}"
                fixed = res.get(key)
                orig_core = orig_seg.strip()
                if isinstance(fixed, str) and fixed.strip() and len(fixed.strip()) >= max(2, int(len(orig_core) * 0.35)):
                    if len(CJK_RE.findall(fixed)) < len(CJK_RE.findall(orig_core)):
                        lead_ws = orig_seg[: len(orig_seg) - len(orig_seg.lstrip())]
                        trail_ws = orig_seg[len(orig_seg.rstrip()) :]
                        chap_splits[num][1][pi][si] = lead_ws + fixed.strip() + trail_ws
                        touched_chaps.add(num)
                        s_fixed += 1
            if bi % 10 == 0 or bi == len(batches):
                print(f"  [Tiến độ] Lô {bi}/{len(batches)} | Đã dịch sạch {s_fixed}/{len(dirty_items)} câu.")
        except QuotaExhausted as qe:
            print(f"[Hanzi] Dừng tại lô {bi}/{len(batches)} do hết quota ngày: {qe}")
            quota_hit = True
            break
        except BatchTimeout as bt:
            consec_timeouts += 1
            print(f"  [Quá tải 503 lô {bi}/{len(batches)}] Nghỉ 20 giây chờ server hạ tải ({consec_timeouts}/8): {bt}")
            if consec_timeouts >= 8:
                print("[Hanzi] Server quá tải kéo dài 8 lô liên tiếp -> lưu an toàn tiến độ.")
                break
            time.sleep(20)
        except Exception as e:
            print(f"  [Cảnh báo lô {bi}/{len(batches)}] Bỏ qua: {str(e)[:120]}")
        time.sleep(0.3)

    for num in touched_chaps:
        paras, p_sents = chap_splits[num]
        for pi, sents in enumerate(p_sents):
            if sents is not None:
                paras[pi] = "".join(sents)
        chap_by_num[num]["content"] = "\n\n".join(paras)

    rem_s = len(dirty_items) - s_fixed
    print(f"[Hanzi] Xong lượt này: đã dịch sạch {t_fixed} tiêu đề và {s_fixed}/{len(dirty_items)} câu (còn lại khoảng {rem_s} câu).")
    return t_fixed, s_fixed, rem_s, quota_hit


def run_apply(chapters):
    t0 = time.monotonic()
    print(f"[Apply] Bắt đầu sửa hàng loạt trên toàn bộ {len(chapters)} chương thực tế...")
    rep_data = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {}
    glos = json.loads(GLOSSARY.read_text(encoding="utf-8")) if GLOSSARY.exists() else {"genre": "Tiểu thuyết tận thế, dị năng, sinh tồn", "style_rules": [], "terms": {}}

    merged_reps = dict(glos.get("post_fix_terms", {}))
    merged_reps.update(rep_data.get("text_replacements", {}))
    pat, clean_reps = build_replacer(merged_reps)

    manual_title_map = {}
    for k_num, new_t in (rep_data.get("title_fixes") or {}).items():
        manual_title_map[int(k_num)] = new_t.strip()
    for grp in rep_data.get("series_title_fixes", []):
        for k_num, new_t in (grp.get("chapters") or {}).items():
            manual_title_map[int(k_num)] = new_t.strip()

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

    t_fixed, s_fixed, rem_s, quota_hit = fix_remaining_hanzi(chapters, glos, t0)

    if pat:
        for _, _, d in chapters:
            d["title"] = pat.sub(lambda m: clean_reps[m.group(0)], d.get("title", ""))
            d["content"] = pat.sub(lambda m: clean_reps[m.group(0)], d.get("content", ""))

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

    if rem_s > 0 and (t_fixed + s_fixed) > 0 and not quota_hit:
        MORE_FLAG.write_text(str(rem_s), encoding="utf-8")
        print(f"[Tự nối tiếp] Còn {rem_s} câu chưa sạch -> tự động gọi lượt apply kế tiếp.")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    if MORE_FLAG.exists():
        MORE_FLAG.unlink()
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