import html
import json
import shutil
from datetime import datetime, timezone, timedelta
from pathlib import Path
from ebooklib import epub

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
CHAPTERS_SRC_DIR = DATA_DIR / "chapters"
PUBLIC_DIR = ROOT_DIR / "public"
PUBLIC_CHAPTERS_DIR = PUBLIC_DIR / "chapters"

META_FILE = DATA_DIR / "book_meta.json"
COVER_FILE = DATA_DIR / "cover.jpg"
OUTPUT_EPUB = PUBLIC_DIR / "truyen.epub"
OUTPUT_TOC = PUBLIC_DIR / "toc.json"

VN_TZ = timezone(timedelta(hours=7))

EPUB_CSS = """
@charset "UTF-8";

html, body {
    font-family: "Times New Roman", Times, serif !important;
    font-size: 1.05em;
    line-height: 1.75;
    margin: 5% 6%;
    text-align: justify;
}

h1, h2, h3 {
    font-family: "Times New Roman", Times, serif !important;
    font-size: 1.35em;
    font-weight: bold;
    line-height: 1.35;
    text-align: center;
    margin-bottom: 1.4em;
    padding-bottom: 0.5em;
    border-bottom: 1px solid #cccccc;
}

p, div, span {
    font-family: "Times New Roman", Times, serif !important;
    margin: 0 0 0.85em 0;
    text-indent: 1.5em;
}
"""


def load_all_chapters():
    if not CHAPTERS_SRC_DIR.exists():
        return []
    chapters = []
    for file_path in CHAPTERS_SRC_DIR.glob("*.json"):
        data = json.loads(file_path.read_text(encoding="utf-8"))
        chapters.append(data)
    chapters.sort(key=lambda x: int(x["number"]))
    return chapters


def format_paragraphs_html(raw_text: str) -> str:
    paragraphs = [line.strip() for line in raw_text.splitlines() if line.strip()]
    return "\n".join(f"<p>{html.escape(p)}</p>" for p in paragraphs)


def build_epub(meta: dict, chapters: list):
    book = epub.EpubBook()
    book.set_identifier(meta.get("id", "auto-novel-default"))
    book.set_title(meta.get("title", "Truyện Dịch Tự Động"))
    book.set_language("vi")
    book.add_author(meta.get("author", "Không rõ"))

    if meta.get("description"):
        book.add_metadata("DC", "description", meta["description"])

    if COVER_FILE.exists():
        book.set_cover("cover.jpg", COVER_FILE.read_bytes())

    style_item = epub.EpubItem(
        uid="style_nav",
        file_name="style/nav.css",
        media_type="text/css",
        content=EPUB_CSS.encode("utf-8"),
    )
    book.add_item(style_item)

    epub_chapters = []
    for ch in chapters:
        num = int(ch["number"])
        title = ch.get("title") or f"Chương {num}"
        safe_title = html.escape(title)
        body_html = format_paragraphs_html(ch.get("content", ""))

        c = epub.EpubHtml(
            title=title,
            file_name=f"chap_{num:04d}.xhtml",
            lang="vi",
        )
        c.content = f"<h1>{safe_title}</h1>\n{body_html}"
        c.add_item(style_item)

        book.add_item(c)
        epub_chapters.append(c)

    book.toc = tuple(epub_chapters)
    book.add_item(epub.EpubNcx())

    nav = epub.EpubNav()
    nav.add_item(style_item)
    book.add_item(nav)

    book.spine = ["nav"] + epub_chapters

    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    epub.write_epub(str(OUTPUT_EPUB), book, {})
    print(f"Đã xuất file EPUB chuẩn Times New Roman ({len(chapters)} chương): {OUTPUT_EPUB}")


def build_web_data(meta: dict, chapters: list):
    PUBLIC_CHAPTERS_DIR.mkdir(parents=True, exist_ok=True)

    toc_chapters = []
    for ch in chapters:
        num = int(ch["number"])
        filename = f"{num:04d}.json"
        dest_file = PUBLIC_CHAPTERS_DIR / filename

        payload = {
            "number": num,
            "title": ch.get("title") or f"Chương {num}",
            "content": ch.get("content", "")
        }
        dest_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        toc_chapters.append({
            "number": num,
            "title": payload["title"],
            "file": f"chapters/{filename}"
        })

    has_cover = False
    if COVER_FILE.exists():
        shutil.copy2(COVER_FILE, PUBLIC_DIR / "cover.jpg")
        has_cover = True

    now_vn = datetime.now(VN_TZ)
    toc_data = {
        "id": meta.get("id", "auto-novel-default"),
        "title": meta.get("title", "Truyện Dịch Tự Động"),
        "author": meta.get("author", "Không rõ"),
        "description": meta.get("description", ""),
        "has_cover": has_cover,
        "updated_at": now_vn.strftime("%H:%M %d/%m/%Y"),
        "version_ts": int(now_vn.timestamp()),
        "total_chapters": len(toc_chapters),
        "epub_url": "truyen.epub",
        "chapters": toc_chapters
    }

    OUTPUT_TOC.write_text(json.dumps(toc_data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Đã cập nhật dữ liệu web ({len(toc_chapters)} chương): {OUTPUT_TOC}")


def main():
    if not META_FILE.exists():
        raise FileNotFoundError(f"Không tìm thấy {META_FILE}.")

    meta = json.loads(META_FILE.read_text(encoding="utf-8"))
    chapters = load_all_chapters()

    if not chapters:
        print("Chưa có chương truyện nào trong data/chapters/.")
        return

    build_epub(meta, chapters)
    build_web_data(meta, chapters)


if __name__ == "__main__":
    main()
