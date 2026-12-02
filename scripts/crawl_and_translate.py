import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests
from google import genai
from google.genai import types

DEFAULT_DIR_URL = "https://www.novel543.com/0217319021/dir"
MAX_CHARS_PER_CHUNK = 6500

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
CHAPTERS_DIR = DATA_DIR / "chapters"
SCRIPTS_DIR = ROOT_DIR / "scripts"

META_FILE = DATA_DIR / "book_meta.json"
GLOSSARY_FILE = DATA_DIR / "glossary.json"
STATE_FILE = DATA_DIR / "state.json"
MORE_FLAG_FILE = ROOT_DIR / ".has_more"

JUNK_PATTERNS = [
    r"novel543",
    r"本章未完",
    r"請翻頁",
    r"请翻页",
    r"點擊下一頁",
    r"点击下一页",
    r"繼續閱讀",
    r"继续阅读",
    r"請記住本站",
    r"最新章節",
    r"溫馨提示",
    r"免費閱讀",
    r"手機閱讀",
    r"筆趣閣",
]


class DailyQuotaExhausted(Exception):
    """Hết hạn mức gọi API miễn phí trong ngày."""


class TemporaryServerOverload(Exception):
    """Máy chủ Google AI tạm thời quá tải (503) trên tất cả model."""


class PageFetcher:
    def __init__(self):
        self._session = cffi_requests.Session(impersonate="chrome")
        self._base_headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        }

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self._session.close()

    def get_html(self, url: str, referer: str = "https://www.novel543.com/", retries: int = 3) -> str:
        headers = {**self._base_headers, "Referer": referer}
        for attempt in range(1, retries + 1):
            try:
                resp = self._session.get(url, headers=headers, timeout=25)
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

    pattern_chap = re.compile(rf"/{re.escape(book_id)}/(\d+)(?:_(\d+))?\.html$")

    container = (
        soup.select_one("ul.all")
        or soup.select_one(".chaplist")
        or soup.select_one(".listmain")
        or soup
    )

    def collect_links(root_node):
        items = []
        seen_chap_ids = set()
        for a in root_node.find_all("a", href=True):
            full_url = urljoin(dir_url, a["href"].strip()).split("#")[0].split("?")[0]
            m = pattern_chap.search(full_url)
            if m:
                chap_id = m.group(1)
                if chap_id not in seen_chap_ids:
                    seen_chap_ids.add(chap_id)
                    items.append({
                        "url": full_url,
                        "chap_id": chap_id,
                        "raw_title": a.get_text(strip=True),
                    })
        return items

    chapters = collect_links(container)
    if len(chapters) < 2:
        chapters = collect_links(soup)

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


def find_next_part_url(
    html_text: str,
    soup: BeautifulSoup,
    current_url: str,
    book_id: str,
    chap_id: str,
    page_idx: int,
    expected_total_parts: int,
    base_prefix: str,
    visited_paths: set[str],
    known_chapter_paths: set[str],
) -> str | None:
    same_chap_pat = re.compile(rf"^/{re.escape(book_id)}/{re.escape(chap_id)}(?:[_-](\d+))?\.html$")
    same_chap_candidates = []

    # 1. Quét tất cả thẻ <a> và <link rel="next"> cùng ID chương (ví dụ 8096_2.html, 8096_3.html)
    for tag in soup.find_all(["a", "link"], href=True):
        href = tag["href"].strip()
        if not href or href.startswith("javascript:"):
            continue
        resolved = urljoin(current_url, href).split("#")[0].split("?")[0]
        parsed_path = urlparse(resolved).path

        if parsed_path in visited_paths:
            continue

        m = same_chap_pat.match(parsed_path)
        if m:
            part_num = int(m.group(1)) if m.group(1) else 1
            same_chap_candidates.append((part_num, resolved))

    # 2. Quét trong mã nguồn HTML / <script> phòng trường hợp web gán link trang 2 bằng JS
    raw_matches = re.findall(
        rf"['\"]([^'\"\s]*?/{re.escape(book_id)}/{re.escape(chap_id)}[_-](\d+)\.html)['\"]",
        html_text,
    )
    for raw_href, part_str in raw_matches:
        resolved = urljoin(current_url, raw_href).split("#")[0].split("?")[0]
        parsed_path = urlparse(resolved).path
        if parsed_path not in visited_paths:
            same_chap_candidates.append((int(part_str), resolved))

    if same_chap_candidates:
        same_chap_candidates.sort(key=lambda x: x[0])
        for part_num, url in same_chap_candidates:
            if part_num > page_idx:
                return url
        return same_chap_candidates[0][1]

    # 3. Quét nút bấm có chữ "下一頁" / "下一页" / rel="next"
    for a in soup.find_all("a", href=True):
        a_text = a.get_text(strip=True)
        rel_val = " ".join(a.get("rel") or [])
        if "next" in rel_val.lower() or re.search(r"下一[頁页部分]|下[頁页]|繼續閱讀|继续阅读", a_text):
            resolved = urljoin(current_url, a["href"].strip()).split("#")[0].split("?")[0]
            parsed_path = urlparse(resolved).path
            if (
                parsed_path
                and parsed_path not in visited_paths
                and parsed_path not in known_chapter_paths
                and not parsed_path.endswith("/dir")
                and not parsed_path.endswith("/")
            ):
                return resolved

    # 4. Nếu tiêu đề ghi rõ (1/2) hoặc (1/3) -> tự ghép URL phần tiếp theo
    if page_idx < expected_total_parts:
        guessed_url = f"{base_prefix}_{page_idx + 1}.html"
        if urlparse(guessed_url).path not in visited_paths:
            return guessed_url

    return None


