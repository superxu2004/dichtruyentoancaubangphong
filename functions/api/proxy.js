const ALLOWED_HOSTS = new Set([
  'www.novel543.com',
  'novel543.com',
  'm.xsw.tw',
  'www.xsw.tw',
  'xsw.tw',
  'ixdzs8.com',
  'www.ixdzs8.com',
  'www.ttkan.co',
  'ttkan.co',
  'cn.ttkan.co',
  'www.wa01.com',
  'wa01.com',
]);

export async function onRequestGet(context) {
  const reqUrl = new URL(context.request.url);
  const target = reqUrl.searchParams.get('url');
  if (!target) {
    return new Response('Missing url parameter', { status: 400 });
  }

  let parsed;
  try {
    parsed = new URL(target);
  } catch {
    return new Response('Invalid url', { status: 400 });
  }

  if (!ALLOWED_HOSTS.has(parsed.hostname)) {
    return new Response('Host not allowed', { status: 403 });
  }

  const ref = reqUrl.searchParams.get('ref') || `${parsed.origin}/`;
  const isMobile = parsed.hostname.startsWith('m.');
  const ua = isMobile
    ? 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36'
    : 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';

  try {
    const res = await fetch(parsed.toString(), {
      method: 'GET',
      redirect: 'follow',
      headers: {
        'User-Agent': ua,
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8',
        'Accept-Language': 'zh-TW,zh;q=0.9,vi;q=0.8,en;q=0.7',
        'Referer': ref,
        'Cache-Control': 'no-cache',
      },
    });

    const body = await res.arrayBuffer();
    const contentType = res.headers.get('content-type') || 'text/html; charset=utf-8';

    return new Response(body, {
      status: res.status,
      headers: {
        'Content-Type': contentType,
        'Cache-Control': 'no-store',
        'X-Upstream-Status': String(res.status),
      },
    });
  } catch (err) {
    return new Response('Proxy fetch error: ' + String(err), { status: 502 });
  }
}