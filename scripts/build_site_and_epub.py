import html, json, shutil
from datetime import datetime, timezone, timedelta
from pathlib import Path
from ebooklib import epub

ROOT = Path(__file__).resolve().parent.parent
DATA, SRC_CHAPS = ROOT / "data", ROOT / "data" / "chapters"
PUBLIC, PUB_CHAPS = ROOT / "public", ROOT / "public" / "chapters"
META, COVER = DATA / "book_meta.json", DATA / "cover.jpg"
OUT_EPUB, OUT_TOC = PUBLIC / "truyen.epub", PUBLIC / "toc.json"
VN_TZ = timezone(timedelta(hours=7))

FONT_REG = Path("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf")
FONT_BOLD = Path("/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf")


def build_css(has_reg: bool, has_bold: bool) -> str:
    faces = ""
    if has_reg:
        faces += '@font-face { font-family: "TimesVN"; src: url("../fonts/TimesVN-Regular.ttf") format("truetype"); font-weight: normal; font-style: normal; }\n'
    if has_bold:
        faces += '@font-face { font-family: "TimesVN"; src: url("../fonts/TimesVN-Bold.ttf") format("truetype"); font-weight: bold; font-style: normal; }\n'
    stack = '"TimesVN", "Times New Roman", Times, serif' if has_reg else '"Times New Roman", Times, serif'
    return f"""@charset "UTF-8";
{faces}
html, body {{ font-family: {stack} !important; font-size: 1.05em; line-height: 1.75; margin: 5% 6%; text-align: justify; }}
h1, h2, h3 {{ font-family: {stack} !important; font-size: 1.35em; font-weight: bold; line-height: 1.35; text-align: center; margin-bottom: 1.4em; padding-bottom: 0.5em; border-bottom: 1px solid #ccc; }}
p, div, span {{ font-family: {stack} !important; margin: 0 0 0.85em 0; text-indent: 1.5em; }}
"""


def load_chapters():
    if not SRC_CHAPS.exists():
        return []
    chaps = [json.loads(p.read_text(encoding="utf-8")) for p in SRC_CHAPS.glob("*.json")]
    chaps.sort(key=lambda x: int(x["number"]))
    return chaps


def build_epub(meta: dict, chapters: list):
    book = epub.EpubBook()
    book.set_identifier(meta.get("id", "auto-novel-default"))
    book.set_title(meta.get("title", "Truyện Dịch Tự Động"))
    book.set_language("vi")
    book.add_author(meta.get("author", "Không rõ"))
    if meta.get("description"):
        book.add_metadata("DC", "description", meta["description"])
    if COVER.exists():
        book.set_cover("cover.jpg", COVER.read_bytes())

    has_reg, has_bold = FONT_REG.exists(), FONT_BOLD.exists()
    if has_reg:
        book.add_item(epub.EpubItem(uid="font_reg", file_name="fonts/TimesVN-Regular.ttf", media_type="font/ttf", content=FONT_REG.read_bytes()))
    if has_bold:
        book.add_item(epub.EpubItem(uid="font_bold", file_name="fonts/TimesVN-Bold.ttf", media_type="font/ttf", content=FONT_BOLD.read_bytes()))

    style = epub.EpubItem(uid="style_nav", file_name="style/nav.css", media_type="text/css", content=build_css(has_reg, has_bold).encode("utf-8"))
    book.add_item(style)

    epub_chaps = []
    for ch in chapters:
        num = int(ch["number"])
        title = ch.get("title") or f"Chương {num}"
        paras = [ln.strip() for ln in ch.get("content", "").splitlines() if ln.strip()]
        body = "\n".join(f"<p>{html.escape(p)}</p>" for p in paras)
        c = epub.EpubHtml(title=title, file_name=f"chap_{num:04d}.xhtml", lang="vi")
        c.content = f"<h1>{html.escape(title)}</h1>\n{body}"
        c.add_item(style)
        book.add_item(c)
        epub_chaps.append(c)

    book.toc = tuple(epub_chaps)
    book.add_item(epub.EpubNcx())
    nav = epub.EpubNav()
    nav.add_item(style)
    book.add_item(nav)
    book.spine = ["nav"] + epub_chaps
    PUBLIC.mkdir(parents=True, exist_ok=True)
    epub.write_epub(str(OUT_EPUB), book, {})
    print(f"Đã xuất EPUB ({len(chapters)} chương, font nhúng={has_reg}): {OUT_EPUB}")


def build_web(meta: dict, chapters: list):
    PUB_CHAPS.mkdir(parents=True, exist_ok=True)
    toc_chaps = []
    for ch in chapters:
        num = int(ch["number"])
        fn = f"{num:04d}.json"
        payload = {"number": num, "title": ch.get("title") or f"Chương {num}", "content": ch.get("content", "")}
        (PUB_CHAPS / fn).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        toc_chaps.append({"number": num, "title": payload["title"], "file": f"chapters/{fn}"})

    has_cover = COVER.exists()
    if has_cover:
        shutil.copy2(COVER, PUBLIC / "cover.jpg")
    now_vn = datetime.now(VN_TZ)
    toc = {
        "id": meta.get("id", "auto-novel-default"),
        "title": meta.get("title", "Truyện Dịch Tự Động"),
        "author": meta.get("author", "Không rõ"),
        "description": meta.get("description", ""),
        "has_cover": has_cover,
        "updated_at": now_vn.strftime("%H:%M %d/%m/%Y"),
        "version_ts": int(now_vn.timestamp()),
        "total_chapters": len(toc_chaps),
        "epub_url": "truyen.epub",
        "chapters": toc_chaps,
    }
    OUT_TOC.write_text(json.dumps(toc, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    meta = json.loads(META.read_text(encoding="utf-8"))
    chaps = load_chapters()
    if not chaps:
        return
    build_epub(meta, chaps)
    build_web(meta, chaps)


if __name__ == "__main__":
    main()