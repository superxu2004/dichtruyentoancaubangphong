import argparse, json, os, random, re, subprocess, sys, time
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse
from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests
from google import genai
from google.genai import types

PROXY_ENDPOINT = os.getenv("CF_PROXY_URL", "https://dichtruyentoancaubangphong.pages.dev/api/proxy")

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
MAX_RUN_SEC = 25 * 60
PART_MAP = {"thượng": 1, "trung": 2, "hạ": 3}

# Bộ kiểm tra cấu trúc âm tiết tiếng Việt để bắt lỗi dính chữ / sai dấu (VD: "Longừng", "Dìch")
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


def check_translation_valid(zh_text, vi_text, min_ratio=2.1):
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
        return "\n".join(lines[-10:])[-2000:]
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
                r = self.s.get(p_url, timeout=30)
                if r.status_code in (403, 404):
                    up = r.headers.get("X-Upstream-Status", "")
                    tag = f"nguồn trả {up}" if up else "chưa deploy /api/proxy"
                    raise RuntimeError(f"Proxy HTTP {r.status_code} ({tag})")
                r.raise_for_status()
                return self._check_html(r)
            except Exception:
                if i == 2:
                    raise
                time.sleep(2.0)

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
        for i in range(1, 4):
            try:
                r = self.s.get(url, headers=hdrs, timeout=25, verify=(host not in self.insecure_hosts))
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
                    print(f"    [SSL] {host} thiếu chứng chỉ trung gian -> bỏ kiểm tra SSL và thử lại trực tiếp...")
                    self.insecure_hosts.add(host)
                    continue
                if "Cloudflare Challenge" in str(e):
                    break
                if i < 3:
                    time.sleep(i * 1.5 + random.uniform(0.4, 1.0))

        if PROXY_ENDPOINT:
            try:
                print(f"    [Cầu nối] Truy cập trực tiếp {host} lỗi ({direct_err}) -> thử qua Cloudflare Proxy...")
                txt = self._get_via_proxy(url, ref)
                self.proxy_hosts.add(host)
                print(f"    [Cầu nối] Thành công! Chuyển toàn bộ lượt tải {host} sang Cloudflare Proxy.")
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
        r = self.s.post(url, data=data, headers=hdrs, timeout=25, verify=(host not in self.insecure_hosts))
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
        except Exception as e:
            print(f"    [ixdzs8] Không gọi được API mục lục phụ: {str(e)[:100]}")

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
            # Không bỏ qua âm thầm khi lỗi Phần 2 trở đi -> ném lỗi để tự nhảy sang nguồn dự phòng tránh mất nửa chương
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
        print(f"    [{src['name']} - Phần {idx}] Tải được {len(p)} đoạn ({cur})")
        if idx > 1 and not p:
            raise RuntimeError(f"Phần {idx} tải về bị rỗng ({cur})")
        paras.extend(p)
        if not nxt:
            break
        ref, cur, idx = cur, nxt, idx + 1
        time.sleep(random.uniform(0.6, 1.2))
    raw_body = "\n\n".join(paras)
    cjk_cnt = len(CJK_CHAR_RE.findall(raw_body))
    print(f"    -> Tổng gộp {idx} phần ({len(paras)} đoạn, {cjk_cnt} chữ Hán).")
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
                print(f"[Cảnh báo] Nguồn {src['name']} không lấy được danh sách chương.")
                continue
            loaded.append({"src": src, "book_title": r_book, "chaps": chaps, "known": {urlparse(c["url"]).path for c in chaps}})
        except Exception as e:
            print(f"[Cảnh báo] Nguồn {src['name']} đang lỗi/bị chặn: {str(e)[:180]}")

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
            print(f"  [Nguồn {entry['src']['name']}] Đọc được {len(entry['chaps'])} chương (cuối: {last_lbl}) | Chưa khớp được mốc (bỏ qua an toàn).")
        else:
            print(f"  [Nguồn {entry['src']['name']}] Đọc được {len(entry['chaps'])} chương (cuối: {last_lbl}) | Khớp tại #{anchor + 1} | Chưa dịch: {len(entry['pending'])}")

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

    def __init__(self, keys, glos):
        self.glos = glos
        self.quota_strikes = {}
        self.pool = self._build_pool(keys)
        self.idx = 0

    def _build_pool(self, keys):
        skip = (
            "embedding", "imagen", "image", "banana", "argon", "antigravity", "omni", "veo", "aqa", "tts", "audio",
            "robotics", "computer-use", "deep-research", "gemma", "vision", "live",
            "lite", "gemini-2.5", "gemini-2.0", "gemini-1.",
        )
        pool, saw_quota = [], False
        for ki, key in enumerate(keys, 1):
            c = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=120_000))
            found = []
            try:
                for m in c.models.list():
                    n = getattr(m, "name", "") or ""
                    acts = getattr(m, "supported_actions", None) or []
                    if n and not any(k in n.lower() for k in skip) and (not acts or "generateContent" in acts):
                        found.append(n)
            except Exception as e:
                print(f"[Cảnh báo] Key#{ki} không liệt kê được model: {str(e)[:120]}")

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

            cands = list(dict.fromkeys(sorted(found, key=score_model) + ["gemini-flash-latest"]))[:8]
            ok, bak = [], []
            for m_name in cands:
                try:
                    r = c.models.generate_content(model=m_name, contents="OK", config=types.GenerateContentConfig(max_output_tokens=5))
                    if r and (r.text or "").strip():
                        ok.append(m_name)
                        if len(ok) >= 5:
                            break
                except Exception as e:
                    short = str(e).replace("\n", " ")[:140]
                    msg = short.lower()
                    print(f"  [Test] Key#{ki}:{m_name} lỗi -> {short}")
                    if any(k in msg for k in ("429", "resource_exhausted", "quota")):
                        saw_quota = True
                    elif any(k in msg for k in self.TRANSIENT_ERRS):
                        bak.append(m_name)
            chosen = (ok + [m for m in bak if m not in ok])[:6]
            for m_name in chosen:
                pool.append((c, f"Key#{ki}", m_name))

        if not pool:
            if saw_quota:
                raise StopBatch("Tất cả model bản mạnh (Pro/Flash) đều hết hạn mức ngày -> tạm dừng chờ hồi lượt.", True)
            raise RuntimeError("Không tìm thấy model bản mạnh nào khả dụng.")
        print(f"[Pool Chuẩn Cao | {len(keys)} key] Sẵn sàng:", ", ".join(f"{k}:{m}" for _, k, m in pool))
        return pool

    def ask(self, prompt, sys_msg=None, temp=0.2, json_mode=False):
        cfg = types.GenerateContentConfig(
            system_instruction=sys_msg,
            temperature=temp,
            response_mime_type="application/json" if json_mode else None,
            safety_settings=SAFETY_OFF,
        )
        max_rounds = 3
        round_num = 1
        transient_in_round = 0

        while self.pool:
            c, k_lbl, m_name = self.pool[self.idx % len(self.pool)]
            slot_key = f"{k_lbl}:{m_name}"
            try:
                r = c.models.generate_content(model=m_name, contents=prompt, config=cfg)
                self.quota_strikes[slot_key] = 0
                return (r.text or "").strip()
            except Exception as e:
                short = str(e).replace("\n", " ")[:140]
                msg = short.lower()

                if any(k in msg for k in ("429", "resource_exhausted", "quota")):
                    is_hard_limit = any(k in msg for k in ("limit: 0", "per day", "perday", "daily"))
                    strikes = self.quota_strikes.get(slot_key, 0) + 1
                    self.quota_strikes[slot_key] = strikes

                    if is_hard_limit or strikes >= 2:
                        print(f"  [Hết quota] Bỏ {slot_key} ({short})")
                        self.pool.pop(self.idx % len(self.pool))
                        if self.pool:
                            self.idx %= len(self.pool)
                    else:
                        if len(self.pool) > 1:
                            self.idx = (self.idx + 1) % len(self.pool)
                            _, nk, nm = self.pool[self.idx]
                            print(f"  [429 tạm thời] Cho {slot_key} nghỉ, xoay sang {nk}:{nm}...")
                            time.sleep(5)
                        else:
                            print(f"  [429 tạm thời] Chờ 22s để hồi giới hạn phút cho {slot_key}...")
                            time.sleep(22)
                    continue

                if "404" in msg or "not_found" in msg or "no longer available" in msg:
                    print(f"  [Bỏ model cũ] {slot_key} ({short})")
                    self.pool.pop(self.idx % len(self.pool))
                    if self.pool:
                        self.idx %= len(self.pool)
                    continue

                if any(k in msg for k in self.TRANSIENT_ERRS):
                    transient_in_round += 1
                    if len(self.pool) > 1:
                        self.idx = (self.idx + 1) % len(self.pool)
                        _, nk, nm = self.pool[self.idx]
                        print(f"  [Quá tải 503/504 - Vòng {round_num}/{max_rounds}] {slot_key} -> {nk}:{nm}")
                    if transient_in_round >= len(self.pool):
                        if round_num >= max_rounds:
                            raise StopBatch(f"Máy chủ Google quá tải kéo dài sau {max_rounds} vòng thử lại ({short})", False) from e
                        wait_s = 20 * round_num + random.randint(2, 6)
                        round_num += 1
                        transient_in_round = 0
                        print(f"  [Chờ hạ tải] Toàn bộ {len(self.pool)} model đang nghẽn -> nghỉ {wait_s}s rồi thử lại vòng {round_num}/{max_rounds}...")
                        time.sleep(wait_s)
                    else:
                        time.sleep(3 + random.uniform(0.5, 1.5))
                    continue

                time.sleep(4)
                r = c.models.generate_content(model=m_name, contents=prompt, config=cfg)
                return (r.text or "").strip()

        raise StopBatch("Tất cả model bản mạnh đều đã hết hạn mức ngày.", True)

    def build_chapter_glossary(self, raw_zh):
        terms = dict(self.glos.get("terms", {}))
        terms.setdefault("張奕", "Trương Dịch")
        terms.setdefault("創世紀", "Sáng Thế Kỷ")
        matched = [(k, v) for k, v in terms.items() if k and v and k in raw_zh]
        matched.sort(key=lambda x: -len(x[0]))
        seen = {k for k, _ in matched}
        recent = [(k, v) for k, v in list(terms.items())[-120:] if k not in seen]
        combined = matched + recent[: max(0, 120 - len(matched))]
        print(f"    [Từ điển thông minh] Khớp {len(matched)} thuật ngữ có mặt trong chương (nạp tổng {len(combined)} mục).")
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
        if CJK_RE.search(title):
            try:
                fixed_t = self.ask(f"Dịch sạch toàn bộ chữ Hán còn sót trong tiêu đề sau sang tiếng Việt, chỉ trả về đúng 1 dòng tiêu đề hoàn chỉnh:\n{title}", sys_msg, temp=0.1)
                if fixed_t and not CJK_RE.search(fixed_t) and not REFUSAL_RE.search(fixed_t):
                    title = fixed_t.splitlines()[0].strip()
            except Exception:
                pass
        paras = content.split("\n\n")
        dirty = {str(i): p for i, p in enumerate(paras) if CJK_RE.search(p)}
        if dirty:
            try:
                out = self.ask(
                    "Dịch sạch TOÀN BỘ chữ Hán còn sót trong các đoạn sau sang tiếng Việt, giữ nguyên phần tiếng Việt xung quanh, trả về JSON với đúng các khóa:\n"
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
            "Nhiệm vụ: rà soát đoạn văn bản tiếng Việt và sửa sạch:\n"
            "1. Mọi lỗi dính chữ, thiếu dấu cách, nuốt phụ âm đầu, sai dấu thanh (ví dụ: 'Longừng rực' -> 'Long hừng rực', 'Trương Dìch' -> 'Trương Dịch').\n"
            "2. Các cụm văn phong thô kiểu convert cho tự nhiên, mượt mà.\n"
            "3. Giữ TUYỆT ĐỐI chính xác tên nhân vật, địa danh, chiêu thức theo Từ điển bên dưới; KHÔNG được để sót chữ Hán.\n"
            "4. Giữ nguyên 100% tình tiết, lời thoại và cấu trúc xuống dòng. Không tóm tắt, không cắt bớt, không thêm lời bình.\n"
            f"Từ điển bắt buộc:\n{terms_str}"
        )
        paras = [p.strip() for p in content.split("\n\n") if p.strip()]
        chunks, cur, clen = [], [], 0
        for p in paras:
            if cur and clen + len(p) > 4500:
                chunks.append("\n\n".join(cur))
                cur, clen = [p], len(p)
            else:
                cur.append(p)
                clen += len(p) + 2
        if cur:
            chunks.append("\n\n".join(cur))

        edited_parts = []
        for idx, ch in enumerate(chunks, 1):
            try:
                out = self.ask(
                    f"Biên tập và sửa sạch mọi lỗi chính tả, dính chữ, dấu cách và văn phong convert cho đoạn văn bản sau (trả về DUY NHẤT văn bản đã biên tập):\n\n{ch}",
                    edit_sys,
                    temp=0.15,
                )
                if out and (0.80 * len(ch) <= len(out) <= 1.25 * len(ch)) and not CJK_RE.search(out) and not REFUSAL_RE.search(out):
                    edited_parts.append(out.strip())
                else:
                    edited_parts.append(ch)
            except Exception as e:
                print(f"    [Cảnh báo biên tập phần {idx}] Giữ nguyên bản dịch bước 1 để lưu an toàn ({str(e)[:110]})")
                edited_parts.append(ch)
            time.sleep(0.6)

        return v_title, "\n\n".join(edited_parts)

    def fix_suspicious_tokens(self, title, content, terms_str):
        bad_title_words = find_suspicious_vi_words(title)
        if bad_title_words:
            try:
                nt = self.ask(
                    f"Tiêu đề sau có từ nghi bị dính chữ/sai dấu ({', '.join(bad_title_words)}). Hãy sửa lại cho chuẩn tiếng Việt, chỉ trả về đúng 1 dòng tiêu đề:\n{title}",
                    temp=0.1,
                )
                if nt and not CJK_RE.search(nt) and not REFUSAL_RE.search(nt) and len(find_suspicious_vi_words(nt)) < len(bad_title_words):
                    title = nt.splitlines()[0].strip()
            except Exception:
                pass

        paras = content.split("\n\n")
        p_sents = [split_sentences_keep_sep(p) for p in paras]
        dirty_payload = {}
        dirty_meta = {}
        for pi, sents in enumerate(p_sents):
            for si, seg in enumerate(sents):
                bad = find_suspicious_vi_words(seg)
                if bad:
                    k = f"{pi}_{si}"
                    dirty_payload[k] = {"text": seg.strip(), "suspects": bad}
                    dirty_meta[k] = (pi, si, seg, len(bad))

        if not dirty_payload:
            return title, content

        print(f"    [Soát chính tả] Phát hiện {len(dirty_payload)} câu có từ nghi dính chữ/sai dấu -> tự động sửa...")
        try:
            prompt = (
                "Các câu tiếng Việt dưới đây bị thuật toán phát hiện có từ nghi dính chữ, thiếu dấu cách hoặc sai dấu thanh (liệt kê ở mục 'suspects').\n"
                "Hãy sửa lại đúng chính tả, tách dấu cách cho các từ bị lỗi đó (nếu từ nào là tên riêng nước ngoài hợp lệ thì giữ nguyên). Giữ nguyên phần còn lại của câu.\n"
                f"Từ điển:\n{terms_str[:2500]}\n"
                "Trả về DUY NHẤT JSON dạng {\"key\": \"câu đã sửa chuẩn\"}:\n"
                + json.dumps(dirty_payload, ensure_ascii=False)
            )
            out = self.ask(prompt, temp=0.1, json_mode=True)
            out = re.sub(r"^```(?:json)?\s*|\s*```$", "", out.strip(), flags=re.I)
            fixed_map = json.loads(out)
            fixed_cnt = 0
            for k, new_seg in fixed_map.items():
                if k not in dirty_meta or not isinstance(new_seg, str) or not new_seg.strip():
                    continue
                pi, si, orig_seg, old_bad_cnt = dirty_meta[k]
                if not CJK_RE.search(new_seg) and not REFUSAL_RE.search(new_seg) and len(find_suspicious_vi_words(new_seg)) <= old_bad_cnt:
                    lead_ws = orig_seg[: len(orig_seg) - len(orig_seg.lstrip())]
                    trail_ws = orig_seg[len(orig_seg.rstrip()) :]
                    p_sents[pi][si] = lead_ws + new_seg.strip() + trail_ws
                    fixed_cnt += 1
            if fixed_cnt:
                content = "\n\n".join("".join(s) for s in p_sents)
                print(f"    [Soát chính tả] Đã sửa xong {fixed_cnt}/{len(dirty_payload)} câu.")
        except Exception as e:
            print(f"    [Cảnh báo soát chính tả] {str(e)[:120]}")
        return title, content

    def learn_new_terms(self, raw_zh, trans_vi):
        known = self.glos.get("terms", {})
        if len(known) >= 3000 or not self.pool:
            return
        try:
            prompt = (
                "Trích xuất tối đa 8 danh từ riêng MỚI (tên nhân vật, thế lực, địa danh, dị năng đặc biệt) xuất hiện trong đoạn văn bản Trung - Việt dưới đây.\n"
                "Chỉ lấy các tên thực sự quan trọng, không lấy từ thông thường. Trả về JSON dạng {\"Hán\": \"Việt\"}.\n\n"
                f"Bản Trung:\n{raw_zh[:3500]}\n\nBản Việt:\n{trans_vi[:3500]}"
            )
            out = self.ask(prompt, temp=0.1, json_mode=True)
            out = re.sub(r"^```(?:json)?\s*|\s*```$", "", out.strip(), flags=re.I)
            new_items = json.loads(out)
            added = 0
            for zh, vi in new_items.items():
                zh, vi = str(zh).strip(), str(vi).strip()
                if (
                    2 <= len(zh) <= 8
                    and 2 <= len(vi) <= 35
                    and zh not in known
                    and CJK_RE.search(zh)
                    and not re.search(r"[A-Za-z]", zh)
                    and not CJK_RE.search(vi)
                    and not find_suspicious_vi_words(vi)
                ):
                    known[zh] = vi
                    added += 1
            if added:
                self.glos["terms"] = known
                GLOSSARY.write_text(json.dumps(self.glos, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"    [Từ điển] Tự học thêm {added} thuật ngữ/tên mới.")
        except Exception:
            pass

    def _translate_chunk_safe(self, sub_paras, need_title, num, clean_raw_title, sys_msg, ctx, prev_t_note, depth=0):
        ch_text = "\n\n".join(sub_paras)
        note = f"[{prev_t_note}Ngữ cảnh liền trước:\n{ctx}\n]\n\n" if (ctx or prev_t_note) else ""
        if need_title:
            prompt = (
                f"{note}Dịch đầy đủ từng câu đoạn trích tiếng Trung sau sang tiếng Việt (giữ nguyên mọi chi tiết và lời thoại, không tóm tắt).\n"
                f"Dòng 1 ghi đúng: TIÊU ĐỀ: Chương {num}: <Tên đã dịch>\n"
                f"Dòng 2 trống, từ dòng 3 là toàn bộ bản dịch đoạn trích:\n\n"
                f"Tiêu đề gốc: {clean_raw_title}\nĐoạn trích:\n{ch_text}"
            )
        else:
            prompt = (
                f"{note}Dịch tiếp đầy đủ từng câu đoạn trích tiếng Trung sau sang tiếng Việt "
                f"(giữ nguyên mọi chi tiết, không tóm tắt, chỉ trả về văn bản tiếng Việt):\n\n{ch_text}"
            )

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
                new_ctx = "\n".join(tail[-10:])[-2000:]
                return v_title, body, new_ctx

            last_reason = reason
            print(f"    [Chặn bản dịch lỗi | lần {attempt}/{max_try}] {reason}")
            if attempt < max_try and len(self.pool) > 1:
                self.idx = (self.idx + 1) % len(self.pool)
                _, nk, nm = self.pool[self.idx]
                print(f"    [Xoay model chống từ chối/cắt ngắn] -> {nk}:{nm}")
                time.sleep(2)

        # Nếu vẫn bị từ chối hoặc cắt ngắn -> tự động chẻ đôi đoạn thành các trích đoạn nhỏ hơn rồi dịch lại
        if depth < 2 and len(sub_paras) >= 2:
            mid = len(sub_paras) // 2
            print(f"    [Tự chia nhỏ đoạn] Chẻ {len(sub_paras)} đoạn thành {mid} + {len(sub_paras) - mid} để tránh bộ lọc...")
            t1, p1, ctx1 = self._translate_chunk_safe(
                sub_paras[:mid], need_title, num, clean_raw_title, sys_msg, ctx, prev_t_note, depth=depth + 1
            )
            time.sleep(0.8)
            _, p2, ctx2 = self._translate_chunk_safe(
                sub_paras[mid:], False, num, clean_raw_title, sys_msg, ctx1, "", depth=depth + 1
            )
            return t1, f"{p1}\n\n{p2}", ctx2

        raise StopBatch(f"Từ chối lưu Chương {num} vì {last_reason}", False)

    def trans_chap(self, num, r_title, r_text, ctx="", prev_titles=None, auto_learn=True):
        rules = "\n".join(f"- {r}" for r in self.glos.get("style_rules", []))
        terms_str = self.build_chapter_glossary(f"{r_title}\n{r_text}")
        sys_msg = (
            f"Bạn là biên dịch viên Trung - Việt chuyên dịch truyện mạng thể loại {self.glos.get('genre', 'tận thế, dị năng')} phục vụ đọc cá nhân.\n"
            f"{rules}\n"
            "- Dịch đầy đủ 100% từng câu, từng đoạn trích được cung cấp; tuyệt đối KHÔNG tóm tắt, KHÔNG rút gọn, KHÔNG bỏ sót lời thoại.\n"
            "- Tuyệt đối KHÔNG để sót chữ Hán, KHÔNG viết dính chữ, KHÔNG thiếu dấu cách, kiểm tra kỹ dấu thanh tiếng Việt.\n"
            "- Dịch mượt mà tự nhiên đúng văn phong tiếng Việt, giữ nhất quán tên nhân vật, địa danh, cấp bậc theo Từ điển.\n"
            "- Nếu tiêu đề là phần tiếp theo của cụm liền trước (ví dụ '(2)', '(3)'), phải giữ nguyên phần tên tiếng Việt của chương trước và đánh số trong ngoặc đơn dạng: Tên Chương (2).\n"
            "- Chỉ trả về văn bản tiếng Việt đã dịch, không thêm lời mở đầu hay câu hỏi cuối bài.\n"
            f"Từ điển:\n{terms_str}"
        )
        clean_raw_title = re.sub(r"^(?:第\s*\d+\s*章|\d+\s*[.、:：\-])\s*", "", (r_title or "").strip()).strip()
        paras = [p.strip() for p in r_text.split("\n\n") if p.strip()]

        # Chia thành các trích đoạn vừa phải (~1800 chữ Hán) để vừa giữ mạch văn vừa tránh AI từ chối/cắt xén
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

        prev_t_note = ("Tiêu đề 3 chương liền trước:\n" + "\n".join(f"- {t}" for t in prev_titles) + "\n\n") if prev_titles else ""
        parts, v_title = [], f"Chương {num}"
        print(f"    [Chia dịch] Tách thành {len(chunks)} trích đoạn nhỏ để dịch đủ 100% nội dung.")
        for idx, sub_paras in enumerate(chunks, 1):
            t_out, part, ctx = self._translate_chunk_safe(
                sub_paras,
                need_title=(idx == 1),
                num=num,
                clean_raw_title=clean_raw_title,
                sys_msg=sys_msg,
                ctx=ctx,
                prev_t_note=(prev_t_note if idx == 1 else ""),
                depth=0,
            )
            if idx == 1 and t_out:
                v_title = t_out
            parts.append(part)
            time.sleep(0.8)

        full_vi = "\n\n".join(parts)
        ok_all, reason_all = check_translation_valid(r_text, full_vi, min_ratio=2.0)
        if not ok_all:
            raise StopBatch(f"Kiểm duyệt tổng Chương {num} không đạt ({reason_all}) -> không lưu bản lỗi.", False)

        v_title, full_vi = self.clean_leftover_hanzi(v_title, full_vi, sys_msg)
        v_title = self.apply_post_fix(v_title)
        full_vi = self.apply_post_fix(full_vi)
        if self.pool:
            print("    [Biên tập] Đang hiệu đính chính tả và văn phong...")
            v_title, full_vi = self.proofread_chapter(v_title, full_vi, terms_str)
        if self.pool:
            v_title, full_vi = self.fix_suspicious_tokens(v_title, full_vi, terms_str)
        v_title = norm_title(num, self.apply_post_fix(v_title))
        full_vi = self.apply_post_fix(full_vi)

        # Kiểm duyệt chốt chặn lần cuối trước khi ghi file
        ok_final, reason_final = check_translation_valid(r_text, full_vi, min_ratio=2.0)
        if not ok_final:
            raise StopBatch(f"Kiểm duyệt cuối Chương {num} không đạt ({reason_final}) -> không lưu bản lỗi.", False)

        tail = [x.strip() for x in full_vi.splitlines() if x.strip()]
        ctx = "\n".join(tail[-10:])[-2000:]
        if auto_learn and self.pool:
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
            last_err = RuntimeError("Nội dung tải về quá ngắn (< 50 ký tự)")
        except Exception as e:
            last_err = e
        print(f"    [Cảnh báo] Lỗi tải từ {entry['src']['name']}: {str(last_err)[:120]} -> thử nguồn dự phòng khác...")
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
    if not keys:
        raise RuntimeError("Thiếu biến môi trường GEMINI_API_KEY.")
    return keys


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    t0 = time.monotonic()
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="")
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--retranslate", default="", help="Dịch lại các chương cụ thể, VD: 3310-3314 hoặc 3312")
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
        print(f"Kiểm tra nhanh {len(loaded)}/{len(SOURCES)} nguồn hoạt động: tối đa {max_new} chương mới cần dịch.")
        if os.getenv("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
                fh.write(f"has_new={'true' if max_new > 0 else 'false'}\n")
        return

    CHAPS.mkdir(parents=True, exist_ok=True)
    keys = load_api_keys()
    quota_hit, done, pending, rem = False, 0, [], 0
    try:
        tr = Translator(keys, glos)
    except StopBatch as sb:
        print(f"[Tạm dừng] {sb}")
        return

    target_retrans = parse_chap_range(args.retranslate)
    if target_retrans:
        print(f"[Dịch lại] Bắt đầu dịch lại {len(target_retrans)} chương: {target_retrans}")
        num_to_url = {int(v): k for k, v in st.get("processed_urls", {}).items()}
        with Fetcher() as f:
            loaded, _, _ = scan_all_sources(f, st)
            by_name = {e["src"]["name"]: e for e in loaded}
            for num in target_retrans:
                if done > 0 and time.monotonic() - t0 > MAX_RUN_SEC:
                    print("[Tạm dừng] Đạt ngưỡng 25 phút -> lưu an toàn các chương đã dịch lại.")
                    break
                p = CHAPS / f"{num:04d}.json"
                old_data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
                src_url = old_data.get("source_url") or num_to_url.get(num)
                src_obj = detect_source_for_url(src_url) if src_url else loaded[0]["src"]
                entry = by_name.get(src_obj["name"]) or loaded[0]
                if not src_url and 1 <= num <= len(entry["chaps"]):
                    src_url = entry["chaps"][num - 1]["url"]
                if not src_url:
                    print(f"  [Bỏ qua] Không tìm thấy link gốc cho Chương {num}.")
                    continue

                print(f"--> [Dịch lại Chương {num}] ({entry['src']['name']}) {src_url}")
                try:
                    used_entry, used_item, rt, rb = fetch_with_failover(
                        f, loaded, entry, {"url": src_url, "title": old_data.get("title", f"Chương {num}")}, fallback_num=num
                    )
                    prev_titles = get_recent_titles(num, 3)
                    prev_ctx = get_prev_context(num)
                    vt, vb, nctx = tr.trans_chap(num, rt, rb, prev_ctx, prev_titles=prev_titles, auto_learn=True)
                except StopBatch as sb:
                    print(f"[Tạm dừng] {sb}")
                    quota_hit = sb.quota
                    break
                p.write_text(json.dumps({"number": num, "title": vt, "source_url": used_item["url"], "content": vb}, ensure_ascii=False, indent=2), encoding="utf-8")
                if num == st["next_chapter_num"] - 1:
                    st["last_context"] = nctx
                    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
                done += 1
                print(f"    Xong (bản mới từ {used_entry['src']['name']}): {vt}")
                time.sleep(random.uniform(1.0, 2.0))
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
        print(f"--> Chọn nguồn [{chosen['src']['name']}] ({len(pending)} chương mới).")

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
                print("[Tạm dừng] Đạt ngưỡng 25 phút/lô -> lưu an toàn và chuyển sang lô tiếp.")
                break
            num = st["next_chapter_num"]
            print(f"--> [Chương {num} | {chosen['src']['name']}] {item['title']}")
            try:
                cur_entry, cur_item, rt, rb = fetch_with_failover(f, loaded, chosen, item)
                prev_titles = get_recent_titles(num, 3)
                prev_ctx = get_prev_context(num) or st["last_context"]
                vt, vb, nctx = tr.trans_chap(num, rt, rb, prev_ctx, prev_titles=prev_titles, auto_learn=(len(pending) <= 10))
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
            time.sleep(random.uniform(1.0, 2.0))
        rem = len(pending) - done

    if done > 0:
        subprocess.run([sys.executable, str(SCRIPTS / "build_site_and_epub.py")], check=True)
    elif pending and not quota_hit:
        raise RuntimeError("Không dịch được chương nào trong lượt này.")
    if rem > 0 and not quota_hit and args.limit > 5:
        FLAG.write_text(str(rem), encoding="utf-8")


if __name__ == "__main__":
    main()