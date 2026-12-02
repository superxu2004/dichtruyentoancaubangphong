import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests
from google import genai
from google.genai import types

DEFAULT_DIR_URL = "https://www.novel543.com/0217319021/dir"
MAX_CHARS_PER_CHUNK = 3200

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
CHAPTERS_DIR = DATA_DIR / "chapters"
SCRIPTS_DIR = ROOT_DIR / "scripts"

META_FILE = DATA_DIR / "book_meta.json"
GLOSSARY_FILE = DATA_DIR / "glossary.json"
STATE_FILE = DATA_DIR / "state.json"

JUNK_PATTERNS = [
    r"novel543",
    r"本章未完",
    r"點擊下一頁",
    r"請記住本站",
    r"最新章節",
    r"溫馨提示",
    r"免費閱讀",
    r"手機閱讀",
    r"筆趣閣",
]


class PageFetcher:
    def __init__(self):
        self._session = cffi_requests.Session(impersonate="chrome")
        self._headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
            "Referer": "https://www.novel543.com/",
        }

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self._session.close()

    def get_html(self, url: str, retries: int = 3) -> str:
        for attempt in range(1, retries + 1):
            try:
                resp = self._session.get(url, headers=self._headers, timeout=25)
                if resp.status_code == 403:
                    raise RuntimeError("Bị Cloudflare chặn (HTTP 403).")
                resp.raise_for_status()
                resp.encoding = resp.encoding or "utf-8"
                html_text = resp.text
                if "Just a moment..." in html_text or "Checking your browser" in html_text:
                    raise RuntimeError("Dính trang chờ Cloudflare Challenge.")
                return html_text
            except Exception as err:
                if attempt == retries:
                    raise
                wait = attempt * 3 + random.uniform(0.5, 1.5)
                print(f"  [Thử lại {attempt}/{retries}] Lỗi tải {url}: {err}. Chờ {wait:.1f}s...")
                time.sleep(wait)
        raise RuntimeError(f"Không thể tải trang: {url}")


def extract_book_id(dir_url: str) -> str:
    m = re.search(r"novel543\.com/(\d+)", dir_url)
    if not m:
        raise ValueError(f"Không nhận diện được ID truyện từ URL: {dir_url}")
    return m.group(1)


def parse_directory(html_text: str, dir_url: str, book_id: str):
    soup = BeautifulSoup(html_text, "html.parser")

    raw_book_title = ""
    for sel in ("h1", ".title", ".book-title", "title"):
        el = soup.select_one(sel)
        if el and el.get_text(strip=True):
            raw_book_title = el.get_text(strip=True)
            break
    raw_book_title = re.sub(r"[-_|｜].*$", "", raw_book_title).strip()

    pattern_main = re.compile(rf"/{re.escape(book_id)}/\d+_\d+\.html$")
    pattern_fallback = re.compile(rf"/{re.escape(book_id)}/\d+\.html$")

    container = (
        soup.select_one("ul.all")
        or soup.select_one(".chaplist")
        or soup.select_one(".listmain")
        or soup
    )

    def collect_links(root_node, regex_pat):
        items = []
        seen = set()
        for a in root_node.find_all("a", href=True):
            full_url = urljoin(dir_url, a["href"].strip())
            if regex_pat.search(full_url) and full_url not in seen:
                seen.add(full_url)
                items.append({
                    "url": full_url,
                    "raw_title": a.get_text(strip=True),
                })
        return items

    chapters = collect_links(container, pattern_main)
    if len(chapters) < 2:
        chapters = collect_links(soup, pattern_main)
    if len(chapters) < 2:
        chapters = collect_links(soup, pattern_fallback)

    return raw_book_title, chapters


def is_junk_line(line: str) -> bool:
    if not line or len(line) <= 1:
        return True
    for pat in JUNK_PATTERNS:
        if re.search(pat, line, flags=re.IGNORECASE):
            return True
    return False


