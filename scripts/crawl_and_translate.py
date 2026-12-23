import argparse, json, os, random, re, subprocess, sys, time
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse
from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests
from google import genai
from google.genai import types

PROXY_ENDPOINT = os.getenv("CF_PROXY_URL", "https://dichtruyentoancaubangphong.pages.dev/api/proxy")
EXTRA_LLM_KEY = os.getenv("EXTRA_LLM_API_KEY", "").strip()
_default_base = "https://api.groq.com/openai/v1" if EXTRA_LLM_KEY.startswith("gsk_") else "https://openrouter.ai/api/v1"
EXTRA_LLM_BASE_URL = (os.getenv("EXTRA_LLM_BASE_URL", "").strip() or _default_base).rstrip("/")
_raw_extra_models = [
    m.strip()
    for m in re.split(r"[,;\n]+", os.getenv("EXTRA_LLM_MODEL", ""))
    if m.strip() and not m.strip().startswith(("gsk_", "sk-", "AQ.", "AIza", "http://", "https://"))
]
EXTRA_LLM_MODELS = _raw_extra_models or (
    ["llama-3.3-70b-versatile"] if "groq.com" in EXTRA_LLM_BASE_URL else ["deepseek/deepseek-chat-v3-0324:free"]
)

SOURCES = [
    {
        "name": "novel543",
        "type": "novel543",
        "url": "https://www.novel543.com/0217319021/dir",
        "referer": "https://www.novel543.com/",
    },
    {
        "name": "ixdzs8.com",
        "type": "ixdzs8",
        "url": "https://ixdzs8.com/read/508217/",
        "referer": "https://ixdzs8.com/",
    },
    {
        "name": "m.xsw.tw",
        "type": "xsw_tw",
        "url": "https://m.xsw.tw/1755855/",
        "referer": "https://m.xsw.tw/",
    },
]

ROOT = Path(__file__).resolve().parent.parent
DATA, CHAPS, SCRIPTS = ROOT / "data", ROOT / "data" / "chapters", ROOT / "scripts"
META, GLOSSARY, STATE, FLAG = DATA / "book_meta.json", DATA / "glossary.json", DATA / "state.json", ROOT / ".has_more"
JUNK = re.compile(
    r"novel543|xsw\.tw|ixdzs8|愛下電子書|爱下电子书|小說網|小说网|本章未完|請翻頁|请翻页|點擊下一頁|点击下一页|請點擊下一頁|请点击下一页|繼續閱讀|继续阅读|請記住本站|請收藏本站|请收藏本站|最新章節|溫馨提示|免費閱讀|手機閱讀|手機版|手机版|筆趣閣|章節報錯|章节报错|加入書籤|加入书签",
    re.I,
)
SKIP_LINK_TXT = re.compile(
    r"^(?:首[頁页]|書架|书架|目錄|目录|完整目錄|全部章節|開始閱讀|开始阅读|最新章節|上一[頁页]|下一[頁页]|尾[頁页]|倒序|正序|推薦|推荐|排行|分類|分类|搜索|登入|登錄|註冊)$"
)
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
THINK_RE = re.compile(r"<think>[\s\S]*?</think>", re.I)
REFUSAL_RE = re.compile(
    r"không thể cung cấp bản dịch|không thể dịch toàn bộ|không thể dịch chi tiết|không thể thực hiện yêu cầu|"
    r"tôi có thể tóm tắt|tóm tắt chương\s*\d*|diễn biến chính trong chương|bạn có muốn tôi tóm tắt|"
    r"vi phạm bản quyền|bản quyền tác giả|i cannot provide|i can'?t provide|i cannot translate|"
    r"i can'?t translate|cannot translate the full|as an ai\b|là một mô hình ngôn ngữ",
    re.I,
)
SAFETY_OFF = [
    types.SafetySetting(category=types.HarmCategory.HARM_CATEGORY_HARASSMENT, threshold=types.HarmBlockThreshold.BLOCK_NONE),
    types.SafetySetting(category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH, threshold=types.HarmBlockThreshold.BLOCK_NONE),
    types.SafetySetting(category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT, threshold=types.HarmBlockThreshold.BLOCK_NONE),
    types.SafetySetting(category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT, threshold=types.HarmBlockThreshold.BLOCK_NONE),
]
MAX_RUN_SEC = 22 * 60
PART_MAP = {"thượng": 1, "trung": 2, "hạ": 3}

UP_VI = "A-ZÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚĂĐĨŨƠƯẠẢẤẦẨẪẬẮẰẲẴẶẸẺẼỀỀỂỄỆỈỊỌỎỐỒỔỖỘỚỜỞỠỢỤỦỨỪỬỮỰỲỴÝỶỸ"
LO_VI = "a-zàáâãèéêìíòóôõùúăđĩũơưạảấầẩẫậắằẳẵặẹẻẽềềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵýỷỹ"
WORD_RE = re.compile(rf"[{UP_VI}{LO_VI}]+")
VI_UNIQUE = set("ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵĂÂĐÊÔƠƯÀÁẢÃẠẰẮẲẴẶẦẤẨẪẬÈÉẺẼẸỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌỒỐỔỖỘỜỚỞỠỢÙÚỦŨỤỪỨỬỮỰỲÝỶỸỴ")
VOWELS = set("aeiouyăâêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ")
SAC_NANG = set("áắấéếíóốớúứýạặậẹệịọộợụựỵ")
ALL_TONED = set("àáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ")
VALID_ONSETS = {"", "b", "c", "ch", "d", "đ", "g", "gh", "gi", "h", "k", "kh", "l", "m", "n", "ng", "ngh", "nh", "p", "ph", "qu", "r", "s", "t", "th", "tr", "v", "x"}
VALID_CODAS = {"", "c", "ch", "m", "n", "ng", "nh", "p", "t"}
STOP_CODAS = {"c", "ch", "p", "t"}


def is_suspicious_vi_word(w):
    if not any(ch in VI_UNIQUE for ch in w):
        return False
    if any(ch.isupper() for ch in w[1:]) and not w.isupper():
        return True
    wl = w.lower()
    if len(wl) > 7:
        return True
    if wl.startswith("qu") and len(wl) > 2 and wl[2] in VOWELS:
        onset, rest = "qu", wl[2:]
    elif wl.startswith("gi") and len(wl) > 2 and wl[2] in VOWELS:
        onset, rest = "gi", wl[2:]
    else:
        i = 0
        while i < len(wl) and wl[i] not in VOWELS:
            i += 1
        onset, rest = wl[:i], wl[i:]
    if onset not in VALID_ONSETS:
        return True
    j = 0
    while j < len(rest) and rest[j] in VOWELS:
        j += 1
    vowel_blk, coda = rest[:j], rest[j:]
    if not vowel_blk or len(vowel_blk) > 3:
        return True
    if any(ch in VOWELS for ch in coda) or coda not in VALID_CODAS:
        return True
    if sum(1 for ch in vowel_blk if ch in ALL_TONED) > 1:
        return True
    if coda in STOP_CODAS and not any(ch in SAC_NANG for ch in vowel_blk):
        return True
    return False


def find_suspicious_vi_words(text):
    return [w for w in WORD_RE.findall(text or "") if is_suspicious_vi_word(w)]


def check_translation_valid(zh_text, vi_text, min_ratio=2.0):
    vi_clean = (vi_text or "").strip()
    if not vi_clean:
        return False, "Bản dịch trống"
    if REFUSAL_RE.search(vi_clean):
        return False, "AI từ chối dịch / tự chuyển sang tóm tắt"
    zh_cjk = len(CJK_CHAR_RE.findall(zh_text or ""))
    if zh_cjk >= 100:
        ratio = len(vi_clean) / zh_cjk
        if ratio < min_ratio:
            return False, f"Bản dịch quá ngắn/bị cắt bớt ({len(vi_clean)} ký tự Việt / {zh_cjk} chữ Hán, tỷ lệ {ratio:.2f}x)"
    return True, ""


