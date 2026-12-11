const TRUSTED_CLIENT_TOKEN = '6A5AA1D4EAFF4E9FB37E23D68491D6F4';
const SEC_MS_GEC_VERSION = '1-130.0.2849.68';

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
      'Origin': 'chrome-extension://jdiccldimpdaibmpdkjnbmckianbfold',
      'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0',
    },
  });

  const ws = resp.webSocket;
  if (!ws) {
    throw new Error('Edge WebSocket unavailable: HTTP ' + resp.status);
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

    const timer = setTimeout(() => finish(new Error('Edge TTS timeout')), 5000);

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
    ws.addEventListener('close', () => {
      if (!settled) finish(new Error('Edge WS closed early'));
    });

    const ts = new Date().toISOString();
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
      `Path:ssml\r\n\r\n` +
      ssml
    );
  });
}

async function fetchGoogleTts(text) {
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

export async function onRequestGet(context) {
  const reqUrl = new URL(context.request.url);
  const rawText = (reqUrl.searchParams.get('text') || '').replace(/\s+/g, ' ').trim();
  const voice = (reqUrl.searchParams.get('voice') || 'hoaimy').toLowerCase();

  if (!rawText) {
    return new Response('Missing text', { status: 400 });
  }
  const text = rawText.slice(0, 220);

  let audioBytes = null;
  let usedEngine = voice;

  if (voice === 'hoaimy' || voice === 'namminh') {
    try {
      audioBytes = await fetchEdgeTts(text, voice);
    } catch {
      // Tự động dự phòng sang Google Tiếng Việt nếu Edge tạm nghẽn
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

  return new Response(audioBytes, {
    status: 200,
    headers: {
      'Content-Type': 'audio/mpeg',
      'Cache-Control': 'public, max-age=86400',
      'X-TTS-Engine': usedEngine,
    },
  });
}