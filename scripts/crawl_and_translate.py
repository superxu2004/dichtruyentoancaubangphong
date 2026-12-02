import argparse, json, os, random, re, subprocess, sys, time
from pathlib import Path
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests
from google import genai
from google.genai import types

DEFAULT_DIR_URL = "https://www.novel543.com/0217319021/dir"
ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
CHAPTERS_DIR = DATA_DIR / "chapters"
SCRIPTS_DIR = ROOT_DIR / "scripts"
META_FILE = DATA_DIR / "book_meta.json"
GLOSSARY_FILE = DATA_DIR / "glossary.json"
STATE_FILE = DATA_DIR / "state.json"
MORE_FLAG_FILE = ROOT_DIR / ".has_more"

JUNK_RE = re.compile(
    r"novel543|本章未完|請翻頁|请翻页|點擊下一頁|点击下一页|繼續閱讀|继续阅读|請記住本站|最新章節|溫馨提示|免費閱讀|手機閱讀|筆趣閣",
    re.I,
)


class StopBatch(Exception):
    def __init__(self, msg: str, quota_hit: bool = False):
        super().__init__(msg)
        self.quota_hit = quota_hit


class Fetcher:
    def __init__(self):
        self.s = cffi_requests.Session(impersonate="chrome")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.s.close()

    def get(self, url: str, referer: str = "https://www.novel543.com/") -> str:
        headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
            "Referer": referer,
        }
        for i in range(1, 4):
            try:
                r = self.s.get(url, headers=headers, timeout=25)
                if r.status_code == 403:
                    raise RuntimeError("HTTP 403")
                r.raise_for_status()
                r.encoding = r.encoding or "utf-8"
                if "Just a moment..." in r.text or "Checking your browser" in r.text:
                    raise RuntimeError("Cloudflare Challenge")
                return r.text
            except Exception:
                if i == 3:
                    raise
                time.sleep(i * 3 + random.uniform(0.5, 1.5))
        raise RuntimeError(url)


def parse_dir(html_text: str, dir_url: str, book_id: str):
    soup = BeautifulSoup(html_text, "html.parser")
    title = ""
    for sel in ("h1", ".title", ".book-title", "title"):
        el = soup.select_one(sel)
        if el and el.get_text(strip=True):
            title = re.sub(r"[-_|｜].*$", "", el.get_text(strip=True)).strip()
            break

    pat = re.compile(rf"/{re.escape(book_id)}/(\d+)(?:_(\d+))?\.html$")
    box = soup.select_one("ul.all, .chaplist, .listmain") or soup
    chapters, seen = [], set()
    for root in (box, soup):
        chapters, seen = [], set()
        for a in root.find_all("a", href=True):
            u = urljoin(dir_url, a["href"].strip()).split("#")[0].split("?")[0]
            m = pat.search(u)
            if m and m.group(1) not in seen:
                seen.add(m.group(1))
                chapters.append({"url": u, "chap_id": m.group(1), "raw_title": a.get_text(strip=True)})
        if len(chapters) >= 2:
            break
    return title, chapters


def extract_paras(soup: BeautifulSoup) -> list[str]:
    box = soup.select_one("div.content, .chapter-content, #chaptercontent, article")
    if not box:
        box = max(soup.find_all("div"), key=lambda d: len(d.find_all("p", recursive=False)), default=None)
    if not box:
        return []
    for bad in box.select("script, style, ins, .ads, .adv, a"):
        bad.decompose()
    p_tags = box.find_all("p")
    lines = [p.get_text(" ", strip=True) for p in p_tags] if p_tags else box.get_text("\n", strip=True).splitlines()
    return [ln.strip() for ln in lines if len(ln.strip()) > 1 and not JUNK_RE.search(ln)]


def find_next_part(html_text: str, soup: BeautifulSoup, cur_url: str, book_id: str, chap_id: str,
                   page_idx: int, total_parts: int, base_prefix: str, visited: set[str], known_chaps: set[str]):
    same_pat = re.compile(rf"^/{re.escape(book_id)}/{re.escape(chap_id)}(?:[_-](\d+))?\.html$")
    cands = []
    for tag in soup.find_all(["a", "link"], href=True):
        href = tag["href"].strip()
        if not href or href.startswith("javascript:"):
            continue
        u = urljoin(cur_url, href).split("#")[0].split("?")[0]
        p = urlparse(u).path
        m = same_pat.match(p)
        if m and p not in visited:
            cands.append((int(m.group(1) or 1), u))

    for raw_href, p_str in re.findall(rf"['\"]([^'\"\s]*?{re.escape(chap_id)}[_-](\d+)\.html)['\"]", html_text):
        u = urljoin(cur_url, raw_href).split("#")[0].split("?")[0]
        p = urlparse(u).path
        if p not in visited and same_pat.match(p):
            cands.append((int(p_str), u))

    if cands:
        cands.sort(key=lambda x: x[0])
        for p_num, u in cands:
            if p_num > page_idx:
                return u
        return cands[0][1]

    for a in soup.find_all("a", href=True):
        txt = a.get_text(strip=True)
        rel = " ".join(a.get("rel") or []).lower()
        if "next" in rel or re.search(r"下一[頁页部分]|下[頁页]|繼續閱讀|继续阅读", txt):
            u = urljoin(cur_url, a["href"].strip()).split("#")[0].split("?")[0]
            p = urlparse(u).path
            if p and p not in visited and p not in known_chaps and not p.endswith(("/dir", "/")):
                return u

    if page_idx < total_parts:
        u = f"{base_prefix}_{page_idx + 1}.html"
        if urlparse(u).path not in visited:
            return u
    return None