def split_sentences_keep_sep(text):
    parts, last = [], 0
    for m in re.finditer(r'[.!?…]["”\'’]?\s+', text):
        parts.append(text[last:m.end()])
        last = m.end()
    if last < len(text):
        parts.append(text[last:])
    return parts


def parse_chap_range(spec):
    nums = []
    for part in re.split(r"[\s,;]+", (spec or "").strip()):
        if not part:
            continue
        m = re.match(r"^(\d+)\s*-\s*(\d+)$", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a <= b:
                nums.extend(range(a, b + 1))
        elif part.isdigit():
            nums.append(int(part))
    return sorted(set(nums))


def extract_zh_num(title):
    t = (title or "").strip()
    m = re.search(r"第\s*(\d+)\s*[章話话回節节]", t)
    if m:
        return int(m.group(1))
    m = re.match(r"^\s*(\d{1,5})\s*[\.、:：\-\s]", t)
    if m:
        return int(m.group(1))
    return None


def zh_title_core(title):
    t = (title or "").strip()
    t = re.sub(r"[\(（【]\s*\d+\s*/\s*\d+\s*[\)）】]\s*$", "", t)
    t = re.sub(r"^(?:第\s*\d+\s*[章話话回節节]|\d{1,5}\s*[\.、:：\-])\s*", "", t)
    return "".join(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff0-9]+", t))


def title_similarity(t1, t2):
    c1, c2 = zh_title_core(t1), zh_title_core(t2)
    if not c1 or not c2:
        return 0.0
    if c1 == c2:
        return 1.0
    if (c1 in c2 or c2 in c1) and min(len(c1), len(c2)) >= 3:
        return min(len(c1), len(c2)) / max(len(c1), len(c2))
    s1, s2 = set(c1), set(c2)
    return len(s1 & s2) / max(1, len(s1 | s2))


def norm_url_key(u):
    return (u or "").split("#")[0].split("?")[0]


def norm_title(num, raw):
    clean = re.sub(r"^(?:(?:chương|chuong|第)\s*\d+\s*(?:chương|章)?\s*[:：.\-–—]*\s*)+", "", (raw or "").strip(), flags=re.I).strip()
    m_tth = re.search(r"[\(（【]?\s*(Thượng|Trung|Hạ)\s*[\)）】]?\s*$", clean, flags=re.I)
    if m_tth:
        base = clean[:m_tth.start()].strip()
        clean = f"{base} ({PART_MAP[m_tth.group(1).lower()]})"
    else:
        m_num = re.search(r"(?:^|\s|[-–—:：])(\d+)\s*$", clean)
        if m_num and 1 <= int(m_num.group(1)) <= 20:
            base = clean[:m_num.start()].strip(" -–—:：")
            if base:
                clean = f"{base} ({int(m_num.group(1))})"
    return f"Chương {num}: {clean}" if clean else f"Chương {num}"


def get_recent_titles(current_num, count=3):
    titles = []
    for n in range(max(1, current_num - count), current_num):
        p = CHAPS / f"{n:04d}.json"
        if p.exists():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                titles.append(d.get("title", ""))
            except Exception:
                pass
    return [t for t in titles if t]


def get_prev_context(current_num):
    if current_num <= 1:
        return ""
    p = CHAPS / f"{current_num - 1:04d}.json"
    if not p.exists():
        return ""
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        lines = [x.strip() for x in (d.get("content") or "").splitlines() if x.strip()]
        return "\n".join(lines[-8:])[-1600:]
    except Exception:
        return ""


class StopBatch(Exception):
    def __init__(self, msg, quota=False):
        super().__init__(msg)
        self.quota = quota


class Fetcher:
    def __init__(self):
        self.s = cffi_requests.Session(impersonate="chrome")
        self.proxy_hosts = set()
        self.insecure_hosts = set()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.s.close()

    def _check_html(self, r):
        ct = (r.headers.get("content-type") or "").lower()
        if "charset=" not in ct:
            head = r.content[:2048].decode("ascii", errors="ignore")
            m = re.search(r"charset\s*=\s*['\"]?([a-zA-Z0-9_-]+)", head, re.I)
            r.encoding = m.group(1) if m else "utf-8"
        txt = r.text
        if any(k in txt for k in ("Just a moment...", "Checking your browser", "Enable JavaScript and cookies")):
            raise RuntimeError("Cloudflare Challenge")
        return txt

    def _get_via_proxy(self, url, ref):
        if not PROXY_ENDPOINT:
            raise RuntimeError("Chưa cấu hình PROXY_ENDPOINT")
        p_url = f"{PROXY_ENDPOINT}?url={quote(url, safe='')}&ref={quote(ref, safe='')}"
        for i in range(1, 3):
            try:
                r = self.s.get(p_url, timeout=18)
                if r.status_code in (403, 404):
                    up = r.headers.get("X-Upstream-Status", "")
                    tag = f"nguồn trả {up}" if up else "chưa deploy /api/proxy"
                    raise RuntimeError(f"Proxy HTTP {r.status_code} ({tag})")
                r.raise_for_status()
                return self._check_html(r)
            except Exception:
                if i == 2:
                    raise
                time.sleep(1.5)

    def get(self, url, ref=None):
        p = urlparse(url)
        host = p.netloc
        if not ref:
            ref = f"{p.scheme}://{host}/"

        if host in self.proxy_hosts:
            return self._get_via_proxy(url, ref)

        hdrs = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
            "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
            "Referer": ref,
        }
        direct_err = None
        for i in range(1, 3):
            try:
                r = self.s.get(url, headers=hdrs, timeout=14, verify=(host not in self.insecure_hosts))
                if r.status_code in (403, 404):
                    direct_err = RuntimeError(f"HTTP {r.status_code}")
                    break
                r.raise_for_status()
                return self._check_html(r)
            except Exception as e:
                direct_err = e
                low = str(e).lower()
                if host not in self.insecure_hosts and any(
                    k in low for k in ("ssl certificate", "curl: (60)", "unable to get local issuer", "certificate verify failed")
                ):
                    self.insecure_hosts.add(host)
                    continue
                if "Cloudflare Challenge" in str(e):
                    break
                if i < 2:
                    time.sleep(1.0)

        if PROXY_ENDPOINT:
            try:
                txt = self._get_via_proxy(url, ref)
                self.proxy_hosts.add(host)
                return txt
            except Exception as pe:
                raise RuntimeError(f"Trực tiếp: {direct_err} | Qua Proxy: {pe}") from pe
        raise direct_err

    def post_json(self, url, data, ref=None):
        p = urlparse(url)
        host = p.netloc
        hdrs = {
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
            "Referer": ref or f"{p.scheme}://{host}/",
            "X-Requested-With": "XMLHttpRequest",
        }
        r = self.s.post(url, data=data, headers=hdrs, timeout=15, verify=(host not in self.insecure_hosts))
        r.raise_for_status()
        return r.json()


def parse_dir_novel543(html, url):
    bid = re.search(r"novel543\.com/(\d+)", url).group(1)
    soup = BeautifulSoup(html, "html.parser")
    el = soup.select_one("h1, .title, .book-title, title")
    title = re.sub(r"[-_|｜].*$", "", el.get_text(strip=True)).strip() if el else ""
    p1 = re.compile(rf"/{re.escape(bid)}/\d+_(\d+)\.html$")
    p2 = re.compile(rf"/{re.escape(bid)}/(\d+)\.html$")
    uls = soup.select(".chaplist ul")
    roots = [max(uls, key=lambda u: len(u.find_all("a", href=True)))] if uls else []
    roots += [soup.select_one("ul.all, .listmain") or soup, soup]
    for root in roots:
        for pat in (p1, p2):
            chaps, seen = [], set()
            for a in root.find_all("a", href=True):
                u = urljoin(url, a["href"].strip()).split("#")[0].split("?")[0]
                if pat.search(u) and u not in seen:
                    seen.add(u)
                    chaps.append({"url": u, "title": a.get_text(strip=True)})
            if len(chaps) >= 2:
                m0, m1 = pat.search(chaps[0]["url"]), pat.search(chaps[-1]["url"])
                if m0 and m1 and int(m0.group(1)) > int(m1.group(1)):
                    chaps.reverse()
                return title, chaps
    return title, []