def extract_page_paragraphs(soup: BeautifulSoup) -> list[str]:
    content_box = (
        soup.select_one("div.content")
        or soup.select_one(".chapter-content")
        or soup.select_one("#chaptercontent")
        or soup.select_one("article")
    )

    if not content_box:
        best_div, best_count = None, 0
        for div in soup.find_all("div"):
            p_count = len(div.find_all("p", recursive=False))
            if p_count > best_count:
                best_div, best_count = div, p_count
        content_box = best_div

    if not content_box:
        return []

    for bad in content_box.select("script, style, ins, .ads, .adv, a"):
        bad.decompose()

    paragraphs = []
    p_tags = content_box.find_all("p")
    if p_tags:
        for p in p_tags:
            txt = p.get_text(" ", strip=True)
            if not is_junk_line(txt):
                paragraphs.append(txt)
    else:
        raw_text = content_box.get_text("\n", strip=True)
        for line in raw_text.splitlines():
            line = line.strip()
            if not is_junk_line(line):
                paragraphs.append(line)

    return paragraphs


def fetch_full_chapter(fetcher: PageFetcher, first_page_url: str, fallback_title: str):
    base_prefix = re.sub(r"(_\d+)?\.html$", "", first_page_url)
    all_paragraphs = []
    chapter_title = fallback_title
    current_url = first_page_url
    page_idx = 1

    while current_url and page_idx <= 10:
        html_text = fetcher.get_html(current_url)
        soup = BeautifulSoup(html_text, "html.parser")

        if page_idx == 1:
            h1 = soup.select_one("h1")
            if h1 and h1.get_text(strip=True):
                chapter_title = re.sub(r"\(\d+/\d+\)$", "", h1.get_text(strip=True)).strip()

        all_paragraphs.extend(extract_page_paragraphs(soup))

        expected_next_suffix = f"_{page_idx + 1}.html"
        next_url = None
        for a in soup.find_all("a", href=True):
            resolved = urljoin(current_url, a["href"].strip())
            if resolved == f"{base_prefix}{expected_next_suffix}":
                next_url = resolved
                break

        if next_url:
            page_idx += 1
            current_url = next_url
            time.sleep(random.uniform(0.8, 1.6))
        else:
            break

    return chapter_title, "\n\n".join(all_paragraphs)


def load_glossary() -> dict:
    if GLOSSARY_FILE.exists():
        return json.loads(GLOSSARY_FILE.read_text(encoding="utf-8"))
    return {
        "genre": "Tiểu thuyết Trung Quốc",
        "style_rules": [
            "Dịch từ tiếng Trung phồn thể sang tiếng Việt tự nhiên, mạch lạc, đúng văn phong truyện.",
            "Không tóm tắt, không lược bỏ chi tiết hay lời thoại.",
        ],
        "terms": {},
    }


def split_into_chunks(text: str, max_chars: int = MAX_CHARS_PER_CHUNK) -> list[str]:
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks, current, current_len = [], [], 0

    for p in paragraphs:
        if current and current_len + len(p) > max_chars:
            chunks.append("\n\n".join(current))
            current, current_len = [p], len(p)
        else:
            current.append(p)
            current_len += len(p) + 2

    if current:
        chunks.append("\n\n".join(current))
    return chunks


