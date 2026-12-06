import argparse, json, os, re, subprocess, sys
from collections import Counter, defaultdict
from pathlib import Path
from google import genai
from google.genai import types

ROOT = Path(__file__).resolve().parent.parent
DATA, CHAPS, SCRIPTS = ROOT / "data", ROOT / "data" / "chapters", ROOT / "scripts"
GLOSSARY, REPORT = DATA / "glossary.json", DATA / "audit_report.json"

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

UP = "A-ZÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚĂĐĨŨƠƯẠẢẤẦẨẪẬẮẰẲẴẶẸẺẼỀỀỂỄỆỈỊỌỎỐỒỔỖỘỚỜỞỠỢỤỦỨỪỬỮỰỲỴÝỶỸ"
LO = "a-zàáâãèéêìíòóôõùúăđĩũơưạảấầẩẫậắằẳẵặẹẻẽềềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵýỷỹ"
PROPER_RE = re.compile(rf"\b[{UP}][{LO}]+(?:\s+[{UP}][{LO}]+){{1,3}}\b")
PART_MAP = {"thượng": 1, "trung": 2, "hạ": 3}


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


def get_strong_client_and_model(keys):
    skip = ("lite", "embedding", "imagen", "image", "omni", "veo", "aqa", "tts", "audio", "robotics", "computer-use", "deep-research", "gemma", "vision", "live")
    for key in keys:
        c = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=120_000))
        found = []
        try:
            for m in c.models.list():
                n = getattr(m, "name", "") or ""
                acts = getattr(m, "supported_actions", None) or []
                if n and not any(k in n.lower() for k in skip) and (not acts or "generateContent" in acts):
                    found.append(n)
        except Exception:
            pass
        rank = lambda x: 0 if "pro" in x.lower() else 1 if ("3.6-flash" in x.lower() or "3.5-flash" in x.lower()) else 2
        cands = list(dict.fromkeys(sorted(found, key=rank) + ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-flash-latest"]))
        for m_name in cands:
            try:
                r = c.models.generate_content(model=m_name, contents="OK", config=types.GenerateContentConfig(max_output_tokens=5))
                if r and (r.text or "").strip():
                    print(f"[AI Audit] Sử dụng model mạnh: {m_name}")
                    return c, m_name
            except Exception:
                continue
    raise RuntimeError("Không kết nối được model Gemini bản mạnh nào.")


def run_audit(chapters):
    print(f"[Audit] Đang quét toàn bộ {len(chapters)} chương thực tế trong kho...")
    counts = Counter()
    first_seen = {}
    parsed = []

    for num, _, d in chapters:
        title = d.get("title", "")
        base, part = parse_chapter_title(num, title)
        parsed.append({"num": num, "title": title, "base": base, "part": part})
        text = f"{base}\n{d.get('content', '')}"
        for m in PROPER_RE.finditer(text):
            phrase = m.group(0).strip()
            parts = phrase.split()
            if parts[0] in STOP_FIRST:
                continue
            counts[phrase] += 1
            if phrase not in first_seen:
                first_seen[phrase] = num

    frequent = [(p, cnt, first_seen[p]) for p, cnt in counts.most_common() if cnt >= 3]
    print(f"[Audit] Tìm thấy {len(frequent)} cụm tên riêng xuất hiện >= 3 lần.")

    # Tìm các cụm chương liền kề cùng tên cốt lõi (sửa tự động 100%)
    auto_title_groups = []
    i = 0
    while i < len(parsed):
        j = i + 1
        k0 = norm_key(parsed[i]["base"])
        while j < len(parsed) and k0 and norm_key(parsed[j]["base"]) == k0:
            j += 1
        if j - i >= 2:
            group = parsed[i:j]
            best_name = pick_best_casing([x["base"] for x in group])
            changes = []
            for idx, item in enumerate(group, 1):
                new_t = f"Chương {item['num']}: {best_name} ({idx})"
                if item["title"] != new_t:
                    changes.append({"num": item["num"], "old": item["title"], "new": new_t})
            if changes:
                auto_title_groups.append({"base_name": best_name, "changes": changes})
        i = j

    # Tìm các cụm chương liền kề có đánh số phần (1, 2, 3...) nhưng tên tiếng Việt bị dịch lệch khác nhau
    mismatched_series = []
    i = 0
    while i < len(parsed):
        if parsed[i]["part"] is not None:
            j = i + 1
            while j < len(parsed) and parsed[j]["part"] is not None and parsed[j]["part"] > parsed[j - 1]["part"]:
                j += 1
            if j - i >= 2:
                group = parsed[i:j]
                unique_bases = {norm_key(x["base"]) for x in group}
                if len(unique_bases) > 1:
                    mismatched_series.append(group)
            i = j
        else:
            i += 1

    keys = [k.strip() for k in re.split(r"[\s,;]+", os.environ["GEMINI_API_KEY"]) if k.strip()]
    client, model_name = get_strong_client_and_model(keys)

    # Nhóm tên theo âm tiết đầu để AI dễ đối chiếu lỗi dịch lệch (vd: Trương Dịch vs Trương Yết)
    by_first = defaultdict(list)
    for p, cnt, fs in frequent[:700]:
        by_first[p.split()[0]].append(f"{p} ({cnt} lần, từ ch.{fs})")
    grouped_lines = []
    for k in sorted(by_first.keys(), key=lambda x: -len(by_first[x])):
        grouped_lines.append(f"- Nhóm '{k}': " + "; ".join(by_first[k][:25]))

    prompt_terms = (
        "Bạn là biên tập viên rà soát lỗi dịch thuật bộ tiểu thuyết tận thế 'Toàn Cầu Băng Phong: Ta Chế Tạo Phòng An Toàn Tận Thế' (nhân vật chính: Trương Dịch - 張奕).\n"
        "Dưới đây là danh sách các cụm tên riêng (nhân vật, phe phái, địa danh, dị năng, tổ chức) được trích từ bản dịch 3.300+ chương kèm tần suất xuất hiện.\n"
        "Hãy tìm TẤT CẢ các cặp/nhóm bị dịch KHÔNG NHẤT QUÁN từ cùng một tên gốc tiếng Trung (ví dụ: 'Trương Yết' hoặc 'Trương Diệc' bị dịch nhầm từ 'Trương Dịch'; 'Ô Mễ Gia' vs 'Omega'; tên nhân vật phụ bị đổi họ hoặc đổi chữ đệm giữa các chương).\n"
        "LƯU Ý QUAN TRỌNG: Tuyệt đối KHÔNG gộp 2 nhân vật khác nhau thật (ví dụ anh em cùng họ như Lương Duyệt và Lương Phong thì KHÔNG sửa).\n"
        "Trả về DUY NHẤT JSON hợp lệ theo cấu trúc:\n"
        '{"text_replacements": {"Tên_Sai_1": "Tên_Chuẩn", "Tên_Sai_2": "Tên_Chuẩn"}, "notes": {"Tên_Sai_1": "Lý do ngắn gọn và số lần xuất hiện"}}\n\n'
        "Danh sách cụm tên riêng:\n" + "\n".join(grouped_lines[:180])
    )
    r1 = client.models.generate_content(
        model=model_name,
        contents=prompt_terms,
        config=types.GenerateContentConfig(temperature=0.1, response_mime_type="application/json"),
    )
    ai_terms = json.loads((r1.text or "{}").strip())

    ai_series_fixes = []
    if mismatched_series:
        series_txt = []
        for idx, grp in enumerate(mismatched_series[:80]):
            lines = ", ".join(f"Ch.{x['num']}: {x['title']}" for x in grp)
            series_txt.append(f"Cụm {idx}: {lines}")
        prompt_series = (
            "Dưới đây là các cụm chương liên tiếp trong truyện nhưng phần tên chương tiếng Việt giữa các phần (1, 2, 3...) bị dịch lệch từ ngữ.\n"
            "Với mỗi cụm thực sự là cùng một tiêu đề gốc bị dịch khác từ (ví dụ 'Đánh cắp thiên hỏa 1', 'Trộm Thiên Hỏa 2', 'Cướp Thiên Hỏa 3'), hãy chọn 1 tên tiếng Việt chuẩn và hay nhất, viết hoa đẹp, và xuất tiêu đề mới dạng 'Chương <số>: <Tên chuẩn> (<phần>)'.\n"
            "Nếu cụm nào thực chất là các chương độc lập khác hẳn nội dung nhau thì bỏ qua.\n"
            "Trả về DUY NHẤT JSON hợp lệ:\n"
            '{"series_fixes": [{"unified_name": "Tên chuẩn", "chapters": {"2290": "Chương 2290: Tên chuẩn (1)", "2291": "Chương 2291: Tên chuẩn (2)"}}]}\n\n'
            + "\n".join(series_txt)
        )
        r2 = client.models.generate_content(
            model=model_name,
            contents=prompt_series,
            config=types.GenerateContentConfig(temperature=0.1, response_mime_type="application/json"),
        )
        ai_series_fixes = json.loads((r2.text or "{}").strip()).get("series_fixes", [])

    # Đảm bảo luôn có Trương Yết -> Trương Dịch nếu xuất hiện trong kho
    reps = ai_terms.get("text_replacements", {})
    if counts.get("Trương Yết", 0) > 0 and "Trương Yết" not in reps:
        reps["Trương Yết"] = "Trương Dịch"

    report_data = {
        "total_chapters_scanned": len(chapters),
        "instructions": "Kiểm tra mục text_replacements và series_title_fixes bên dưới. Xóa dòng nào bạn không muốn sửa hoặc thêm cặp mới theo dạng 'Sai': 'Chuẩn', lưu file rồi chạy workflow ở chế độ apply.",
        "text_replacements": reps,
        "replacement_notes": ai_terms.get("notes", {}),
        "series_title_fixes": ai_series_fixes,
        "auto_consecutive_title_groups_count": len(auto_title_groups),
        "sample_auto_title_fixes": auto_title_groups[:15],
    }
    REPORT.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[Audit] Hoàn tất! Đã lưu báo cáo tại {REPORT} ({len(reps)} cặp tên riêng, {len(ai_series_fixes)} cụm tiêu đề lệch nghĩa, {len(auto_title_groups)} cụm tiêu đề trùng tên tự động).")


def build_replacer(replacements):
    clean = {k.strip(): v.strip() for k, v in replacements.items() if k.strip() and v.strip() and k.strip() != v.strip()}
    if not clean:
        return None, {}
    ordered = sorted(clean.keys(), key=len, reverse=True)
    pat = re.compile(r"(?<![^\W\d_])(?:" + "|".join(re.escape(k) for k in ordered) + r")(?![^\W\d_])")
    return pat, clean


def run_apply(chapters):
    print(f"[Apply] Bắt đầu sửa hàng loạt trên toàn bộ {len(chapters)} chương thực tế...")
    rep_data = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {}
    pat, clean_reps = build_replacer(rep_data.get("text_replacements", {}))

    # Map các sửa tiêu đề cụm lệch nghĩa đã duyệt trong report
    manual_title_map = {}
    for grp in rep_data.get("series_title_fixes", []):
        for k_num, new_t in (grp.get("chapters") or {}).items():
            manual_title_map[int(k_num)] = new_t.strip()

    # Bước 1: Áp dụng thay thế từ vựng + sửa tiêu đề từ report cho từng chương
    text_changed_files = 0
    for num, p, d in chapters:
        orig_title = d.get("title", "")
        orig_content = d.get("content", "")
        new_title = manual_title_map.get(num, orig_title)
        new_content = orig_content
        if pat:
            new_title = pat.sub(lambda m: clean_reps[m.group(0)], new_title)
            new_content = pat.sub(lambda m: clean_reps[m.group(0)], new_content)
        if new_title != orig_title or new_content != orig_content:
            d["title"] = new_title
            d["content"] = new_content
            text_changed_files += 1

    # Bước 2: Chuẩn hóa toàn bộ cụm chương liền kề trùng tên về dạng Tên Chương (1), (2), (3)...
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
            # Xóa nhãn (1) lẻ loi nếu chương đứng một mình không có phần (2) đi kèm
            clean_single = f"Chương {item['num']}: {item['base']}" if item["part"] == 1 else f"Chương {item['num']}: {item['base']}" + (f" ({item['part']})" if item["part"] else "")
            if item["data"].get("title") != clean_single:
                item["data"]["title"] = clean_single
                title_fixed_count += 1
        i = j

    # Ghi toàn bộ file đã cập nhật
    for _, p, d in chapters:
        p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

    # Bước 3: Nạp bộ quy tắc chuẩn vào data/glossary.json để khóa cứng cho chương mới về sau
    glos = json.loads(GLOSSARY.read_text(encoding="utf-8")) if GLOSSARY.exists() else {"genre": "Tiểu thuyết tận thế, dị năng, sinh tồn", "style_rules": [], "terms": {}}
    glos.setdefault("post_fix_terms", {})
    glos["post_fix_terms"].update(clean_reps)
    glos.setdefault("terms", {})
    if "張奕" not in glos["terms"]:
        glos["terms"]["張奕"] = "Trương Dịch"
    GLOSSARY.write_text(json.dumps(glos, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[Apply] Xong! Đã sửa từ vựng ở {text_changed_files} chương, chuẩn hóa tiêu đề ở {title_fixed_count} chương, cập nhật glossary.json.")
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