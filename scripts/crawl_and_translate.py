<!DOCTYPE html>
<html lang="vi" data-theme="dark">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Đọc Truyện Tự Động</title>
  <style>
    :root {
      --bg: #f8f9fa;
      --surface: #ffffff;
      --text: #1f2328;
      --text-muted: #59636e;
      --border: #d8dee4;
      --accent: #2563eb;
      --accent-hover: #1d4ed8;
      --highlight: #eff6ff;
      --reader-font: Georgia, "Times New Roman", serif;
      --reader-size: 19px;
      --reader-line: 1.85;
    }
    [data-theme="sepia"] {
      --bg: #f4ecd8;
      --surface: #fbf6e9;
      --text: #3b2f21;
      --text-muted: #786650;
      --border: #dfd3b8;
      --accent: #9a5b13;
      --accent-hover: #7c470b;
      --highlight: #efe4ca;
    }
    [data-theme="dark"] {
      --bg: #121417;
      --surface: #1b1f24;
      --text: #d4d9df;
      --text-muted: #8b949e;
      --border: #2d333b;
      --accent: #58a6ff;
      --accent-hover: #79b8ff;
      --highlight: #1f2a38;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background-color: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      transition: background-color 0.2s, color 0.2s;
      min-height: 100vh;
    }
    a { color: inherit; text-decoration: none; }
    .topbar {
      position: sticky;
      top: 0;
      z-index: 50;
      background: var(--surface);
      border-bottom: 1px solid var(--border);
      padding: 0 16px;
      height: 56px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }
    .topbar-left { display: flex; align-items: center; gap: 10px; min-width: 0; }
    .brand { font-weight: 700; font-size: 1rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; cursor: pointer; }
    .topbar-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
    .btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      padding: 8px 14px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      font-size: 0.9rem;
      font-weight: 500;
      cursor: pointer;
    }
    .btn:hover { background: var(--highlight); border-color: var(--accent); }
    .btn:disabled { opacity: 0.45; cursor: not-allowed; }
    .btn-primary { background: var(--accent); color: #fff; border-color: var(--accent); }
    .btn-primary:hover { background: var(--accent-hover); border-color: var(--accent-hover); color: #fff; }
    .btn-icon { padding: 8px 10px; }
    .container { max-width: 820px; margin: 0 auto; padding: 24px 16px 64px; }
    .book-card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 24px;
      margin-bottom: 24px;
    }
    .book-title { font-size: 1.65rem; line-height: 1.3; margin-bottom: 8px; }
    .book-meta { color: var(--text-muted); font-size: 0.9rem; display: flex; flex-wrap: wrap; gap: 8px 18px; margin-bottom: 14px; }
    .book-desc { line-height: 1.6; color: var(--text); margin-bottom: 20px; font-size: 0.95rem; }
    .book-actions { display: flex; flex-wrap: wrap; gap: 10px; }
    .toc-controls { display: flex; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
    .search-input {
      flex: 1;
      min-width: 200px;
      padding: 9px 14px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      font-size: 0.95rem;
      outline: none;
    }
    .search-input:focus { border-color: var(--accent); }
    .chapter-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 8px; }
    .chapter-item {
      display: block;
      padding: 11px 14px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 8px;
      font-size: 0.93rem;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .chapter-item:hover { border-color: var(--accent); background: var(--highlight); }
    .chapter-item.is-current { border-color: var(--accent); background: var(--highlight); font-weight: 600; }
    .reader-container { max-width: 740px; margin: 0 auto; }
    .reader-header { text-align: center; margin-bottom: 28px; padding-bottom: 18px; border-bottom: 1px solid var(--border); }
    .reader-chapter-title { font-size: 1.5rem; line-height: 1.35; margin-bottom: 14px; }
    .reader-nav { display: flex; justify-content: center; align-items: center; gap: 10px; flex-wrap: wrap; }
    .reader-content { font-family: var(--reader-font); font-size: var(--reader-size); line-height: var(--reader-line); }
    .reader-content p { margin-bottom: 1.15em; text-align: justify; }
    .reader-footer { margin-top: 36px; padding-top: 22px; border-top: 1px solid var(--border); }
    .overlay { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.55); z-index: 90; display: none; }
    .overlay.open { display: block; }
    .drawer {
      position: fixed;
      top: 0;
      left: 0;
      bottom: 0;
      width: min(340px, 88vw);
      background: var(--surface);
      border-right: 1px solid var(--border);
      z-index: 100;
      transform: translateX(-100%);
      transition: transform 0.22s ease;
      display: flex;
      flex-direction: column;
    }
    .drawer.open { transform: translateX(0); }
    .drawer-header { padding: 14px 16px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; font-weight: 700; }
    .drawer-body { padding: 12px; overflow-y: auto; flex: 1; display: flex; flex-direction: column; gap: 6px; }
    .settings-panel {
      position: fixed;
      top: 64px;
      right: 16px;
      width: min(300px, calc(100vw - 32px));
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 16px;
      box-shadow: 0 12px 32px rgba(0, 0, 0, 0.28);
      z-index: 100;
      display: none;
    }
    .settings-panel.open { display: block; }
    .setting-row { margin-bottom: 14px; }
    .setting-row:last-child { margin-bottom: 0; }
    .setting-label { display: block; font-size: 0.85rem; color: var(--text-muted); margin-bottom: 8px; }
    .setting-group { display: flex; gap: 8px; }
    .setting-group .btn { flex: 1; padding: 7px 8px; font-size: 0.85rem; }
    .hidden { display: none !important; }
    .status-msg { text-align: center; padding: 48px 16px; color: var(--text-muted); }
    @media (max-width: 600px) {
      .book-card { padding: 18px; }
      .book-title { font-size: 1.35rem; }
      .reader-chapter-title { font-size: 1.25rem; }
      .hide-mobile { display: none; }
    }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-left">
      <button class="btn btn-icon" id="btnOpenDrawer" title="Mở mục lục">☰</button>
      <a href="#" class="brand" id="navTitle">Đọc Truyện</a>
    </div>
    <div class="topbar-actions">
      <a class="btn" id="navEpubBtn" href="truyen.epub" download>⬇ <span class="hide-mobile">EPUB</span></a>
      <button class="btn btn-icon" id="btnThemeQuick" title="Chuyển chế độ Sáng/Tối">🌙</button>
      <button class="btn btn-icon" id="btnSettings" title="Cài đặt hiển thị">Aa</button>
    </div>
  </header>

  <main class="container">
    <div id="loadingMsg" class="status-msg">Đang tải danh sách truyện...</div>

    <section id="homeView" class="hidden">
      <div class="book-card">
        <h1 class="book-title" id="bookTitle"></h1>
        <div class="book-meta">
          <span id="bookAuthor"></span>
          <span id="bookTotal"></span>
          <span id="bookUpdated"></span>
        </div>
        <p class="book-desc" id="bookDesc"></p>
        <div class="book-actions">
          <a class="btn btn-primary" id="btnResumeRead" href="#chap-1">Đọc từ đầu</a>
          <a class="btn" id="btnDownloadEpub" href="truyen.epub" download>⬇ Tải EPUB mới nhất</a>
        </div>
      </div>

      <div class="toc-controls">
        <input type="text" id="tocSearch" class="search-input" placeholder="Tìm nhanh số chương hoặc tiêu đề..." />
        <button class="btn" id="btnSortToc">Sắp xếp: Từ đầu</button>
      </div>

      <div class="chapter-list" id="homeChapterList"></div>
    </section>

    <article id="readerView" class="reader-container hidden">
      <div class="reader-header">
        <h1 class="reader-chapter-title" id="readerTitle"></h1>
        <div class="reader-nav">
          <button class="btn" id="prevTop">← Chương trước</button>
          <a class="btn" href="#">Mục lục</a>
          <button class="btn" id="nextTop">Chương sau →</button>
        </div>
      </div>

      <div class="reader-content" id="readerContent"></div>

      <div class="reader-footer">
        <div class="reader-nav">
          <button class="btn" id="prevBottom">← Chương trước</button>
          <a class="btn" href="#">Mục lục</a>
          <button class="btn" id="nextBottom">Chương sau →</button>
        </div>
      </div>
    </article>
  </main>

  <div class="overlay" id="overlay"></div>

  <aside class="drawer" id="tocDrawer">
    <div class="drawer-header">
      <span>Mục lục</span>
      <button class="btn btn-icon" id="btnCloseDrawer">✕</button>
    </div>
    <div style="padding: 10px 12px 0;">
      <input type="text" id="drawerSearch" class="search-input" style="width:100%" placeholder="Lọc chương..." />
    </div>
    <div class="drawer-body" id="drawerChapterList"></div>
  </aside>

  <div class="settings-panel" id="settingsPanel">
    <div class="setting-row">
      <span class="setting-label">Chế độ màu nền</span>
      <div class="setting-group">
        <button class="btn" data-set-theme="light">Sáng</button>
        <button class="btn" data-set-theme="sepia">Giấy</button>
        <button class="btn" data-set-theme="dark">Tối</button>
      </div>
    </div>
    <div class="setting-row">
      <span class="setting-label">Cỡ chữ: <strong id="fontSizeVal">19px</strong></span>
      <div class="setting-group">
        <button class="btn" id="btnFontMinus">A-</button>
        <button class="btn" id="btnFontReset">Mặc định</button>
        <button class="btn" id="btnFontPlus">A+</button>
      </div>
    </div>
    <div class="setting-row">
      <span class="setting-label">Phông chữ đọc</span>
      <div class="setting-group">
        <button class="btn" data-set-font="serif">Có chân (Sách)</button>
        <button class="btn" data-set-font="sans">Không chân</button>
      </div>
    </div>
  </div>

  <script>
    const state = {
      toc: null,
      sortDesc: false,
      currentChapterNum: null,
      prefs: {
        theme: localStorage.getItem("reader_theme") || "dark",
        fontSize: parseInt(localStorage.getItem("reader_font_size") || "19", 10),
        fontType: localStorage.getItem("reader_font_type") || "serif"
      }
    };
    const $ = (id) => document.getElementById(id);

    function applyPrefs() {
      document.documentElement.setAttribute("data-theme", state.prefs.theme);
      document.documentElement.style.setProperty("--reader-size", `${state.prefs.fontSize}px`);
      document.documentElement.style.setProperty(
        "--reader-font",
        state.prefs.fontType === "serif"
          ? 'Georgia, "Times New Roman", serif'
          : '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif'
      );
      $("fontSizeVal").textContent = `${state.prefs.fontSize}px`;
      $("btnThemeQuick").textContent = state.prefs.theme === "dark" ? "☀️" : "🌙";
      localStorage.setItem("reader_theme", state.prefs.theme);
      localStorage.setItem("reader_font_size", String(state.prefs.fontSize));
      localStorage.setItem("reader_font_type", state.prefs.fontType);
    }

    function getLastReadKey() { return `novel_last_read_${state.toc?.id || "default"}`; }
    function getLastReadChapter() {
      const val = localStorage.getItem(getLastReadKey());
      return val ? parseInt(val, 10) : null;
    }
    function setLastReadChapter(num) { localStorage.setItem(getLastReadKey(), String(num)); }

    function renderChapterList(container, filterText = "", useSort = false) {
      container.innerHTML = "";
      if (!state.toc) return;
      const keyword = filterText.trim().toLowerCase();
      let list = [...state.toc.chapters];
      if (useSort && state.sortDesc) list.reverse();

      const lastRead = getLastReadChapter();
      const activeNum = state.currentChapterNum || lastRead;
      const filtered = keyword
        ? list.filter((c) => c.title.toLowerCase().includes(keyword) || String(c.number).includes(keyword))
        : list;

      if (!filtered.length) {
        const empty = document.createElement("div");
        empty.className = "status-msg";
        empty.textContent = "Không tìm thấy chương phù hợp.";
        container.appendChild(empty);
        return;
      }

      const frag = document.createDocumentFragment();
      for (const ch of filtered) {
        const a = document.createElement("a");
        a.href = `#chap-${ch.number}`;
        a.className = "chapter-item" + (ch.number === activeNum ? " is-current" : "");
        a.textContent = ch.title;
        a.addEventListener("click", closeDrawers);
        frag.appendChild(a);
      }
      container.appendChild(frag);
    }

    function showHome() {
      state.currentChapterNum = null;
      $("homeView").classList.remove("hidden");
      $("readerView").classList.add("hidden");
      document.title = state.toc.title;

      const lastRead = getLastReadChapter();
      const firstNum = state.toc.chapters[0]?.number || 1;
      const resumeBtn = $("btnResumeRead");
      if (lastRead && state.toc.chapters.some((c) => c.number === lastRead)) {
        resumeBtn.href = `#chap-${lastRead}`;
        resumeBtn.textContent = `Đọc tiếp Chương ${lastRead}`;
      } else {
        resumeBtn.href = `#chap-${firstNum}`;
        resumeBtn.textContent = "Bắt đầu đọc";
      }

      renderChapterList($("homeChapterList"), $("tocSearch").value, true);
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    async function showChapter(num) {
      const idx = state.toc.chapters.findIndex((c) => c.number === num);
      if (idx === -1) { showHome(); return; }

      state.currentChapterNum = num;
      setLastReadChapter(num);

      $("homeView").classList.add("hidden");
      $("readerView").classList.remove("hidden");

      const chMeta = state.toc.chapters[idx];
      $("readerTitle").textContent = chMeta.title;
      $("readerContent").innerHTML = '<div class="status-msg">Đang tải nội dung...</div>';
      document.title = `${chMeta.title} - ${state.toc.title}`;

      const prevCh = state.toc.chapters[idx - 1];
      const nextCh = state.toc.chapters[idx + 1];

      const bindNav = (btn, target) => {
        btn.disabled = !target;
        btn.onclick = target ? () => { location.hash = `#chap-${target.number}`; } : null;
      };
      bindNav($("prevTop"), prevCh);
      bindNav($("prevBottom"), prevCh);
      bindNav($("nextTop"), nextCh);
      bindNav($("nextBottom"), nextCh);

      window.scrollTo({ top: 0, behavior: "instant" });

      try {
        const res = await fetch(`${chMeta.file}?v=${state.toc.version_ts}`);
        if (!res.ok) throw new Error("Không tải được dữ liệu chương.");
        const data = await res.json();

        const contentEl = $("readerContent");
        contentEl.innerHTML = "";
        const paragraphs = (data.content || "").split(/\r?\n/).map((s) => s.trim()).filter(Boolean);

        const frag = document.createDocumentFragment();
        for (const text of paragraphs) {
          const p = document.createElement("p");
          p.textContent = text;
          frag.appendChild(p);
        }
        contentEl.appendChild(frag);
      } catch (err) {
        $("readerContent").innerHTML = `<div class="status-msg">Lỗi tải chương: ${err.message}</div>`;
      }
    }

    function handleRoute() {
      if (!state.toc) return;
      const match = location.hash.match(/^#chap-(\d+)$/);
      if (match) showChapter(parseInt(match[1], 10));
      else showHome();
    }

    function closeDrawers() {
      $("tocDrawer").classList.remove("open");
      $("settingsPanel").classList.remove("open");
      $("overlay").classList.remove("open");
    }

    function setupEvents() {
      $("btnOpenDrawer").addEventListener("click", () => {
        renderChapterList($("drawerChapterList"), $("drawerSearch").value, false);
        $("tocDrawer").classList.add("open");
        $("overlay").classList.add("open");
        setTimeout(() => {
          const activeEl = $("drawerChapterList").querySelector(".is-current");
          if (activeEl) activeEl.scrollIntoView({ block: "center" });
        }, 50);
      });
      $("btnCloseDrawer").addEventListener("click", closeDrawers);
      $("overlay").addEventListener("click", closeDrawers);
      $("btnSettings").addEventListener("click", (e) => {
        e.stopPropagation();
        const isOpen = $("settingsPanel").classList.toggle("open");
        $("overlay").classList.toggle("open", isOpen);
      });
      $("btnThemeQuick").addEventListener("click", () => {
        state.prefs.theme = state.prefs.theme === "dark" ? "light" : "dark";
        applyPrefs();
      });
      document.querySelectorAll("[data-set-theme]").forEach((btn) => {
        btn.addEventListener("click", () => { state.prefs.theme = btn.dataset.setTheme; applyPrefs(); });
      });
      document.querySelectorAll("[data-set-font]").forEach((btn) => {
        btn.addEventListener("click", () => { state.prefs.fontType = btn.dataset.setFont; applyPrefs(); });
      });
      $("btnFontMinus").addEventListener("click", () => { state.prefs.fontSize = Math.max(14, state.prefs.fontSize - 1); applyPrefs(); });
      $("btnFontPlus").addEventListener("click", () => { state.prefs.fontSize = Math.min(28, state.prefs.fontSize + 1); applyPrefs(); });
      $("btnFontReset").addEventListener("click", () => { state.prefs.fontSize = 19; applyPrefs(); });
      $("tocSearch").addEventListener("input", (e) => renderChapterList($("homeChapterList"), e.target.value, true));
      $("drawerSearch").addEventListener("input", (e) => renderChapterList($("drawerChapterList"), e.target.value, false));
      $("btnSortToc").addEventListener("click", () => {
        state.sortDesc = !state.sortDesc;
        $("btnSortToc").textContent = state.sortDesc ? "Sắp xếp: Mới nhất" : "Sắp xếp: Từ đầu";
        renderChapterList($("homeChapterList"), $("tocSearch").value, true);
      });
      window.addEventListener("keydown", (e) => {
        if (state.currentChapterNum === null) return;
        if (["INPUT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
        if (e.key === "ArrowLeft" && !$("prevTop").disabled) $("prevTop").click();
        if (e.key === "ArrowRight" && !$("nextTop").disabled) $("nextTop").click();
      });
      window.addEventListener("hashchange", handleRoute);
    }

    async function init() {
      applyPrefs();
      setupEvents();
      try {
        const res = await fetch(`toc.json?t=${Date.now()}`);
        if (!res.ok) throw new Error("Chưa tìm thấy file toc.json.");
        state.toc = await res.json();

        $("loadingMsg").classList.add("hidden");
        $("navTitle").textContent = state.toc.title;
        $("bookTitle").textContent = state.toc.title;
        $("bookAuthor").textContent = `Tác giả: ${state.toc.author}`;
        $("bookTotal").textContent = `Tổng số: ${state.toc.total_chapters} chương`;
        $("bookUpdated").textContent = `Cập nhật: ${state.toc.updated_at}`;
        $("bookDesc").textContent = state.toc.description;

        const epubHref = `${state.toc.epub_url}?v=${state.toc.version_ts}`;
        $("navEpubBtn").href = epubHref;
        $("btnDownloadEpub").href = epubHref;
        handleRoute();
      } catch (err) {
        $("loadingMsg").textContent = `Không thể tải truyện: ${err.message}`;
      }
    }
    init();
  </script>
</body>
</html>