class NovelTranslator:
    def __init__(self, api_key: str, glossary: dict):
        self.client = genai.Client(api_key=api_key)
        self.glossary = glossary
        self.model_name = self._detect_working_model()

    def _detect_working_model(self) -> str:
        """Tự động quét danh sách model khả dụng trên tài khoản, ưu tiên hydrogen và flash."""
        discovered = []
        skip_keywords = (
            "embedding", "imagen", "veo", "aqa", "tts",
            "audio", "robotics", "computer-use", "deep-research"
        )
        try:
            for m in self.client.models.list():
                name = getattr(m, "name", "") or ""
                lower = name.lower()
                if not name or any(k in lower for k in skip_keywords):
                    continue
                actions = getattr(m, "supported_actions", None) or []
                if actions and "generateContent" not in actions:
                    continue
                discovered.append(name)
        except Exception as err:
            print(f"[Model] Không lấy được danh sách tự động ({err}), dùng danh sách dự phòng.")

        print(f"[Model] Tìm thấy {len(discovered)} model trên tài khoản: {discovered}")

        def priority_score(model_id: str) -> int:
            low = model_id.lower()
            if "hydrogen" in low:
                return 0
            if "3.5-flash" in low:
                return 1
            if "3-flash" in low:
                return 2
            if "flash" in low:
                return 3
            return 4

        ranked = sorted(discovered, key=priority_score)
        fallbacks = [
            "hydrogen",
            "gemini-3.5-flash-lite",
            "gemini-flash-latest",
            "gemini-3-flash-preview",
        ]

        candidates = []
        for item in ranked + fallbacks:
            if item not in candidates:
                candidates.append(item)

        for candidate in candidates:
            try:
                resp = self.client.models.generate_content(
                    model=candidate,
                    contents="Trả lời đúng 1 từ: OK",
                    config=types.GenerateContentConfig(max_output_tokens=5),
                )
                if resp and (resp.text or "").strip():
                    print(f"[Model] Đã chọn thành công model: {candidate}")
                    return candidate
            except Exception as err:
                print(f"[Model] Bỏ qua {candidate}: {err}")

        raise RuntimeError(
            f"Không tìm thấy model nào hoạt động với API Key này. Danh sách trên tài khoản: {discovered}"
        )

    def _build_system_instruction(self) -> str:
        rules = "\n".join(f"- {r}" for r in self.glossary.get("style_rules", []))
        terms_dict = self.glossary.get("terms", {})
        terms_block = (
            "\n".join(f"- {k} -> {v}" for k, v in terms_dict.items())
            if terms_dict
            else "(Chưa có từ điển riêng, giữ nhất quán tên riêng Hán Việt)"
        )
        return (
            f"Bạn là dịch giả tiểu thuyết chuyên nghiệp thể loại: {self.glossary.get('genre', 'Tiểu thuyết Trung Quốc')}.\n"
            f"Quy tắc bắt buộc:\n{rules}\n"
            f"- Chỉ trả về đúng bản dịch tiếng Việt, không kèm lời mở đầu, giải thích hay ghi chú thừa.\n\n"
            f"Bảng thuật ngữ & tên riêng chuẩn:\n{terms_block}"
        )

    def translate_text_simple(self, text: str, instruction: str) -> str:
        resp = self.client.models.generate_content(
            model=self.model_name,
            contents=f"{instruction}\n\n{text}",
            config=types.GenerateContentConfig(temperature=0.2),
        )
        return (resp.text or "").strip()

    def translate_chapter(self, chap_num: int, raw_title: str, raw_content: str, prev_context: str = ""):
        sys_prompt = self._build_system_instruction()

        vi_title = self.translate_text_simple(
            raw_title,
            f"Dịch tiêu đề chương truyện tiếng Trung sau sang tiếng Việt, giữ định dạng bắt đầu bằng 'Chương {chap_num}: ' (chỉ trả về 1 dòng tiêu đề duy nhất):",
        )
        vi_title = vi_title.splitlines()[0].strip().strip('"').strip("'")

        chunks = split_into_chunks(raw_content)
        translated_parts = []
        rolling_context = prev_context

        for i, chunk in enumerate(chunks, start=1):
            context_note = (
                f"[Ngữ cảnh cuối phần ngay trước đó để giữ đúng xưng hô và mạch truyện:\n{rolling_context}\n]\n\n"
                if rolling_context
                else ""
            )
            prompt = (
                f"{context_note}"
                f"Hãy dịch đầy đủ, sát nghĩa và mượt mà đoạn truyện sau (Phần {i}/{len(chunks)} của {vi_title}):\n\n"
                f"{chunk}"
            )
            resp = self.client.models.generate_content(
                model=self.model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=sys_prompt,
                    temperature=0.35,
                ),
            )
            part_vi = (resp.text or "").strip()
            translated_parts.append(part_vi)

            tail_paras = [p.strip() for p in part_vi.splitlines() if p.strip()]
            rolling_context = "\n".join(tail_paras[-2:])[-500:]
            time.sleep(0.8)

        full_vi = "\n\n".join(translated_parts)
        return vi_title, full_vi, rolling_context


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"processed_urls": {}, "next_chapter_num": 1, "last_context": ""}


