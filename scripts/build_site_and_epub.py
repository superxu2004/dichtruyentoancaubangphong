import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA, CHAPS = ROOT / "data", ROOT / "data" / "chapters"
PUBLIC, PUB_CHAPS = ROOT / "public", ROOT / "public" / "chapters"
META = DATA / "book_meta.json"


def main():
    PUBLIC.mkdir(parents=True, exist_ok=True)
    PUB_CHAPS.mkdir(parents=True, exist_ok=True)

    epub_file = PUBLIC / "truyen.epub"
    if epub_file.exists():
        epub_file.unlink()

    meta = (
        json.loads(META.read_text(encoding="utf-8"))
        if META.exists()
        else {
            "title": "Toàn Cầu Băng Phong: Ta Chế Tạo Phòng An Toàn Tận Thế",
            "author": "Đang cập nhật",
            "description": "",
        }
    )

    items = []
    for p in CHAPS.glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            num = int(d.get("number") or p.stem)
            items.append((num, d))
        except Exception:
            continue

    items.sort(key=lambda x: x[0])

    toc_chapters = []
    for num, d in items:
        title = d.get("title") or f"Chương {num}"
        content = d.get("content") or ""
        (PUB_CHAPS / f"{num}.json").write_text(
            json.dumps({"number": num, "title": title, "content": content}, ensure_ascii=False),
            encoding="utf-8",
        )
        toc_chapters.append({"number": num, "title": title})

    vn_time = datetime.now(timezone(timedelta(hours=7))).strftime("%d/%m/%Y %H:%M")
    toc = {
        "title": meta.get("title", "Đọc Truyện"),
        "author": meta.get("author", "Đang cập nhật"),
        "description": meta.get("description", ""),
        "updated_at": vn_time,
        "total": len(toc_chapters),
        "chapters": toc_chapters,
    }
    (PUBLIC / "toc.json").write_text(
        json.dumps(toc, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Đã xuất Web ({len(toc_chapters)} chương, không tạo EPUB).")


if __name__ == "__main__":
    main()