def fetch_full_chapter(
    fetcher: PageFetcher,
    first_page_url: str,
    fallback_title: str,
    book_id: str,
    known_chapter_paths: set[str],
):
    m_chap = re.search(rf"/{re.escape(book_id)}/(\d+)", first_page_url)
    chap_id = m_chap.group(1) if m_chap else ""
    base_prefix = re.sub(r"(_\d+)?\.html$", "", first_page_url)

    all_paragraphs = []
    chapter_title = re.sub(r"[\(（【]\s*\d+\s*/\s*\d+\s*[\)）】]\s*$", "", fallback_title).strip()
    current_url = first_page_url
    prev_referer = f"https://www.novel543.com/{book_id}/dir"
    page_idx = 1
    expected_total_parts = 1
    visited_paths = set()

    while current_url and page_idx <= 15:
        visited_paths.add(urlparse(current_url).path)
        try:
            html_text = fetcher.get_html(current_url, referer=prev_referer)
        except Exception as err:
            if page_idx == 1:
                raise
            print(f"    [Cảnh báo] Không tải được trang phụ {page_idx} ({current_url}): {err}")
            break

        soup = BeautifulSoup(html_text, "html.parser")

        if page_idx == 1:
            header_texts = []
            for sel in ("h1", "title", ".title", ".chaptername"):
                el = soup.select_one(sel)
                if el and el.get_text(strip=True):
                    header_texts.append(el.get_text(strip=True))

            for h_txt in header_texts:
                m_parts = re.search(r"[\(（【]\s*\d+\s*/\s*(\d+)\s*[\)）】]", h_txt)
                if m_parts:
                    expected_total_parts = max(expected_total_parts, int(m_parts.group(1)))

            h1 = soup.select_one("h1")
            if h1 and h1.get_text(strip=True):
                chapter_title = re.sub(r"[\(（【]\s*\d+\s*/\s*\d+\s*[\)）】]\s*$", "", h1.get_text(strip=True)).strip()

        page_paras = extract_page_paragraphs(soup)
        if page_idx > 1 and not page_paras:
            print(f"    [Cảnh báo] Trang phụ {page_idx} rỗng nội dung, dừng gộp.")
            break

        all_paragraphs.extend(page_paras)

        next_url = find_next_part_url(
            html_text=html_text,
            soup=soup,
            current_url=current_url,
            book_id=book_id,
            chap_id=chap_id,
            page_idx=page_idx,
            expected_total_parts=expected_total_parts,
            base_prefix=base_prefix,
            visited_paths=visited_paths,
            known_chapter_paths=known_chapter_paths,
        )

        if next_url:
            prev_referer = current_url
            page_idx += 1
            current_url = next_url
            time.sleep(random.uniform(0.6, 1.2))
        else:
            break

    if page_idx > 1:
        print(f"    -> Đã gộp trọn vẹn {page_idx} phần của chương này.")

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


def is_overload_error(msg: str) -> bool:
    low = msg.lower()
    return any(k in low for k in ("503", "500", "502", "504", "unavailable", "high demand", "overloaded"))


def is_rate_limit_error(msg: str) -> bool:
    low = msg.lower()
    return any(k in low for k in ("429", "resource_exhausted", "quota"))