def save_state(state: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def ensure_book_meta(book_id: str, dir_url: str, raw_title: str, translator: NovelTranslator):
    if META_FILE.exists():
        return
    vi_title = raw_title or f"Truyện {book_id}"
    if raw_title:
        vi_title = translator.translate_text_simple(
            raw_title,
            "Dịch tên bộ tiểu thuyết Trung Quốc này sang tiếng Việt chuẩn Hán Việt/tự nhiên (chỉ trả về đúng tên truyện):",
        ).splitlines()[0].strip()

    meta = {
        "id": f"novel543-{book_id}",
        "title": vi_title,
        "author": "Đang cập nhật",
        "description": f"Bản dịch tự động cập nhật hằng ngày từ nguồn {dir_url}",
        "source_url": dir_url,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    META_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=DEFAULT_DIR_URL)
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()

    book_id = extract_book_id(args.url)
    glossary = load_glossary()
    state = load_state()
    CHAPTERS_DIR.mkdir(parents=True, exist_ok=True)

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise EnvironmentError("Thiếu biến môi trường GEMINI_API_KEY.")

    translator = NovelTranslator(api_key, glossary)

    with PageFetcher() as fetcher:
        print(f"Đang quét mục lục: {args.url}")
        dir_html = fetcher.get_html(args.url)
        raw_book_title, all_chapters = parse_directory(dir_html, args.url, book_id)
        print(f"Tên gốc: '{raw_book_title}' | Tổng số chương trên web: {len(all_chapters)}")

        if not all_chapters:
            raise RuntimeError("Không tìm thấy link chương nào (có thể bị Cloudflare chặn).")

        ensure_book_meta(book_id, args.url, raw_book_title, translator)

        processed = state["processed_urls"]
        pending = [ch for ch in all_chapters if ch["url"] not in processed]
        print(f"Đã dịch: {len(processed)} chương | Chương mới chờ dịch: {len(pending)}")

        if not pending:
            print("Không có chương mới. Dừng tác vụ.")
            return

        to_process = pending[: args.limit]
        translated_count = 0

        for item in to_process:
            chap_num = state["next_chapter_num"]
            print(f"\n--> [{chap_num}] Đang tải: {item['raw_title']}")

            raw_title, raw_content = fetch_full_chapter(fetcher, item["url"], item["raw_title"])
            if len(raw_content) < 50:
                print("  [Cảnh báo] Nội dung quá ngắn, bỏ qua.")
                continue

            vi_title, vi_content, new_context = translator.translate_chapter(
                chap_num, raw_title, raw_content, state.get("last_context", "")
            )

            out_file = CHAPTERS_DIR / f"{chap_num:04d}.json"
            out_file.write_text(
                json.dumps(
                    {
                        "number": chap_num,
                        "title": vi_title,
                        "source_url": item["url"],
                        "content": vi_content,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            state["processed_urls"][item["url"]] = chap_num
            state["next_chapter_num"] = chap_num + 1
            state["last_context"] = new_context
            save_state(state)

            translated_count += 1
            print(f"    Xong: {vi_title}")
            time.sleep(random.uniform(1.8, 3.5))

    if translated_count > 0:
        print(f"\nĐã dịch thêm {translated_count} chương. Đang đóng gói EPUB và Web...")
        subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "build_site_and_epub.py")],
            check=True,
        )
        print("Hoàn tất!")


if __name__ == "__main__":
    main()
