const TRUSTED_CLIENT_TOKEN = '6A5AA1D4EAFF4E9FB37E23D68491D6F4';
const CHROMIUM_FULL_VERSION = '143.0.3650.75';
const CHROMIUM_MAJOR_VERSION = '143';
const SEC_MS_GEC_VERSION = `1-${CHROMIUM_FULL_VERSION}`;

const EDGE_VOICES = {
  hoaimy: 'vi-VN-HoaiMyNeural',
  namminh: 'vi-VN-NamMinhNeural',
};

function escapeXml(s) {
  return String(s).replace(/[<>&'"]/g, c => ({
    '<': '&lt;',
    '>': '&gt;',
    '&': '&amp;',
    "'": '&apos;',
    '"': '&quot;',
  }[c]));
}

function generateMuid() {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes).map(b => b.toString(16).padStart(2, '0')).join('').toUpperCase();
}

function edgeTimestamp() {
  const d = new Date();
  const days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const pad = n => String(n).padStart(2, '0');
  return `${days[d.getUTCDay()]} ${months[d.getUTCMonth()]} ${pad(d.getUTCDate())} ${d.getUTCFullYear()} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())} GMT+0000 (Coordinated Universal Time)`;
}

async function generateSecMsGec() {
  const unixSec = BigInt(Math.floor(Date.now() / 1000));
  let ticks = unixSec + 11644473600n;
  ticks -= ticks % 300n;
  const raw = `${(ticks * 10000000n).toString()}${TRUSTED_CLIENT_TOKEN}`;
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(raw));
  return Array.from(new Uint8Array(digest))
    .map(b => b.toString(16).padStart(2, '0'))
    .join('')
    .toUpperCase();
}

async function fetchEdgeTts(text, voiceKey) {
  const voiceName = EDGE_VOICES[voiceKey] || EDGE_VOICES.hoaimy;
  const secMsGec = await generateSecMsGec();
  const connId = crypto.randomUUID().replace(/-/g, '');
  const reqId = crypto.randomUUID().replace(/-/g, '');

  const wsUrl =
    `https://speech.platform.bing.com/consumer/speech/synthesize/readaloud/edge/v1` +
    `?TrustedClientToken=${TRUSTED_CLIENT_TOKEN}` +
    `&Sec-MS-GEC=${secMsGec}` +
    `&Sec-MS-GEC-Version=${SEC_MS_GEC_VERSION}` +
    `&ConnectionId=${connId}`;

  const resp = await fetch(wsUrl, {
    headers: {
      'Upgrade': 'websocket',
      'Pragma': 'no-cache',
      'Cache-Control': 'no-cache',
      'Origin': 'chrome-extension://jdiccldimpdaibmpdkjnbmckianbfold',
      'Accept-Encoding': 'gzip, deflate, br, zstd',
      'Accept-Language': 'en-US,en;q=0.9',
      'User-Agent': `Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/${CHROMIUM_MAJOR_VERSION}.0.0.0 Safari/537.36 Edg/${CHROMIUM_MAJOR_VERSION}.0.0.0`,
      'Cookie': `muid=${generateMuid()};`,
    },
  });

  const ws = resp.webSocket;
  if (!ws) {
    throw new Error(`Edge WS HTTP ${resp.status}`);
  }
  ws.accept();

  return await new Promise((resolve, reject) => {
    const chunks = [];
    let settled = false;

    const finish = (err, data) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try { ws.close(); } catch {}
      if (err) reject(err);
      else resolve(data);
    };

    const timer = setTimeout(() => finish(new Error('Edge TTS timeout')), 8000);

    ws.addEventListener('message', event => {
      if (typeof event.data === 'string') {
        if (event.data.includes('Path:turn.end')) {
          const total = chunks.reduce((acc, c) => acc + c.byteLength, 0);
          if (total < 100) {
            finish(new Error('Empty Edge audio'));
            return;
          }
          const merged = new Uint8Array(total);
          let offset = 0;
          for (const c of chunks) {
            merged.set(c, offset);
            offset += c.byteLength;
          }
          finish(null, merged);
        }
      } else if (event.data instanceof ArrayBuffer) {
        const buf = event.data;
        if (buf.byteLength <= 2) return;
        const headerLen = new DataView(buf).getUint16(0, false);
        if (2 + headerLen >= buf.byteLength) return;
        const header = new TextDecoder().decode(buf.slice(2, 2 + headerLen));
        if (header.includes('Path:audio')) {
          chunks.push(new Uint8Array(buf.slice(2 + headerLen)));
        }
      }
    });

    ws.addEventListener('error', () => finish(new Error('Edge WS error')));
    ws.addEventListener('close', e => {
      if (!settled) finish(new Error(`Edge WS closed (${e.code || 0})`));
    });

    const ts = edgeTimestamp();
    ws.send(
      `X-Timestamp:${ts}\r\n` +
      `Content-Type:application/json; charset=utf-8\r\n` +
      `Path:speech.config\r\n\r\n` +
      `{"context":{"synthesis":{"audio":{"metadataoptions":{"sentenceBoundaryEnabled":"false","wordBoundaryEnabled":"false"},"outputFormat":"audio-24khz-48kbitrate-mono-mp3"}}}}`
    );

    const ssml =
      `<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='vi-VN'>` +
      `<voice name='${voiceName}'><prosody pitch='+0Hz' rate='+0%' volume='+0%'>${escapeXml(text)}</prosody></voice>` +
      `</speak>`;

    ws.send(
      `X-RequestId:${reqId}\r\n` +
      `Content-Type:application/ssml+xml\r\n` +
      `X-Timestamp:${ts}Z\r\n` +
      `Path:ssml\r\n\r\n` +
      ssml
    );
  });
}