def parse_dir_ixdzs8(html, url, f=None):
    m_bid = re.search(r"/read/(\d+)", url)
    bid = m_bid.group(1) if m_bid else ""
    soup = BeautifulSoup(html, "html.parser")
    el = soup.select_one("h1, .n-text h1, .title, title")
    title = re.sub(r"[-_|｜].*$", "", el.get_text(strip=True)).strip() if el else ""

    pat = re.compile(rf"/read/{re.escape(bid)}/p(\d+)\.html$", re.I)
    found = {}
    for a in soup.find_all("a", href=True):
        u = urljoin(url, a["href"].strip()).split("#")[0].split("?")[0]
        m = pat.search(urlparse(u).path)
        if not m:
            continue
        pid = int(m.group(1))
        txt = a.get_text(" ", strip=True)
        if txt and not SKIP_LINK_TXT.match(txt) and pid not in found:
            found[pid] = {"url": u, "title": txt}

    if len(found) < 10 and f is not None and bid:
        try:
            res = f.post_json("https://ixdzs8.com/novel/clist/", {"bid": bid}, ref=url)
            items = res.get("data") if isinstance(res, dict) else None
            if isinstance(items, list):
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    oid = it.get("ordernum") or it.get("id")
                    ct = (it.get("title") or "").strip()
                    if oid and ct:
                        pid = int(oid)
                        found[pid] = {"url": f"https://ixdzs8.com/read/{bid}/p{pid}.html", "title": ct}
        except Exception:
            pass

    if not found:
        return title, []
    chaps = [found[k] for k in sorted(found.keys())]
    return title, chaps


def _extract_xsw_links(container, base_url, bid):
    chap_pat = re.compile(rf"/{re.escape(bid)}/\d+(?:_\d+)?(?:\.html)?$", re.I)
    alt_pat = re.compile(r"/\d+/\d+\.html$", re.I)
    chaps, seen = [], set()
    for a in container.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:")):
            continue
        u = urljoin(base_url, href).split("#")[0].split("?")[0]
        path = urlparse(u).path
        if path.rstrip("/") == f"/{bid}" or re.search(r"/(?:all|index|dir|page|list)[^/]*\.html$", path, re.I):
            continue
        if not (chap_pat.search(path) or (bid in path and alt_pat.search(path))):
            continue
        txt = a.get_text(" ", strip=True)
        if not txt or SKIP_LINK_TXT.match(txt):
            continue
        if u not in seen:
            seen.add(u)
            chaps.append({"url": u, "title": txt})
    return chaps


def _order_xsw_list(chaps):
    if len(chaps) < 2:
        return chaps
    nums = [extract_zh_num(c["title"]) for c in chaps]
    valid = [n for n in nums if n is not None]
    if len(valid) >= 2:
        n_first, n_last = valid[0], valid[-1]
        has_jump = any(
            nums[i - 1] is not None and nums[i] is not None and abs(nums[i] - nums[i - 1]) > 50
            for i in range(1, len(nums))
        )
        if has_jump:
            with_num = [(extract_zh_num(c["title"]), idx, c) for idx, c in enumerate(chaps) if extract_zh_num(c["title"]) is not None]
            with_num.sort(key=lambda x: (x[0], x[1]))
            return [x[2] for x in with_num]
        if n_first > n_last:
            return list(reversed(chaps))
    return chaps


def parse_dir_xsw_tw(html, url, f=None):
    m_bid = re.search(r"/(\d+)/?", urlparse(url).path)
    bid = m_bid.group(1) if m_bid else ""
    soup = BeautifulSoup(html, "html.parser")
    el = soup.select_one("h1, .book-title, .title, title")
    title = re.sub(r"[-_|｜].*$", "", el.get_text(strip=True)).strip() if el else ""

    def pick_best_from_soup(sp, base_u):
        blocks = []
        for box in sp.select("ul, dl, .last9, .chapter, .directoryArea, .listmain, .chaplist"):
            cs = _extract_xsw_links(box, base_u, bid)
            if len(cs) >= 2:
                max_n = max((extract_zh_num(c["title"]) or 0) for c in cs)
                blocks.append((max_n, len(cs), cs))
        if blocks:
            blocks.sort(key=lambda x: (x[0], x[1]), reverse=True)
            best = _order_xsw_list(blocks[0][2])
            return best, blocks[0][0]
        all_links = _order_xsw_list(_extract_xsw_links(sp, base_u, bid))
        max_n = max(((extract_zh_num(c["title"]) or 0) for c in all_links), default=0)
        return all_links, max_n

    chaps, max_n = pick_best_from_soup(soup, url)

    if f is not None and (not chaps or max_n < 100):
        for a in soup.find_all("a", href=True):
            txt = a.get_text(" ", strip=True)
            href = a["href"].strip()
            if re.search(r"全部章節|完整目錄|查看目錄|章節目錄|all\.html", f"{txt} {href}", re.I):
                full_u = urljoin(url, href).split("#")[0]
                if norm_url_key(full_u) != norm_url_key(url):
                    try:
                        sub_html = f.get(full_u, url)
                        sub_chaps, sub_max = pick_best_from_soup(BeautifulSoup(sub_html, "html.parser"), full_u)
                        if sub_max > max_n or len(sub_chaps) > len(chaps):
                            return title, sub_chaps
                    except Exception:
                        pass
                break

    return title, chaps


def parse_dir_by_source(src, html, f=None):
    st = src["type"]
    if st == "novel543":
        return parse_dir_novel543(html, src["url"])
    if st == "ixdzs8":
        return parse_dir_ixdzs8(html, src["url"], f=f)
    return parse_dir_xsw_tw(html, src["url"], f=f)


def get_paras(soup):
    box = soup.select_one(
        "div.chapter-content .content, div.chapter-content, article.page-content, section.page-content, .page-content, #nr1, #nr, #chaptercontent, #content, .novelcontent, div.content, .read-content, .txtnav, article"
    )
    if not box:
        box = max(soup.find_all("div"), key=lambda d: len(d.find_all("p", recursive=False)), default=None)
    if not box:
        return []
    for b in box.select("script, style, ins, .ads, .adv, a, .foot-nav, .page_chapter, .bottem, .read_nav, .nr_page, .abg, .ad_content, amp-ad"):
        b.decompose()
    ps = [p for p in box.find_all("p") if p.get_text(strip=True)]
    box_txt_len = len(box.get_text("", strip=True))
    ps_txt_len = sum(len(p.get_text("", strip=True)) for p in ps)
    if len(ps) >= 3 and ps_txt_len >= box_txt_len * 0.5:
        lines = [p.get_text(" ", strip=True) for p in ps]
    else:
        for br in box.find_all("br"):
            br.replace_with("\n")
        lines = box.get_text("\n", strip=True).splitlines()
    return [x.strip() for x in lines if len(x.strip()) > 1 and not JUNK.search(x)]