class NovelTranslator:
    def __init__(self, api_key: str, glossary: dict):
        self.client = genai.Client(api_key=api_key)
        self.glossary = glossary
        self.working_models = self._detect_working_models()
        self.model_name = self.working_models[0]

    def _detect_working_models(self) -> list[str]:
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

        available = []
        overloaded_backups = []
        for candidate in candidates:
            try:
                resp = self.client.models.generate_content(
                    model=candidate,
                    contents="OK",
                    config=types.GenerateContentConfig(max_output_tokens=5),
                )
                if resp and (resp.text or "").strip():
                    available.append(candidate)
            except Exception as err:
                msg = str(err)
                if is_overload_error(msg):
                    overloaded_backups.append(candidate)
                print(f"[Model] Bỏ qua {candidate}: {err}")

        final_models = available + [m for m in overloaded_backups if m not in available]
        if not final_models:
            raise RuntimeError(f"Không tìm thấy model khả dụng. Danh sách: {discovered}")

        print(f"[Model] Model chính: {final_models[0]} | Dự phòng: {final_models[1:]}")
        return final_models

    def _rotate_model(self):
        if len(self.working_models) <= 1:
            return False
        idx = self.working_models.index(self.model_name) if self.model_name in self.working_models else -1
        next_model = self.working_models[(idx + 1) % len(self.working_models)]
        if next_model != self.model_name:
            print(f"  [Chuyển model] {self.model_name} đang quá tải -> chuyển sang {next_model}")
            self.model_name = next_model
            return True
        return False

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

    def _call_gemini_with_retry(self, contents: str, sys_prompt: str | None = None, temp: float = 0.35) -> str:
        config = types.GenerateContentConfig(
            system_instruction=sys_prompt,
            temperature=temp,
        )
        max_attempts = 5
        for attempt in range(1, max_attempts + 1):
            try:
                resp = self.client.models.generate_content(
                    model=self.model_name,
                    contents=contents,
                    config=config,
                )
                return (resp.text or "").strip()
            except Exception as err:
                msg = str(err)
                if is_rate_limit_error(msg):
                    if attempt < 3:
                        wait = attempt * 20
                        print(f"  [Chạm tốc độ API] Tạm nghỉ {wait}s rồi thử lại ({attempt}/3)...")
                        time.sleep(wait)
                        continue
                    raise DailyQuotaExhausted("Đã chạm giới hạn miễn phí trong ngày của Gemini API.") from err

                if is_overload_error(msg):
                    if attempt < max_attempts:
                        wait = attempt * 15
                        print(f"  [Máy chủ Google quá tải 503] Chờ {wait}s rồi thử lại ({attempt}/{max_attempts})...")
                        time.sleep(wait)
                        if attempt >= 2:
                            self._rotate_model()
                        continue
                    raise TemporaryServerOverload("Máy chủ Google AI đang quá tải diện rộng (503).") from err

                if attempt == max_attempts:
                    raise
                time.sleep(4 * attempt)
        return ""

    def translate_text_simple(self, text: str, instruction: str) -> str:
        return self._call_gemini_with_retry(f"{instruction}\n\n{text}", temp=0.2)

    def translate_chapter(self, chap_num: int, raw_title: str, raw_content: str, prev_context: str = ""):
        sys_prompt = self._build_system_instruction()
        chunks = split_into_chunks(raw_content)
        translated_parts = []
        rolling_context = prev_context
        vi_title = f"Chương {chap_num}"

        for i, chunk in enumerate(chunks, start=1):
            context_note = (
                f"[Ngữ cảnh cuối đoạn trước để giữ đúng xưng hô:\n{rolling_context}\n]\n\n"
                if rolling_context
                else ""
            )

            if i == 1:
                prompt = (
                    f"{context_note}"
                    f"Hãy dịch tiêu đề và nội dung chương truyện tiếng Trung sau sang tiếng Việt.\n"
                    f"Định dạng trả về bắt buộc:\n"
                    f"- Dòng đầu tiên ghi đúng tiêu đề đã dịch theo mẫu: TIÊU ĐỀ: Chương {chap_num}: <Tên chương tiếng Việt>\n"
                    f"- Dòng thứ hai để trống, từ dòng thứ ba trở đi là toàn bộ nội dung đoạn truyện đã dịch đầy đủ, không tóm tắt.\n\n"
                    f"Tiêu đề gốc: {raw_title}\n"
                    f"Nội dung:\n{chunk}"
                )
                raw_out = self._call_gemini_with_retry(prompt, sys_prompt=sys_prompt, temp=0.35)
                lines = raw_out.splitlines()
                if lines and "TIÊU ĐỀ:" in lines[0].upper():
                    parsed_title = re.sub(r"^.*?TIÊU ĐỀ:\s*", "", lines[0], flags=re.IGNORECASE).strip()
                    if parsed_title:
                        vi_title = parsed_title
                    part_vi = "\n".join(lines[1:]).strip()
                else:
                    part_vi = raw_out
            else:
                prompt = (
                    f"{context_note}"
                    f"Hãy dịch tiếp đầy đủ, sát nghĩa và mượt mà phần {i}/{len(chunks)} của {vi_title}:\n\n"
                    f"{chunk}"
                )
                part_vi = self._call_gemini_with_retry(prompt, sys_prompt=sys_prompt, temp=0.35)

            translated_parts.append(part_vi)
            tail_paras = [p.strip() for p in part_vi.splitlines() if p.strip()]
            rolling_context = "\n".join(tail_paras[-2:])[-500:]
            time.sleep(1.0)

        full_vi = "\n\n".join(translated_parts)
        return vi_title, full_vi, rolling_context


