import argparse, json, os, random, re, subprocess, sys, time
from pathlib import Path
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests
from google import genai
from google.genai import types

DIR_URL = "https://www.novel543.com/0217319021/dir"
ROOT = Path(__file__).resolve().parent.parent
DATA, CHAPS, SCRIPTS = ROOT / "data", ROOT / "data" / "chapters", ROOT / "scripts"
META, GLOSSARY, STATE, FLAG = DATA / "book_meta.json", DATA / "glossary.json", DATA / "state.json", ROOT / ".has_more"
JUNK = re.compile(r"novel543|本章未完|請翻頁|请翻页|點擊下一頁|点击下一页|繼續閱讀|继续阅读|請記住本站|最新章節|溫馨提示|免費閱讀|手機閱讀|筆趣閣", re.I)
MAX_RUN_SEC = 25 * 60


def norm_title(num, raw):
    clean = re.sub(r"^(?:(?:chương|chuong|第)\s*\d+\s*(?:chương|章)?\s*[:：.\-–—]*\s*)+", "", (raw or "").strip(), flags=re.I).strip()
    return f"Chương {num}: {clean}" if clean else f"Chương {num}"


def fix_existing_titles():
    fixed = 0
    for p in sorted(CHAPS.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            num = int(d["number"])
            new_t = norm_title(num, d.get("title", ""))
            if d.get("title") != new_t:
                d["title"] = new_t
                p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
                fixed += 1
        except Exception:
            pass
    if fixed:
        print(f"[Sửa tiêu đề] Đã chuẩn hóa lại số thứ tự cho {fixed} chương cũ.")
    return fixed


class StopBatch(Exception):
    def __init__(self, msg, quota=False):
        super().__init__(msg)
        self.quota = quota


class Fetcher:
    def __init__(self):
        self.s = cffi_requests.Session(impersonate="chrome")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.s.close()

    def get(self, url, ref="https://www.novel543.com/"):
        hdrs = {"Accept": "text/html,*/*;q=0.8", "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8", "Referer": ref}
        for i in range(1, 4):
            try:
                r = self.s.get(url, headers=hdrs, timeout=25)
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


def parse_dir(html, url, bid):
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


def get_paras(soup):
    box = soup.select_one("div.chapter-content .content, div.chapter-content, div.content, #chaptercontent, article")
    if not box:
        box = max(soup.find_all("div"), key=lambda d: len(d.find_all("p", recursive=False)), default=None)
    if not box:
        return []
    for b in box.select("script, style, ins, .ads, .adv, a, .foot-nav"):
        b.decompose()
    ps = box.find_all("p")
    lines = [p.get_text(" ", strip=True) for p in ps] if ps else box.get_text("\n", strip=True).splitlines()
    return [x.strip() for x in lines if len(x.strip()) > 1 and not JUNK.search(x)]


def next_part(html, soup, cur, bid, stem_path, fname, idx, total, stem_url, visited, known):
    foot = soup.select(".foot-nav a[href]")
    if foot:
        u = urljoin(cur, foot[-1]["href"].strip()).split("#")[0].split("?")[0]
        p = urlparse(u).path
        if p.rsplit("/", 1)[-1].count("_") >= 2 and p not in visited:
            return u
    sub_pat = re.compile(rf"^{re.escape(stem_path)}[_-](\d+)\.html$")
    cands = []
    for t in soup.find_all(["a", "link"], href=True):
        h = t["href"].strip()
        if h and not h.startswith("javascript:"):
            u = urljoin(cur, h).split("#")[0].split("?")[0]
            p = urlparse(u).path
            m = sub_pat.match(p)
            if m and p not in visited:
                cands.append((int(m.group(1)), u))
    for rh, ps in re.findall(rf"['\"]([^'\"\s]*?{re.escape(fname)}[_-](\d+)\.html)['\"]", html):
        u = urljoin(cur, rh).split("#")[0].split("?")[0]
        p = urlparse(u).path
        if p not in visited and sub_pat.match(p):
            cands.append((int(ps), u))
    if cands:
        cands.sort()
        for pn, u in cands:
            if pn > idx:
                return u
        return cands[0][1]
    for a in soup.find_all("a", href=True):
        rel = " ".join(a.get("rel") or []).lower()
        if "next" in rel or re.search(r"下一[頁页]|下[頁页]|繼續閱讀|继续阅读", a.get_text(strip=True)):
            u = urljoin(cur, a["href"].strip()).split("#")[0].split("?")[0]
            p = urlparse(u).path
            if p.startswith(f"/{bid}/") and p.endswith(".html") and p not in visited and p not in known:
                return u
    if idx < total:
        u = f"{stem_url}_{idx + 1}.html"
        if urlparse(u).path not in visited:
            return u
    return None


def fetch_chap(f, first_url, fb_title, bid, known):
    stem_url = re.sub(r"\.html$", "", first_url)
    stem_path = urlparse(stem_url).path
    fname = stem_path.rsplit("/", 1)[-1]
    title = re.sub(r"[\(（【]\s*\d+\s*/\s*\d+\s*[\)）】]\s*$", "", fb_title).strip()
    cur, ref, paras, visited, idx, total = first_url, f"https://www.novel543.com/{bid}/dir", [], set(), 1, 1
    while cur and idx <= 15:
        visited.add(urlparse(cur).path)
        try:
            html = f.get(cur, ref)
        except Exception as e:
            if idx == 1:
                raise
            print(f"    [Cảnh báo] Lỗi phần {idx}: {e}")
            break
        soup = BeautifulSoup(html, "html.parser")
        if idx == 1:
            for sel in ("h1.title", "h1", "title"):
                el = soup.select_one(sel)
                if el:
                    mp = re.search(r"[\(（【]\s*\d+\s*/\s*(\d+)\s*[\)）】]", el.get_text(strip=True))
                    if mp:
                        total = max(total, int(mp.group(1)))
            h1 = soup.select_one("h1.title, h1")
            if h1 and h1.get_text(strip=True):
                title = re.sub(r"[\(（【]\s*\d+\s*/\s*\d+\s*[\)）】]\s*$", "", h1.get_text(strip=True)).strip()
        nxt = next_part(html, soup, cur, bid, stem_path, fname, idx, total, stem_url, visited, known)
        p = get_paras(soup)
        print(f"    [Phần {idx}] Tải được {len(p)} đoạn ({cur})")
        if idx > 1 and not p:
            break
        paras.extend(p)
        if not nxt:
            break
        ref, cur, idx = cur, nxt, idx + 1
        time.sleep(random.uniform(0.6, 1.2))
    print(f"    -> Tổng gộp {idx} phần ({len(paras)} đoạn).")
    return title, "\n\n".join(paras)


class Translator:
    def __init__(self, keys, glos):
        self.glos = glos
        self.pool = self._build_pool(keys)
        self.idx = 0

    def _build_pool(self, keys):
        skip = ("embedding", "imagen", "image", "omni", "veo", "aqa", "tts", "audio", "robotics", "computer-use", "deep-research", "gemma", "vision", "live")
        pool, saw_quota = [], False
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
            sc = lambda x: 0 if "flash-lite" in x.lower() else 1 if ("2.5-flash" in x.lower() or "3-flash" in x.lower()) else 2 if "flash" in x.lower() else 3
            cands = list(dict.fromkeys(sorted(found, key=sc) + ["gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-flash-latest", "gemini-2.0-flash"]))[:6]
            ok, bak = [], []
            for m_name in cands:
                try:
                    r = c.models.generate_content(model=m_name, contents="OK", config=types.GenerateContentConfig(max_output_tokens=5))
                    if r and (r.text or "").strip():
                        ok.append(m_name)
                        if len(ok) >= 4:
                            break
                except Exception as e:
                    short = str(e).replace("\n", " ")[:140]
                    msg = short.lower()
                    print(f"  [Test] Key#{ki}:{m_name} lỗi -> {short}")
                    if any(k in msg for k in ("429", "resource_exhausted", "quota")):
                        saw_quota = True
                    elif any(k in msg for k in ("503", "unavailable", "high demand", "timeout", "timed out")):
                        bak.append(m_name)
            chosen = ok + [m for m in bak if m not in ok][:2]
            for m_name in chosen:
                pool.append((c, f"Key#{ki}", m_name))
        if not pool:
            if saw_quota:
                raise StopBatch("Tất cả Key/Model đều đang hết hạn mức ngày.", True)
            raise RuntimeError("Không tìm thấy Key/Model khả dụng.")
        print("[Pool] Sẵn sàng:", ", ".join(f"{k}:{m}" for _, k, m in pool))
        return pool

    def ask(self, prompt, sys_msg=None, temp=0.35):
        cfg = types.GenerateContentConfig(system_instruction=sys_msg, temperature=temp)
        tried = 0
        while self.pool:
            c, k_lbl, m_name = self.pool[self.idx % len(self.pool)]
            for i in range(1, 3):
                try:
                    r = c.models.generate_content(model=m_name, contents=prompt, config=cfg)
                    return (r.text or "").strip()
                except Exception as e:
                    short = str(e).replace("\n", " ")[:140]
                    msg = short.lower()
                    if any(k in msg for k in ("429", "resource_exhausted", "quota")):
                        if i == 1 and "day" not in msg and "limit: 0" not in msg:
                            time.sleep(15)
                            continue
                        print(f"  [Hết quota] Bỏ {k_lbl}:{m_name} ({short})")
                        self.pool.pop(self.idx % len(self.pool))
                        if self.pool:
                            self.idx %= len(self.pool)
                        break
                    if any(k in msg for k in ("503", "500", "502", "504", "unavailable", "high demand", "overloaded", "timeout", "timed out", "deadline", "disconnected", "connection")):
                        if i < 2:
                            time.sleep(8)
                            continue
                        tried += 1
                        if tried >= len(self.pool):
                            raise StopBatch(f"Máy chủ quá tải/timeout ({short})", False) from e
                        self.idx = (self.idx + 1) % len(self.pool)
                        _, nk, nm = self.pool[self.idx]
                        print(f"  [Đổi do 503/timeout] {k_lbl}:{m_name} -> {nk}:{nm} | {short}")
                        break
                    if i == 2:
                        raise
                    time.sleep(4)
        raise StopBatch("Tất cả Key/Model đều đã hết hạn mức ngày.", True)

    def trans_chap(self, num, r_title, r_text, ctx=""):
        rules = "\n".join(f"- {r}" for r in self.glos.get("style_rules", []))
        terms = "\n".join(f"- {k} -> {v}" for k, v in self.glos.get("terms", {}).items()) or "(Giữ nhất quán tên Hán Việt)"
        sys_msg = f"Dịch giả tiểu thuyết ({self.glos.get('genre', 'Tiểu thuyết Trung Quốc')}).\n{rules}\n- Chỉ trả về bản dịch tiếng Việt đầy đủ, không tóm tắt.\nTừ điển:\n{terms}"
        clean_raw_title = re.sub(r"^(?:第\s*\d+\s*章|\d+\s*[.、:：\-])\s*", "", (r_title or "").strip()).strip()
        paras = [p.strip() for p in r_text.split("\n\n") if p.strip()]
        chunks, cur, clen = [], [], 0
        for p in paras:
            if cur and clen + len(p) > 3200:
                chunks.append("\n\n".join(cur))
                cur, clen = [p], len(p)
            else:
                cur.append(p)
                clen += len(p) + 2
        if cur:
            chunks.append("\n\n".join(cur))
        parts, v_title = [], f"Chương {num}"
        for idx, ch in enumerate(chunks, 1):
            note = f"[Ngữ cảnh trước:\n{ctx}\n]\n\n" if ctx else ""
            if idx == 1:
                out = self.ask(f"{note}Dịch sang tiếng Việt. Dòng 1 ghi đúng: TIÊU ĐỀ: Chương {num}: <Tên chương>\nDòng 2 trống, từ dòng 3 là toàn bộ nội dung:\n\nTên chương gốc: {clean_raw_title}\nNội dung:\n{ch}", sys_msg)
                lines = out.splitlines()
                if lines and "TIÊU ĐỀ:" in lines[0].upper():
                    t = re.sub(r"^.*?TIÊU ĐỀ:\s*", "", lines[0], flags=re.I).strip()
                    v_title = norm_title(num, t)
                    part = "\n".join(lines[1:]).strip()
                else:
                    part = out
            else:
                part = self.ask(f"{note}Dịch tiếp đầy đủ phần {idx}/{len(chunks)} của {v_title}:\n\n{ch}", sys_msg)
            parts.append(part)
            tail = [x.strip() for x in part.splitlines() if x.strip()]
            ctx = "\n".join(tail[-2:])[-500:]
            time.sleep(1.0)
        return v_title, "\n\n".join(parts), ctx


def main():
    t0 = time.monotonic()
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DIR_URL)
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--check-only", action="store_true")
    args = ap.parse_args()
    if FLAG.exists():
        FLAG.unlink()
    bid = re.search(r"novel543\.com/(\d+)", args.url).group(1)
    glos = json.loads(GLOSSARY.read_text(encoding="utf-8")) if GLOSSARY.exists() else {}
    st = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    st.setdefault("processed_urls", {})
    st.setdefault("next_chapter_num", 1)
    st.setdefault("last_context", "")

    if args.check_only:
        with Fetcher() as f:
            _, all_ch = parse_dir(f.get(args.url), args.url, bid)
        if not all_ch:
            raise RuntimeError("Không lấy được danh sách chương từ mục lục.")
        pending = [c for c in all_ch if c["url"] not in st["processed_urls"]]
        print(f"Kiểm tra nhanh: Tổng {len(all_ch)} chương | Chưa dịch: {len(pending)}")
        if os.getenv("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
                fh.write(f"has_new={'true' if pending else 'false'}\n")
        return

    CHAPS.mkdir(parents=True, exist_ok=True)
    fixed = fix_existing_titles()
    keys = [k.strip() for k in re.split(r"[\s,;]+", os.environ["GEMINI_API_KEY"]) if k.strip()]
    quota_hit, done, pending, rem = False, 0, [], 0
    try:
        tr = Translator(keys, glos)
    except StopBatch as sb:
        print(f"[Tạm dừng] {sb}")
        if fixed > 0:
            subprocess.run([sys.executable, str(SCRIPTS / "build_site_and_epub.py")], check=True)
        return

    with Fetcher() as f:
        r_book, all_ch = parse_dir(f.get(args.url), args.url, bid)
        print(f"Truyện: '{r_book}' | Tổng chương: {len(all_ch)}")
        if not all_ch:
            raise RuntimeError("Không lấy được danh sách chương từ mục lục.")
        if not META.exists():
            META.write_text(json.dumps({"id": f"novel543-{bid}", "title": "Toàn Cầu Băng Phong: Ta Chế Tạo Phòng An Toàn Tận Thế", "author": "Đang cập nhật", "description": f"Bản dịch tự động từ {args.url}", "source_url": args.url}, ensure_ascii=False, indent=2), encoding="utf-8")
        known = {urlparse(c["url"]).path for c in all_ch}
        pending = [c for c in all_ch if c["url"] not in st["processed_urls"]]
        print(f"Đã dịch: {len(st['processed_urls'])} | Còn lại: {len(pending)}")
        for item in pending[: args.limit]:
            if done > 0 and time.monotonic() - t0 > MAX_RUN_SEC:
                print("[Tạm dừng] Đạt ngưỡng 25 phút/lô -> lưu an toàn và chuyển sang lô tiếp.")
                break
            num = st["next_chapter_num"]
            print(f"--> [{num}/{len(all_ch)}] {item['title']}")
            try:
                rt, rb = fetch_chap(f, item["url"], item["title"], bid, known)
                if len(rb) < 50:
                    continue
                vt, vb, nctx = tr.trans_chap(num, rt, rb, st["last_context"])
            except StopBatch as sb:
                print(f"[Tạm dừng] {sb}")
                quota_hit = sb.quota
                break
            (CHAPS / f"{num:04d}.json").write_text(json.dumps({"number": num, "title": vt, "source_url": item["url"], "content": vb}, ensure_ascii=False, indent=2), encoding="utf-8")
            st["processed_urls"][item["url"]] = num
            st["next_chapter_num"] = num + 1
            st["last_context"] = nctx
            STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
            done += 1
            print(f"    Xong: {vt}")
            time.sleep(random.uniform(1.0, 2.0))
        rem = len(all_ch) - len(st["processed_urls"])

    if done > 0 or fixed > 0:
        subprocess.run([sys.executable, str(SCRIPTS / "build_site_and_epub.py")], check=True)
    elif pending and not quota_hit:
        raise RuntimeError("Không dịch được chương nào trong lượt này.")
    if rem > 0 and not quota_hit and args.limit > 5:
        FLAG.write_text(str(rem), encoding="utf-8")


if __name__ == "__main__":
    main()