def next_part(src_type, html, soup, cur, base_prefix, stem_path, fname, idx, total, stem_url, visited, known):
    if src_type == "ixdzs8":
        return None

    if src_type == "xsw_tw":
        for sel in ("#pb_next[href]", "#next_url[href]", "a.next_page[href]", "a.next[href]"):
            nxt_el = soup.select_one(sel)
            if not nxt_el:
                continue
            txt = nxt_el.get_text(" ", strip=True)
            href = nxt_el["href"].strip()
            if not href or href.startswith(("#", "javascript:")):
                continue
            u = urljoin(cur, href).split("#")[0].split("?")[0]
            p = urlparse(u).path
            if re.search(r"下一章|目錄|目录|書頁|书页|返回", txt):
                continue
            is_next_page_txt = bool(re.search(r"下一[頁页]|下[頁页]|繼續閱讀|继续阅读", txt))
            is_sub_path = bool(re.match(rf"^{re.escape(stem_path)}[_-](\d+)\.html$", p))
            if p.endswith(".html") and p not in visited and p not in known and (is_next_page_txt or is_sub_path):
                return u

    foot = soup.select(".foot-nav a[href]")
    if foot:
        u = urljoin(cur, foot[-1]["href"].strip()).split("#")[0].split("?")[0]
        p = urlparse(u).path
        if p.rsplit("/", 1)[-1].count("_") >= 2 and p not in visited and p not in known:
            return u

    sub_pat = re.compile(rf"^{re.escape(stem_path)}[_-](\d+)\.html$")
    cands = []
    for t in soup.find_all(["a", "link"], href=True):
        h = t["href"].strip()
        if h and not h.startswith(("#", "javascript:")):
            u = urljoin(cur, h).split("#")[0].split("?")[0]
            p = urlparse(u).path
            m = sub_pat.match(p)
            if m and p not in visited and p not in known:
                cands.append((int(m.group(1)), u))
    for rh, ps in re.findall(rf"['\"]([^'\"\s]*?{re.escape(fname)}[_-](\d+)\.html)['\"]", html):
        u = urljoin(cur, rh).split("#")[0].split("?")[0]
        p = urlparse(u).path
        if p not in visited and p not in known and sub_pat.match(p):
            cands.append((int(ps), u))
    if cands:
        cands.sort()
        for pn, u in cands:
            if pn > idx:
                return u
        return cands[0][1]

    for a in soup.find_all("a", href=True):
        txt = a.get_text(" ", strip=True)
        rel = " ".join(a.get("rel") or []).lower()
        if re.search(r"下一章|目錄|目录|書頁|书页", txt):
            continue
        if "next" in rel or re.search(r"下一[頁页]|下[頁页]|繼續閱讀|继续阅读", txt):
            u = urljoin(cur, a["href"].strip()).split("#")[0].split("?")[0]
            p = urlparse(u).path
            if (not base_prefix or p.startswith(base_prefix)) and p.endswith(".html") and p not in visited and p not in known:
                return u

    if idx < total and src_type == "novel543":
        u = f"{stem_url}_{idx + 1}.html"
        if urlparse(u).path not in visited:
            return u
    return None


def fetch_chap(f, src, first_url, fb_title, known):
    parsed_first = urlparse(first_url)
    stem_url = re.sub(r"\.html.*$", "", first_url)
    stem_path = re.sub(r"\.html$", "", parsed_first.path)
    fname = stem_path.rsplit("/", 1)[-1]
    base_prefix = parsed_first.path.rsplit("/", 1)[0] + "/"
    title = re.sub(r"[\(（【]\s*\d+\s*/\s*\d+\s*[\)）】]\s*$", "", fb_title).strip()
    cur, ref, paras, visited, idx, total = first_url, src["url"], [], set(), 1, 1
    while cur and idx <= 15:
        visited.add(urlparse(cur).path)
        try:
            html = f.get(cur, ref)
        except Exception as e:
            raise RuntimeError(f"Lỗi tải phần {idx} ({cur}): {e}") from e
        soup = BeautifulSoup(html, "html.parser")
        if idx == 1:
            for sel in ("#nr_title", ".nr_title", "h1.title", ".read_title h1", "h1", "title"):
                el = soup.select_one(sel)
                if el:
                    mp = re.search(r"[\(（【]\s*\d+\s*/\s*(\d+)\s*[\)）】]", el.get_text(strip=True))
                    if mp:
                        total = max(total, int(mp.group(1)))
            h1 = soup.select_one("#nr_title, .nr_title, h1.title, .read_title h1, h1")
            if h1 and h1.get_text(strip=True):
                cand_t = re.sub(r"[\(（【]\s*\d+\s*/\s*\d+\s*[\)）】]\s*$", "", h1.get_text(strip=True)).strip()
                if extract_zh_num(cand_t) is not None or not extract_zh_num(title):
                    title = cand_t
        nxt = next_part(src["type"], html, soup, cur, base_prefix, stem_path, fname, idx, total, stem_url, visited, known)
        p = get_paras(soup)
        print(f"    [{src['name']} - Phần {idx}] {len(p)} đoạn")
        if idx > 1 and not p:
            raise RuntimeError(f"Phần {idx} tải về bị rỗng ({cur})")
        paras.extend(p)
        if not nxt:
            break
        ref, cur, idx = cur, nxt, idx + 1
        time.sleep(random.uniform(0.3, 0.7))
    raw_body = "\n\n".join(paras)
    cjk_cnt = len(CJK_CHAR_RE.findall(raw_body))
    if cjk_cnt < 250:
        raise RuntimeError(f"Nội dung gốc quá ngắn ({cjk_cnt} chữ Hán), nghi thiếu phần")
    return title, raw_body


def find_anchor_index(chaps, st, ref_titles, target_zh_num):
    last_num = max(0, int(st.get("next_chapter_num", 1)) - 1)
    if last_num == 0:
        return -1

    proc_urls = st.get("processed_urls", {})
    proc_by_clean = {norm_url_key(u): int(n) for u, n in proc_urls.items()}

    best_url_idx, best_url_local = -1, -1
    for i, c in enumerate(chaps):
        n = proc_urls.get(c["url"])
        if n is None:
            n = proc_by_clean.get(norm_url_key(c["url"]))
        if n is not None and int(n) >= best_url_local:
            best_url_local = int(n)
            best_url_idx = i

    if best_url_idx >= 0 and best_url_local >= last_num:
        return best_url_idx

    if best_url_idx == len(chaps) - 1:
        return len(chaps) - 1

    tail_nums = [extract_zh_num(c["title"]) for c in chaps[-15:] if extract_zh_num(c["title"]) is not None]
    if target_zh_num is not None and tail_nums and max(tail_nums) <= target_zh_num:
        return len(chaps) - 1

    start_scan = max(0, best_url_idx + 1) if best_url_idx >= 0 else max(0, len(chaps) - 250)
    if ref_titles:
        latest_ref = ref_titles[-1]
        latest_ref_num = extract_zh_num(latest_ref) or target_zh_num
        for i in range(len(chaps) - 1, start_scan - 1, -1):
            c_title = chaps[i]["title"]
            c_num = extract_zh_num(c_title)
            sim = title_similarity(c_title, latest_ref)
            if latest_ref_num is not None and c_num == latest_ref_num and (sim >= 0.35 or not zh_title_core(c_title)):
                return i
            if sim >= 0.8:
                return i

    if target_zh_num is not None:
        for i in range(len(chaps) - 1, start_scan - 1, -1):
            if extract_zh_num(chaps[i]["title"]) == target_zh_num:
                return i

    if best_url_idx < 0 and not ref_titles and target_zh_num is None:
        for i in range(len(chaps) - 1, max(-1, len(chaps) - 250), -1):
            if extract_zh_num(chaps[i]["title"]) == last_num:
                return i

    return None


def scan_all_sources(f, st):
    loaded = []
    for src in SOURCES:
        try:
            html = f.get(src["url"], src["referer"])
            r_book, chaps = parse_dir_by_source(src, html, f=f)
            if not chaps:
                continue
            loaded.append({"src": src, "book_title": r_book, "chaps": chaps, "known": {urlparse(c["url"]).path for c in chaps}})
        except Exception as e:
            print(f"  [Bỏ qua {src['name']}] {str(e)[:120]}")

    if not loaded:
        raise RuntimeError(f"Toàn bộ {len(SOURCES)} nguồn truyện đều không truy cập được lúc này.")

    last_num = max(0, int(st.get("next_chapter_num", 1)) - 1)
    proc_urls = st.get("processed_urls", {})
    proc_by_clean = {norm_url_key(u): int(n) for u, n in proc_urls.items()}

    ref_titles = list(st.get("last_zh_titles", []))
    target_zh_num = st.get("last_zh_num")

    if last_num > 0:
        for entry in loaded:
            for c in entry["chaps"]:
                n = proc_urls.get(c["url"])
                if n is None:
                    n = proc_by_clean.get(norm_url_key(c["url"]))
                if n is not None and int(n) == last_num:
                    if not ref_titles or ref_titles[-1] != c["title"]:
                        ref_titles.append(c["title"])
                    zh_n = extract_zh_num(c["title"])
                    if zh_n is not None:
                        target_zh_num = zh_n
                    break

    for entry in loaded:
        anchor = find_anchor_index(entry["chaps"], st, ref_titles, target_zh_num)
        entry["anchor"] = anchor
        entry["pending"] = entry["chaps"][anchor + 1 :] if anchor is not None else []
        last_lbl = entry["chaps"][-1]["title"] if entry["chaps"] else ""
        if anchor is None:
            print(f"  [{entry['src']['name']}] {len(entry['chaps'])} chương (cuối: {last_lbl}) | Chưa khớp mốc.")
        else:
            print(f"  [{entry['src']['name']}] {len(entry['chaps'])} chương (cuối: {last_lbl}) | Mới: {len(entry['pending'])}")

    return loaded, ref_titles, target_zh_num