def load_state() -> dict:
    if STATE_FILE.exists():
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        data.setdefault("processed_urls", {})
        data.setdefault("next_chapter_num", 1)
        data.setdefault("last_context", "")
        return data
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
    parser.add_argument("--limit", type=int, default=60)
    args = parser.parse_args()

    if MORE_FLAG_FILE.exists():
        MORE_FLAG_FILE.unlink()

    book_id = extract_book_id(args.url)
    glossary = load_glossary()
    state = load_state()
    CHAPTERS_DIR.mkdir(parents=True, exist_ok=True)

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise EnvironmentError("Thiếu biến môi trường GEMINI_API_KEY.")

    translator = NovelTranslator(api_key, glossary)
    quota_stopped = False
    translated_count = 0
    remaining_after_run = 0

    with PageFetcher() as fetcher:
        print(f"Đang quét mục lục: {args.url}")
        dir_html = fetcher.get_html(args.url)
        raw_book_title, all_chapters = parse_directory(dir_html, args.url, book_id)
        print(f"Tên gốc: '{raw_book_title}' | Tổng số chương trên web: {len(all_chapters)}")

        if not all_chapters:
            raise RuntimeError("Không tìm thấy link chương nào (có thể bị Cloudflare chặn).")

        ensure_book_meta(book_id, args.url, raw_book_title, translator)

        known_chapter_paths = {urlparse(ch["url"]).path for ch in all_chapters}
        processed = state["processed_urls"]
        pending = [ch for ch in all_chapters if ch["url"] not in processed]
        print(f"Đã dịch: {len(processed)} chương | Còn tồn đọng: {len(pending)} chương")

        if not pending:
            print("Đã dịch đủ toàn bộ chương hiện có!")
            return

        to_process = pending[: args.limit]

        for item in to_process:
            chap_num = state["next_chapter_num"]
            print(f"--> [{chap_num}/{len(all_chapters)}] Đang xử lý: {item['raw_title']}")

            try:
                raw_title, raw_content = fetch_full_chapter(
                    fetcher=fetcher,
                    first_page_url=item["url"],
                    fallback_title=item["raw_title"],
                    book_id=book_id,
                    known_chapter_paths=known_chapter_paths,
                )
                if len(raw_content) < 50:
                    print("  [Bỏ qua] Nội dung chương quá ngắn.")
                    continue

                vi_title, vi_content, new_context = translator.translate_chapter(
                    chap_num, raw_title, raw_content, state.get("last_context", "")
                )
            except DailyQuotaExhausted as q_err:
                print(f"\n[Tạm dừng an toàn] {q_err}")
                print("Hệ thống sẽ lưu toàn bộ các chương đã dịch được trong lượt này và tự chạy tiếp khi Google mở lại quota.")
                quota_stopped = True
                break
            except TemporaryServerOverload as srv_err:
                print(f"\n[Tạm nghỉ do máy chủ Google quá tải] {srv_err}")
                print("Hệ thống sẽ lưu ngay các chương đã dịch được trong lượt này rồi tự khởi động lại lô tiếp theo.")
                break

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
            time.sleep(random.uniform(1.0, 2.0))

        remaining_after_run = len(all_chapters) - len(state["processed_urls"])

    if translated_count > 0:
        print(f"\nĐã dịch thêm {translated_count} chương (Còn lại {remaining_after_run} chương). Đang đóng gói EPUB và Web...")
        subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "build_site_and_epub.py")],
            check=True,
        )
        print("Cập nhật Web và EPUB thành công!")

    if remaining_after_run > 0 and not quota_stopped:
        MORE_FLAG_FILE.write_text(str(remaining_after_run), encoding="utf-8")
        print(f"Vẫn còn {remaining_after_run} chương chưa dịch -> đã bật tín hiệu tự động chạy tiếp lô kế tiếp.")


if __name__ == "__main__":
    main()
