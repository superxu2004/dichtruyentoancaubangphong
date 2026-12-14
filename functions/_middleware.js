const COOKIE_NAME = 'site_auth';
const MAX_AGE_SEC = 30 * 24 * 60 * 60; // Nhớ đăng nhập 30 ngày

async function makeToken(pass) {
  const data = new TextEncoder().encode(`novel-gate-v1:${pass}`);
  const hash = await crypto.subtle.digest('SHA-256', data);
  return Array.from(new Uint8Array(hash))
    .map(b => b.toString(16).padStart(2, '0'))
    .join('');
}

function getCookie(req, name) {
  const raw = req.headers.get('Cookie') || '';
  for (const part of raw.split(';')) {
    const idx = part.indexOf('=');
    if (idx === -1) continue;
    if (part.slice(0, idx).trim() === name) {
      return part.slice(idx + 1).trim();
    }
  }
  return '';
}

const LOGIN_HTML = `<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Đăng nhập để đọc truyện</title>
  <style>
    * { box-sizing:border-box; }
    body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center; padding:16px; background:#f4ecd8; color:#2c2416; font-family:system-ui,-apple-system,sans-serif; }
    .box { width:100%; max-width:360px; background:#fbf6e9; border:1px solid #dfd2b5; border-radius:12px; padding:24px; box-shadow:0 8px 24px rgba(0,0,0,.08); }
    h1 { margin:0 0 8px; font-size:20px; text-align:center; }
    p { margin:0 0 16px; font-size:14px; color:#6e614c; text-align:center; }
    input { width:100%; padding:10px 12px; border:1px solid #dfd2b5; border-radius:8px; font-size:15px; background:#fff; color:#2c2416; margin-bottom:12px; }
    button { width:100%; padding:10px 14px; border:0; border-radius:8px; background:#8c5a2b; color:#fff; font-size:15px; font-weight:600; cursor:pointer; }
    button:disabled { opacity:.6; cursor:not-allowed; }
    .err { margin-top:10px; min-height:20px; font-size:13.5px; color:#b42318; text-align:center; }
  </style>
</head>
<body>
  <form class="box" id="f">
    <h1>🔒 Trang đọc riêng tư</h1>
    <p>Nhập mật khẩu để tiếp tục đọc truyện</p>
    <input id="pw" type="password" placeholder="Nhập mật khẩu..." autocomplete="current-password" autofocus required>
    <button id="btn" type="submit">Vào đọc</button>
    <div class="err" id="err"></div>
  </form>
  <script>
    const f = document.getElementById('f');
    const pw = document.getElementById('pw');
    const btn = document.getElementById('btn');
    const err = document.getElementById('err');
    f.onsubmit = async e => {
      e.preventDefault();
      err.textContent = '';
      btn.disabled = true;
      try {
        const r = await fetch('/__login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ password: pw.value }),
        });
        if (r.ok) {
          location.reload();
        } else {
          err.textContent = 'Sai mật khẩu, vui lòng thử lại.';
          pw.select();
          btn.disabled = false;
        }
      } catch {
        err.textContent = 'Lỗi kết nối, thử lại sau.';
        btn.disabled = false;
      }
    };
  </script>
</body>
</html>`;

export async function onRequest(context) {
  const pass = (context.env.SITE_PASS || '').trim();
  // Nếu chưa cài SITE_PASS trên Cloudflare thì tạm mở bình thường
  if (!pass) {
    return context.next();
  }

  const url = new URL(context.request.url);

  // Giữ mở cầu nối proxy để bot GitHub Actions cào truyện không bị chặn
  if (url.pathname === '/api/proxy') {
    return context.next();
  }

  const expectedToken = await makeToken(pass);

  // Xử lý đăng nhập
  if (url.pathname === '/__login' && context.request.method === 'POST') {
    let inputPass = '';
    try {
      const body = await context.request.json();
      inputPass = String(body.password || '');
    } catch {}

    if (inputPass === pass) {
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: {
          'Content-Type': 'application/json',
          'Cache-Control': 'no-store',
          'Set-Cookie': `${COOKIE_NAME}=${expectedToken}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${MAX_AGE_SEC}`,
        },
      });
    }
    return new Response(JSON.stringify({ ok: false }), {
      status: 401,
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
    });
  }

  // Hỗ trợ đăng xuất nhanh khi mở link ?logout=1
  if (url.searchParams.get('logout') === '1') {
    return new Response(null, {
      status: 302,
      headers: {
        'Location': url.pathname,
        'Set-Cookie': `${COOKIE_NAME}=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0`,
      },
    });
  }

  // Đã có cookie hợp lệ -> cho vào web bình thường
  if (getCookie(context.request, COOKIE_NAME) === expectedToken) {
    return context.next();
  }

  // Chặn truy cập trực tiếp vào API hoặc file JSON chương khi chưa đăng nhập
  if (url.pathname.startsWith('/api/') || url.pathname.endsWith('.json')) {
    return new Response('Unauthorized', {
      status: 401,
      headers: { 'Cache-Control': 'no-store' },
    });
  }

  // Hiện màn hình nhập mật khẩu
  return new Response(LOGIN_HTML, {
    status: 200,
    headers: {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-store',
    },
  });
}