def find_backup_chapter(loaded, exclude_names, target_title, target_zh_num, fallback_num=None):
    if isinstance(exclude_names, str):
        exclude_names = {exclude_names}
    for entry in loaded:
        if entry["src"]["name"] in exclude_names:
            continue
        chaps = entry["chaps"]
        for c in reversed(chaps[-250:]):
            c_num = extract_zh_num(c["title"])
            if target_zh_num is not None and c_num == target_zh_num:
                return entry, c
            if target_title and title_similarity(c["title"], target_title) >= 0.8:
                return entry, c
        if fallback_num and 1 <= fallback_num <= len(chaps):
            c = chaps[fallback_num - 1]
            c_num = extract_zh_num(c["title"])
            if c_num is None or c_num == fallback_num:
                return entry, c
    return None, None


class Translator:
    TRANSIENT_ERRS = (
        "503", "504", "500", "502", "unavailable", "high demand",
        "overloaded", "timeout", "timed out", "deadline", "disconnected", "connection",
    )

    def __init__(self, keys, glos, deep_edit=False):
        self.glos = glos
        self.deep_edit = deep_edit
        self.quota_strikes = {}
        self._extra_models_cache = None
        self._working_extra_model = None
        self.pool = self._build_pool(keys)
        self.idx = 0

    def has_backend(self):
        return bool(self.pool or EXTRA_LLM_KEY)

    def _build_pool(self, keys):
        skip = (
            "embedding", "imagen", "image", "banana", "argon", "antigravity",
            "lyria", "music", "omni", "veo", "aqa", "tts", "audio",
            "robotics", "computer-use", "deep-research", "gemma", "vision", "live",
            "lite", "gemini-2.5", "gemini-2.0", "gemini-1.",
        )

        def score_model(x):
            xl = x.lower()
            if "3.8-flash" in xl:
                return 0
            if "3.7-flash" in xl:
                return 1
            if "3.6-flash" in xl:
                return 2
            if "3.5-flash" in xl:
                return 3
            if "pro" in xl:
                return 4
            if "flash" in xl:
                return 5
            return 6

        fallback_models = ["models/gemini-3.8-flash", "models/gemini-3.7-flash", "models/gemini-3.6-flash", "models/gemini-3.5-flash"]
        per_key = []
        for ki, key in enumerate(keys, 1):
            c = genai.Client(
                api_key=key,
                http_options=types.HttpOptions(timeout=50_000),
            )
            found = []
            try:
                for m in c.models.list():
                    n = getattr(m, "name", "") or ""
                    acts = getattr(m, "supported_actions", None) or []
                    if n and not any(k in n.lower() for k in skip) and (not acts or "generateContent" in acts):
                        found.append(n)
            except Exception as e:
                print(f"[Cảnh báo] Key#{ki} không liệt kê được model: {str(e)[:120]}")

            cands = sorted(set(found), key=score_model)[:5] if found else list(fallback_models)
            per_key.append([(c, f"Key#{ki}", m_name) for m_name in cands])

        # Xếp xen kẽ Key#1 và Key#2 để chia tải đều ngay từ đầu
        pool = []
        max_len = max((len(lst) for lst in per_key), default=0)
        for i in range(max_len):
            for lst in per_key:
                if i < len(lst):
                    pool.append(lst[i])

        extra_lbl = f" + Dự phòng ({urlparse(EXTRA_LLM_BASE_URL).netloc})" if EXTRA_LLM_KEY else ""
        if not pool and not EXTRA_LLM_KEY:
            raise RuntimeError("Không tìm thấy model khả dụng.")
        print(f"[Pool | {len(keys)} key{extra_lbl}] " + ", ".join(f"{k}:{m.split('/')[-1]}" for _, k, m in pool))
        return pool

    def _discover_extra_models(self, headers):
        if self._extra_models_cache is not None:
            return self._extra_models_cache
        skip_extra = ("whisper", "tts", "guard", "orpheus", "playai", "embed", "audio", "vision", "safeguard", "compound")
        found = []
        try:
            r = cffi_requests.get(f"{EXTRA_LLM_BASE_URL}/models", headers=headers, timeout=20)
            if r.status_code == 200:
                for it in (r.json().get("data") or []):
                    mid = (it.get("id") or "").strip()
                    if mid and not any(k in mid.lower() for k in skip_extra):
                        found.append(mid)
        except Exception as ex:
            print(f"  [Dự phòng] Không tải được danh sách model tự động: {str(ex)[:100]}")

        def rank_extra(m):
            ml = m.lower()
            if "llama-3.3-70b" in ml:
                return 0
            if "qwen" in ml and any(s in ml for s in ("72b", "32b", "235b")):
                return 1
            if "deepseek" in ml:
                return 2
            if "gpt-oss-120b" in ml or "llama-4" in ml:
                return 3
            if "70b" in ml or "32b" in ml:
                return 4
            if "llama-3.1-8b" in ml or "8b" in ml:
                return 5
            return 6

        self._extra_models_cache = sorted(set(found), key=rank_extra)[:6]
        if self._extra_models_cache:
            print("  [Dự phòng] Tự tìm thấy model khả dụng:", ", ".join(self._extra_models_cache))
        return self._extra_models_cache

    def _ask_extra_llm(self, prompt, sys_msg=None, temp=0.2):
        if not EXTRA_LLM_KEY:
            return ""
        headers = {
            "Authorization": f"Bearer {EXTRA_LLM_KEY}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://dichtruyentoancaubangphong.pages.dev",
            "X-Title": "NovelAutoTranslator",
        }
        msgs = []
        if sys_msg:
            msgs.append({"role": "system", "content": sys_msg})
        msgs.append({"role": "user", "content": prompt})

        def try_models(model_list):
            for m_id in model_list:
                try:
                    payload = {"model": m_id, "messages": msgs, "temperature": temp}
                    r = cffi_requests.post(
                        f"{EXTRA_LLM_BASE_URL}/chat/completions",
                        headers=headers,
                        json=payload,
                        timeout=90,
                    )
                    if r.status_code >= 400:
                        print(f"  [Dự phòng lỗi HTTP {r.status_code}] {r.text[:140]}")
                        continue
                    data = r.json()
                    raw = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
                    txt = THINK_RE.sub("", raw).strip()
                    if txt:
                        self._working_extra_model = m_id
                        print(f"  [Dự phòng ngoài] OK ({m_id})")
                        return txt
                except Exception as ex:
                    print(f"  [Dự phòng lỗi] {str(ex)[:120]}")
            return ""

        initial = [self._working_extra_model] if self._working_extra_model else list(EXTRA_LLM_MODELS)
        ans = try_models(initial)
        if ans:
            return ans

        # Nếu mã cấu hình bị 404/lỗi -> tự hỏi API danh sách model đang hoạt động và thử lại
        discovered = [m for m in self._discover_extra_models(headers) if m not in initial]
        if discovered:
            return try_models(discovered)
        return ""

    def ask(self, prompt, sys_msg=None, temp=0.2, json_mode=False):
        cfg = types.GenerateContentConfig(
            system_instruction=sys_msg,
            temperature=temp,
            response_mime_type="application/json" if json_mode else None,
            safety_settings=SAFETY_OFF,
        )
        max_rounds = 2
        round_num = 1
        transient_in_round = 0

        while self.pool:
            c, k_lbl, m_name = self.pool[self.idx % len(self.pool)]
            short_m = m_name.split("/")[-1]
            slot_key = f"{k_lbl}:{short_m}"
            try:
                r = c.models.generate_content(model=m_name, contents=prompt, config=cfg)
                self.quota_strikes[slot_key] = 0
                return (r.text or "").strip()
            except Exception as e:
                short = str(e).replace("\n", " ")[:120]
                msg = short.lower()

                if any(k in msg for k in ("429", "resource_exhausted", "quota")):
                    is_hard_limit = any(k in msg for k in ("limit: 0", "per day", "perday", "daily"))
                    strikes = self.quota_strikes.get(slot_key, 0) + 1
                    self.quota_strikes[slot_key] = strikes

                    if is_hard_limit or strikes >= 2:
                        print(f"  [Bỏ quota] {slot_key}")
                        self.pool.pop(self.idx % len(self.pool))
                        if self.pool:
                            self.idx %= len(self.pool)
                    else:
                        if len(self.pool) > 1:
                            self.idx = (self.idx + 1) % len(self.pool)
                            print(f"  [429 -> đổi] {slot_key} -> {self.pool[self.idx][1]}:{self.pool[self.idx][2].split('/')[-1]}")
                            time.sleep(2)
                        else:
                            print("  [429] Chờ 15s...")
                            time.sleep(15)
                    continue

                if any(k in msg for k in ("404", "400", "401", "403", "not_found", "no longer available", "api_key_invalid", "permission_denied")):
                    print(f"  [Bỏ model] {slot_key} ({short[:70]})")
                    self.pool.pop(self.idx % len(self.pool))
                    if self.pool:
                        self.idx %= len(self.pool)
                    continue

                if any(k in msg for k in self.TRANSIENT_ERRS):
                    transient_in_round += 1
                    if len(self.pool) > 1:
                        self.idx = (self.idx + 1) % len(self.pool)
                        print(f"  [Nghẽn V{round_num}/{max_rounds}] {slot_key} -> {self.pool[self.idx][1]}:{self.pool[self.idx][2].split('/')[-1]}")
                    if transient_in_round >= len(self.pool):
                        if round_num >= max_rounds:
                            fb = self._ask_extra_llm(prompt, sys_msg, temp)
                            if fb:
                                return fb
                            raise StopBatch(f"Máy chủ quá tải sau {max_rounds} vòng ({short})", False) from e
                        wait_s = 15 * round_num
                        round_num += 1
                        transient_in_round = 0
                        print(f"  [Nghỉ {wait_s}s] Thử lại vòng {round_num}/{max_rounds}...")
                        time.sleep(wait_s)
                    else:
                        time.sleep(1.5)
                    continue

                time.sleep(2)
                r = c.models.generate_content(model=m_name, contents=prompt, config=cfg)
                return (r.text or "").strip()

        fb = self._ask_extra_llm(prompt, sys_msg, temp)
        if fb:
            return fb
        raise StopBatch("Tất cả model Gemini đã hết hạn mức và nguồn dự phòng không phản hồi.", True)

    def build_chapter_glossary(self, raw_zh):
        terms = dict(self.glos.get("terms", {}))
        terms.setdefault("張奕", "Trương Dịch")
        terms.setdefault("創世紀", "Sáng Thế Kỷ")
        matched = [(k, v) for k, v in terms.items() if k and v and k in raw_zh]
        matched.sort(key=lambda x: -len(x[0]))
        seen = {k for k, _ in matched}
        recent = [(k, v) for k, v in list(terms.items())[-100:] if k not in seen]
        combined = matched + recent[: max(0, 100 - len(matched))]
        return "\n".join(f"- {k} -> {v}" for k, v in combined)

    def apply_post_fix(self, text):
        pfix = self.glos.get("post_fix_terms", {})
        clean = {k.strip(): v.strip() for k, v in pfix.items() if k.strip() and v.strip() and k.strip() != v.strip()}
        if not clean:
            return text
        ordered = sorted(clean.keys(), key=len, reverse=True)
        pat = re.compile(r"(?<![^\W\d_])(?:" + "|".join(re.escape(k) for k in ordered) + r")(?![^\W\d_])")
        return pat.sub(lambda m: clean[m.group(0)], text)

    def clean_leftover_hanzi(self, title, content, sys_msg):
        if CJK_RE.search(title) and self.has_backend():
            try:
                fixed_t = self.ask(f"Dịch sạch chữ Hán còn sót trong tiêu đề sau sang tiếng Việt, chỉ trả về 1 dòng:\n{title}", sys_msg, temp=0.1)
                if fixed_t and not CJK_RE.search(fixed_t) and not REFUSAL_RE.search(fixed_t):
                    title = fixed_t.splitlines()[0].strip()
            except Exception:
                pass
        paras = content.split("\n\n")
        dirty = {str(i): p for i, p in enumerate(paras) if CJK_RE.search(p)}
        if dirty and self.has_backend():
            try:
                out = self.ask(
                    "Dịch sạch chữ Hán còn sót trong các đoạn sau sang tiếng Việt, trả về DUY NHẤT JSON đúng khóa:\n"
                    + json.dumps(dirty, ensure_ascii=False),
                    sys_msg,
                    temp=0.1,
                    json_mode=True,
                )
                out = re.sub(r"^```(?:json)?\s*|\s*```$", "", out.strip(), flags=re.I)
                fixed_map = json.loads(out)
                for k, v in fixed_map.items():
                    idx = int(k)
                    if isinstance(v, str) and v.strip() and not REFUSAL_RE.search(v) and len(CJK_RE.findall(v)) < len(CJK_RE.findall(paras[idx])):
                        paras[idx] = v.strip()
                content = "\n\n".join(paras)
            except Exception:
                pass
        return title, content

    def proofread_chapter(self, v_title, content, terms_str):
        edit_sys = (
            "Bạn là biên tập viên tiếng Việt kỹ tính.\n"
            "Sửa lỗi dính chữ, thiếu dấu cách, sai dấu thanh, văn phong convert thô; giữ đúng tên riêng theo Từ điển; không tóm tắt.\n"
            f"Từ điển:\n{terms_str[:2500]}"
        )
        paras = [p.strip() for p in content.split("\n\n") if p.strip()]
        chunks, cur, clen = [], [], 0
        for p in paras:
            if cur and clen + len(p) > 5000:
                chunks.append("\n\n".join(cur))
                cur, clen = [p], len(p)
            else:
                cur.append(p)
                clen += len(p) + 2
        if cur:
            chunks.append("\n\n".join(cur))

        edited_parts = []
        for ch in chunks:
            if not self.has_backend():
                edited_parts.append(ch)
                continue
            try:
                out = self.ask(f"Hiệu đính sạch lỗi chính tả/dính chữ/văn phong (chỉ trả về văn bản):\n\n{ch}", edit_sys, temp=0.15)
                if out and (0.80 * len(ch) <= len(out) <= 1.25 * len(ch)) and not CJK_RE.search(out) and not REFUSAL_RE.search(out):
                    edited_parts.append(out.strip())
                else:
                    edited_parts.append(ch)
            except Exception:
                edited_parts.append(ch)
        return v_title, "\n\n".join(edited_parts)

    def fix_suspicious_tokens(self, title, content, terms_str):
        if not self.has_backend():
            return title, content
        paras = content.split("\n\n")
        p_sents = [split_sentences_keep_sep(p) for p in paras]
        dirty_payload, dirty_meta = {}, {}
        for pi, sents in enumerate(p_sents):
            for si, seg in enumerate(sents):
                bad = find_suspicious_vi_words(seg)
                if bad:
                    k = f"{pi}_{si}"
                    dirty_payload[k] = {"text": seg.strip(), "suspects": bad}
                    dirty_meta[k] = (pi, si, seg, len(bad))
        if not dirty_payload:
            return title, content
        try:
            prompt = (
                "Sửa đúng chính tả/dính chữ cho các câu có từ nghi vấn trong 'suspects', giữ nguyên câu còn lại.\n"
                f"Từ điển:\n{terms_str[:2000]}\n"
                "Trả về DUY NHẤT JSON {\"key\": \"câu đã sửa\"}:\n"
                + json.dumps(dirty_payload, ensure_ascii=False)
            )
            out = self.ask(prompt, temp=0.1, json_mode=True)
            out = re.sub(r"^```(?:json)?\s*|\s*```$", "", out.strip(), flags=re.I)
            fixed_map = json.loads(out)
            for k, new_seg in fixed_map.items():
                if k in dirty_meta and isinstance(new_seg, str) and new_seg.strip():
                    pi, si, orig_seg, old_bad_cnt = dirty_meta[k]
                    if not CJK_RE.search(new_seg) and not REFUSAL_RE.search(new_seg) and len(find_suspicious_vi_words(new_seg)) <= old_bad_cnt:
                        lead_ws = orig_seg[: len(orig_seg) - len(orig_seg.lstrip())]
                        trail_ws = orig_seg[len(orig_seg.rstrip()) :]
                        p_sents[pi][si] = lead_ws + new_seg.strip() + trail_ws
            content = "\n\n".join("".join(s) for s in p_sents)
        except Exception:
            pass
        return title, content

    def learn_new_terms(self, raw_zh, trans_vi):
        known = self.glos.get("terms", {})
        if len(known) >= 3000 or not self.pool:
            return
        try:
            prompt = (
                "Trích tối đa 6 danh từ riêng MỚI quan trọng (tên người/thế lực/địa danh/dị năng) dạng JSON {\"Hán\": \"Việt\"}:\n"
                f"Trung:\n{raw_zh[:2500]}\n\nViệt:\n{trans_vi[:2500]}"
            )
            out = self.ask(prompt, temp=0.1, json_mode=True)
            out = re.sub(r"^```(?:json)?\s*|\s*```$", "", out.strip(), flags=re.I)
            new_items = json.loads(out)
            added = 0
            for zh, vi in new_items.items():
                zh, vi = str(zh).strip(), str(vi).strip()
                if (
                    2 <= len(zh) <= 8 and 2 <= len(vi) <= 35 and zh not in known
                    and CJK_RE.search(zh) and not re.search(r"[A-Za-z]", zh)
                    and not CJK_RE.search(vi) and not find_suspicious_vi_words(vi)
                ):
                    known[zh] = vi
                    added += 1
            if added:
                self.glos["terms"] = known
                GLOSSARY.write_text(json.dumps(self.glos, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _translate_chunk_safe(self, sub_paras, need_title, num, clean_raw_title, sys_msg, ctx, prev_t_note, depth=0):
        ch_text = "\n\n".join(sub_paras)
        note = f"[{prev_t_note}Ngữ cảnh:\n{ctx}\n]\n\n" if (ctx or prev_t_note) else ""
        if need_title:
            prompt = (
                f"{note}Dịch đầy đủ từng câu đoạn trích tiếng Trung sau sang tiếng Việt, không tóm tắt.\n"
                f"Dòng 1 ghi đúng: TIÊU ĐỀ: Chương {num}: <Tên đã dịch>\n"
                f"Dòng 2 trống, từ dòng 3 là toàn bộ bản dịch:\n\n"
                f"Tiêu đề gốc: {clean_raw_title}\nĐoạn trích:\n{ch_text}"
            )
        else:
            prompt = f"{note}Dịch tiếp đầy đủ từng câu đoạn trích tiếng Trung sau sang tiếng Việt, không tóm tắt:\n\n{ch_text}"

        last_reason = "Lỗi không xác định"
        max_try = 2 if len(self.pool) > 1 else 1
        for attempt in range(1, max_try + 1):
            out = self.ask(prompt, sys_msg)
            v_title, body = None, out.strip()
            if need_title:
                lines = out.splitlines()
                if lines and "TIÊU ĐỀ:" in lines[0].upper():
                    t = re.sub(r"^.*?TIÊU ĐỀ:\s*", "", lines[0], flags=re.I).strip()
                    if t and not REFUSAL_RE.search(t):
                        v_title = norm_title(num, t)
                    body = "\n".join(lines[1:]).strip()

            ok, reason = check_translation_valid(ch_text, body)
            if ok:
                tail = [x.strip() for x in body.splitlines() if x.strip()]
                return v_title, body, "\n".join(tail[-8:])[-1600:]

            last_reason = reason
            if attempt < max_try and len(self.pool) > 1:
                self.idx = (self.idx + 1) % len(self.pool)
                time.sleep(1)

        if depth < 1 and len(sub_paras) >= 2:
            mid = len(sub_paras) // 2
            t1, p1, ctx1 = self._translate_chunk_safe(sub_paras[:mid], need_title, num, clean_raw_title, sys_msg, ctx, prev_t_note, depth + 1)
            _, p2, ctx2 = self._translate_chunk_safe(sub_paras[mid:], False, num, clean_raw_title, sys_msg, ctx1, "", depth + 1)
            return t1, f"{p1}\n\n{p2}", ctx2

        raise StopBatch(f"Từ chối lưu Chương {num} vì {last_reason}", False)

    def trans_chap(self, num, r_title, r_text, ctx="", prev_titles=None, auto_learn=False):
        rules = "\n".join(f"- {r}" for r in self.glos.get("style_rules", []))
        terms_str = self.build_chapter_glossary(f"{r_title}\n{r_text}")
        sys_msg = (
            f"Biên dịch viên Trung - Việt chuyên dịch truyện mạng {self.glos.get('genre', 'tận thế, dị năng')}.\n"
            f"{rules}\n"
            "- Dịch đủ 100% từng câu, KHÔNG tóm tắt, KHÔNG bỏ sót lời thoại, KHÔNG để sót chữ Hán, KHÔNG viết dính chữ.\n"
            "- Giữ chuẩn tên riêng theo Từ điển; nếu là phần tiếp '(2)', '(3)' thì giữ nguyên tên chính và đánh số (2), (3).\n"
            "- Chỉ trả về văn bản tiếng Việt đã dịch.\n"
            f"Từ điển:\n{terms_str}"
        )
        clean_raw_title = re.sub(r"^(?:第\s*\d+\s*章|\d+\s*[.、:：\-])\s*", "", (r_title or "").strip()).strip()
        paras = [p.strip() for p in r_text.split("\n\n") if p.strip()]

        chunks, cur, clen = [], [], 0
        for p in paras:
            if cur and clen + len(p) > 1800:
                chunks.append(cur)
                cur, clen = [p], len(p)
            else:
                cur.append(p)
                clen += len(p) + 2
        if cur:
            chunks.append(cur)

        prev_t_note = ("Tiêu đề 3 chương trước:\n" + "\n".join(f"- {t}" for t in prev_titles) + "\n\n") if prev_titles else ""
        parts, v_title = [], f"Chương {num}"
        for idx, sub_paras in enumerate(chunks, 1):
            t_out, part, ctx = self._translate_chunk_safe(
                sub_paras, (idx == 1), num, clean_raw_title, sys_msg, ctx, (prev_t_note if idx == 1 else ""), 0
            )
            if idx == 1 and t_out:
                v_title = t_out
            parts.append(part)

        full_vi = "\n\n".join(parts)
        ok_all, reason_all = check_translation_valid(r_text, full_vi, min_ratio=1.95)
        if not ok_all:
            raise StopBatch(f"Kiểm duyệt Chương {num} không đạt ({reason_all})", False)

        v_title, full_vi = self.clean_leftover_hanzi(v_title, full_vi, sys_msg)
        if self.deep_edit:
            v_title, full_vi = self.proofread_chapter(v_title, full_vi, terms_str)
        v_title, full_vi = self.fix_suspicious_tokens(v_title, full_vi, terms_str)
        v_title = norm_title(num, self.apply_post_fix(v_title))
        full_vi = self.apply_post_fix(full_vi)

        ok_final, reason_final = check_translation_valid(r_text, full_vi, min_ratio=1.95)
        if not ok_final:
            raise StopBatch(f"Kiểm duyệt cuối Chương {num} không đạt ({reason_final})", False)

        tail = [x.strip() for x in full_vi.splitlines() if x.strip()]
        ctx = "\n".join(tail[-8:])[-1600:]
        if auto_learn:
            self.learn_new_terms(r_text, full_vi)
        return v_title, full_vi, ctx


def detect_source_for_url(url):
    low = (url or "").lower()
    for s in SOURCES:
        if urlparse(s["url"]).netloc in low:
            return s
    return SOURCES[0]


def fetch_with_failover(f, loaded, cur_entry, cur_item, fallback_num=None):
    tried = set()
    entry, item = cur_entry, cur_item
    last_err = None
    while entry is not None:
        tried.add(entry["src"]["name"])
        try:
            rt, rb = fetch_chap(f, entry["src"], item["url"], item["title"], entry["known"])
            if len(rb) >= 50:
                return entry, item, rt, rb
            last_err = RuntimeError("Nội dung tải về quá ngắn")
        except Exception as e:
            last_err = e
        entry, item = find_backup_chapter(
            loaded, tried, cur_item["title"], extract_zh_num(cur_item["title"]), fallback_num=fallback_num
        )
    raise last_err or RuntimeError("Không tải được nội dung từ bất kỳ nguồn nào.")


def load_api_keys():
    raw_parts = [
        os.getenv("GEMINI_API_KEY", ""),
        os.getenv("GEMINI_API_KEY_2", ""),
        os.getenv("GEMINI_API_KEY_3", ""),
    ]
    keys = []
    for raw in raw_parts:
        for k in re.split(r"[\s,;]+", raw):
            k = k.strip()
            if k and k not in keys:
                keys.append(k)
    if not keys and not EXTRA_LLM_KEY:
        raise RuntimeError("Thiếu biến môi trường GEMINI_API_KEY hoặc EXTRA_LLM_API_KEY.")
    return keys


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    t0 = time.monotonic()
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="")
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--retranslate", default="")
    args = ap.parse_args()
    if FLAG.exists():
        FLAG.unlink()

    glos = json.loads(GLOSSARY.read_text(encoding="utf-8")) if GLOSSARY.exists() else {}
    st = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    st.setdefault("processed_urls", {})
    st.setdefault("next_chapter_num", 1)
    st.setdefault("last_context", "")
    st.setdefault("last_zh_titles", [])

    if args.check_only:
        with Fetcher() as f:
            loaded, _, _ = scan_all_sources(f, st)
        max_new = max((len(e["pending"]) for e in loaded), default=0)
        print(f"Kiểm tra {len(loaded)}/{len(SOURCES)} nguồn: tối đa {max_new} chương mới.")
        if os.getenv("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
                fh.write(f"has_new={'true' if max_new > 0 else 'false'}\n")
        return

    CHAPS.mkdir(parents=True, exist_ok=True)
    keys = load_api_keys()
    target_retrans = parse_chap_range(args.retranslate)
    quota_hit, done, pending, rem = False, 0, [], 0
    try:
        tr = Translator(keys, glos, deep_edit=bool(target_retrans))
    except StopBatch as sb:
        print(f"[Tạm dừng] {sb}")
        return

    if target_retrans:
        print(f"[Dịch lại] {len(target_retrans)} chương: {target_retrans}")
        num_to_url = {int(v): k for k, v in st.get("processed_urls", {}).items()}
        with Fetcher() as f:
            loaded, _, _ = scan_all_sources(f, st)
            by_name = {e["src"]["name"]: e for e in loaded}
            for num in target_retrans:
                if done > 0 and time.monotonic() - t0 > MAX_RUN_SEC:
                    break
                p = CHAPS / f"{num:04d}.json"
                old_data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
                src_url = old_data.get("source_url") or num_to_url.get(num)
                src_obj = detect_source_for_url(src_url) if src_url else loaded[0]["src"]
                entry = by_name.get(src_obj["name"]) or loaded[0]
                if not src_url and 1 <= num <= len(entry["chaps"]):
                    src_url = entry["chaps"][num - 1]["url"]
                if not src_url:
                    continue
                print(f"--> [Dịch lại C{num}] {src_url}")
                try:
                    used_entry, used_item, rt, rb = fetch_with_failover(
                        f, loaded, entry, {"url": src_url, "title": old_data.get("title", f"Chương {num}")}, fallback_num=num
                    )
                    vt, vb, nctx = tr.trans_chap(num, rt, rb, get_prev_context(num), prev_titles=get_recent_titles(num, 3), auto_learn=False)
                except StopBatch as sb:
                    print(f"[Tạm dừng] {sb}")
                    quota_hit = sb.quota
                    break
                p.write_text(json.dumps({"number": num, "title": vt, "source_url": used_item["url"], "content": vb}, ensure_ascii=False, indent=2), encoding="utf-8")
                if num == st["next_chapter_num"] - 1:
                    st["last_context"] = nctx
                    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
                done += 1
                print(f"    Xong ({used_entry['src']['name']}): {vt}")
        if done > 0:
            subprocess.run([sys.executable, str(SCRIPTS / "build_site_and_epub.py")], check=True)
        elif not quota_hit:
            raise RuntimeError("Không dịch lại được chương nào.")
        return

    with Fetcher() as f:
        loaded, ref_titles, target_zh_num = scan_all_sources(f, st)
        if ref_titles and not st.get("last_zh_titles"):
            st["last_zh_titles"] = ref_titles[-10:]
        if target_zh_num is not None and st.get("last_zh_num") is None:
            st["last_zh_num"] = target_zh_num

        chosen = max(loaded, key=lambda e: len(e["pending"]))
        pending = chosen["pending"]
        print(f"--> Nguồn [{chosen['src']['name']}]: {len(pending)} chương mới.")

        if not META.exists():
            META.write_text(
                json.dumps(
                    {
                        "id": "novel543-0217319021",
                        "title": "Toàn Cầu Băng Phong: Ta Chế Tạo Phòng An Toàn Tận Thế",
                        "author": "Đang cập nhật",
                        "description": "Bản dịch tự động đa nguồn",
                        "source_url": SOURCES[0]["url"],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

        for item in pending[: args.limit]:
            if done > 0 and time.monotonic() - t0 > MAX_RUN_SEC:
                break
            num = st["next_chapter_num"]
            print(f"--> [C{num} | {chosen['src']['name']}] {item['title']}")
            try:
                cur_entry, cur_item, rt, rb = fetch_with_failover(f, loaded, chosen, item)
                vt, vb, nctx = tr.trans_chap(
                    num, rt, rb,
                    get_prev_context(num) or st["last_context"],
                    prev_titles=get_recent_titles(num, 3),
                    auto_learn=(len(pending) <= 5),
                )
            except StopBatch as sb:
                print(f"[Tạm dừng] {sb}")
                quota_hit = sb.quota
                break

            (CHAPS / f"{num:04d}.json").write_text(
                json.dumps({"number": num, "title": vt, "source_url": cur_item["url"], "content": vb}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            st["processed_urls"][cur_item["url"]] = num
            st["next_chapter_num"] = num + 1
            st["last_context"] = nctx
            zh_n = extract_zh_num(cur_item["title"]) or extract_zh_num(rt)
            if zh_n is not None:
                st["last_zh_num"] = zh_n
            st["last_zh_titles"] = (st.get("last_zh_titles", []) + [cur_item["title"]])[-10:]
            STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
            done += 1
            print(f"    Xong: {vt}")
        rem = len(pending) - done

    if done > 0:
        subprocess.run([sys.executable, str(SCRIPTS / "build_site_and_epub.py")], check=True)
    elif pending and not quota_hit:
        raise RuntimeError("Không dịch được chương nào trong lượt này.")
    if rem > 0 and not quota_hit and args.limit > 5:
        FLAG.write_text(str(rem), encoding="utf-8")


if __name__ == "__main__":
    main()