function splitForGoogle(text, maxLen = 175) {
  if (text.length <= maxLen) return [text];
  const out = [];
  let rem = text;
  while (rem.length > maxLen) {
    let cut = Math.max(rem.lastIndexOf('. ', maxLen), rem.lastIndexOf('! ', maxLen), rem.lastIndexOf('? ', maxLen), rem.lastIndexOf(', ', maxLen));
    if (cut < 60) cut = rem.lastIndexOf(' ', maxLen);
    if (cut < 60) cut = maxLen;
    out.push(rem.slice(0, cut + 1).trim());
    rem = rem.slice(cut + 1).trim();
  }
  if (rem) out.push(rem);
  return out;
}

async function fetchGoogleOne(text) {
  const encoded = encodeURIComponent(text);
  const urls = [
    `https://translate.google.com/translate_tts?ie=UTF-8&tl=vi&client=tw-ob&q=${encoded}`,
    `https://translate.google.com/translate_tts?ie=UTF-8&tl=vi&client=gtx&q=${encoded}`,
  ];

  let lastErr = null;
  for (const u of urls) {
    try {
      const r = await fetch(u, {
        headers: {
          'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
          'Referer': 'https://translate.google.com/',
          'Accept': 'audio/mpeg,audio/*;q=0.9,*/*;q=0.8',
        },
      });
      if (!r.ok) {
        lastErr = new Error('Google TTS HTTP ' + r.status);
        continue;
      }
      const buf = await r.arrayBuffer();
      if (buf.byteLength > 200) {
        return new Uint8Array(buf);
      }
      lastErr = new Error('Google TTS empty audio');
    } catch (e) {
      lastErr = e;
    }
  }
  throw lastErr || new Error('Google TTS failed');
}

async function fetchGoogleTts(text) {
  const parts = splitForGoogle(text, 175);
  const buffers = [];
  for (const p of parts) {
    buffers.push(await fetchGoogleOne(p));
  }
  if (buffers.length === 1) return buffers[0];
  const total = buffers.reduce((s, b) => s + b.byteLength, 0);
  const merged = new Uint8Array(total);
  let off = 0;
  for (const b of buffers) {
    merged.set(b, off);
    off += b.byteLength;
  }
  return merged;
}

export async function onRequestGet(context) {
  const reqUrl = new URL(context.request.url);
  const rawText = (reqUrl.searchParams.get('text') || '').replace(/\s+/g, ' ').trim();
  const voice = (reqUrl.searchParams.get('voice') || 'hoaimy').toLowerCase();
  const isDebug = reqUrl.searchParams.get('debug') === '1';

  if (!rawText) {
    return new Response('Missing text', { status: 400 });
  }
  const text = rawText.slice(0, 450);

  if (isDebug) {
    const info = { voice, text };
    try {
      const b = await fetchEdgeTts(text, voice === 'namminh' ? 'namminh' : 'hoaimy');
      info.edgeOk = true;
      info.edgeBytes = b.byteLength;
    } catch (e) {
      info.edgeOk = false;
      info.edgeError = String(e.message || e);
    }
    return new Response(JSON.stringify(info, null, 2), {
      headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' },
    });
  }

  let audioBytes = null;
  let usedEngine = voice;
  let edgeError = '';

  if (voice === 'hoaimy' || voice === 'namminh') {
    try {
      audioBytes = await fetchEdgeTts(text, voice);
    } catch (e) {
      edgeError = String(e.message || e).replace(/[^\x20-\x7E]/g, '').slice(0, 140);
      usedEngine = 'google-fallback';
    }
  }

  if (!audioBytes) {
    try {
      audioBytes = await fetchGoogleTts(text);
    } catch (err) {
      return new Response('TTS error: ' + String(err), { status: 502 });
    }
  }

  const headers = {
    'Content-Type': 'audio/mpeg',
    'Cache-Control': 'public, max-age=86400',
    'X-TTS-Engine': usedEngine,
  };
  if (edgeError) headers['X-TTS-Error'] = edgeError;

  return new Response(audioBytes, { status: 200, headers });
}