def fetch_chapter(fetcher: Fetcher, first_url: str, fallback_title: str, book_id: str, known_chaps: set[str]):
    m_id = re.search(rf"/{re.escape(book_id)}/(\d+)", first_url)
    chap_id = m_id.group(1) if m_id else ""
    base_prefix = re.sub(r"(_\d+)?\.html$", "", first_url)
    title = re.sub(r"[\(（【]\s*\d+\s*/\s*\d+\s*[\)）】]\s*$", "", fallback_title).strip()
    cur_url, ref = first_url, f"https://www.novel543.com/{book_id}/dir"
    all_paras, visited, page_idx, total_parts = [], set(), 1, 1

    while cur_url and page_idx <= 15:
        visited.add(urlparse(cur_url).path)
        try:
            html_text = fetcher.get(cur_url, referer=ref)
        except Exception as e:
            if page_idx == 1:
                raise
            print(f"    [Cảnh báo] Lỗi tải phần {page_idx}: {e}")
            break

        soup = BeautifulSoup(html_text, "html.parser")
        if page_idx == 1:
            for sel in ("h1", "title", ".title"):
                el = soup.select_one(sel)
                if el:
                    t = el.get_text(strip=True)
                    mp = re.search(r"[\(（【]\s*\d+\s*/\s*(\d+)\s*[\)）】]", t)
                    if mp:
                        total_parts = max(total_parts, int(mp.group(1)))
            h1 = soup.select_one("h1")
            if h1 and h1.get_text(strip=True):
                title = re.sub(r"[\(（【]\s*\d+\s*/\s*\d+\s*[\)）】]\s*$", "", h1.get_text(strip=True)).strip()

        paras = extract_paras(soup)
        print(f"    [Phần {page_idx}] Tải được {len(paras)} đoạn văn ({cur_url})")
        if page_idx > 1 and not paras:
            break
        all_paras.extend(paras)

        nxt = find_next_part(html_text, soup, cur_url, book_id, chap_id, page_idx, total_parts, base_prefix, visited, known_chaps)
        if not nxt:
            break
        ref, cur_url, page_idx = cur_url, nxt, page_idx + 1
        time.sleep(random.uniform(0.6, 1.2))

    print(f"    -> Tổng cộng gộp {page_idx} phần ({len(all_paras)} đoạn văn).")
    return title, "\n\n".join(all_paras)


class Translator:
    def __init__(self, api_key: str, glossary: dict):
        self.client = genai.Client(api_key=api_key)
        self.glossary = glossary
        self.models = self._init_models()
        self.model = self.models[0]

    def _init_models(self) -> list[str]:
        skip = ("embedding", "imagen", "veo", "aqa", "tts", "audio", "robotics", "computer-use", "deep-research")
        found = []
        try:
            for m in self.client.models.list():
                n = getattr(m, "name", "") or ""
                if n and not any(k in n.lower() for k in skip):
                    acts = getattr(m, "supported_actions", None) or []
                    if not acts or "generateContent" in acts:
                        found.append(n)
        except Exception:
            pass

        def score(x: str) -> int:
            l = x.lower()
            return 0 if "hydrogen" in l else 1 if "3.5-flash" in l else 2 if "3-flash" in l else 3 if "flash" in l else 4

        cands = list(dict.fromkeys(sorted(found, key=score) + ["hydrogen", "gemini-3.5-flash-lite", "gemini-flash-latest", "gemini-3-flash-preview"]))
        ok, backup = [], []
        for c in cands:
            try:
                r = self.client.models.generate_content(model=c, contents="OK", config=types.GenerateContentConfig(max_output_tokens=5))
                if r and (r.text or "").strip():
                    ok.append(c)
            except Exception as e:
                if any(k in str(e).lower() for k in ("503", "unavailable", "high demand")):
                    backup.append(c)
        res = ok + [m for m in backup if m not in ok]
        if not res:
            raise RuntimeError("Không có model khả dụng.")
        print(f"[Model] Chính: {res[0]} | Dự phòng: {res[1:]}")
        return res

    def _sys_prompt(self) -> str:
        rules = "\n".join(f"- {r}" for r in self.glossary.get("style_rules", []))
        terms = "\n".join(f"- {k} -> {v}" for k, v in self.glossary.get("terms", {}).items()) or "(Giữ nhất quán tên riêng Hán Việt)"
        return (
            f"Bạn là dịch giả tiểu thuyết chuyên nghiệp ({self.glossary.get('genre', 'Tiểu thuyết Trung Quốc')}).\n"
            f"Quy tắc:\n{rules}\n- Chỉ trả về đúng bản dịch tiếng Việt, không tóm tắt, không lời thừa.\n\nTừ điển:\n{terms}"
        )

    def ask(self, prompt: str, sys_msg: str | None = None, temp: float = 0.35) -> str:
        cfg = types.GenerateContentConfig(system_instruction=sys_msg, temperature=temp)
        for attempt in range(1, 6):
            try:
                r = self.client.models.generate_content(model=self.model, contents=prompt, config
