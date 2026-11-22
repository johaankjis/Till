// Instrumented raw-WebSocket streaming client (protocol level, uses `ws`, no Deepgram SDK).
// Works against the local mock or (only with explicit authorization, see run-live.mjs) the real service.
// Probe code: no retries, no reconnection, no persistence, no audio logging.

import WebSocket from 'ws';
import { SessionTimer } from './timing.mjs';
import { audioSecondsForBytes, bytesPerSecond, deepgramQueryFor, assertNoSilentResample } from './manifest.mjs';
import { frames } from './synth-audio.mjs';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Redact anything credential-shaped before it can reach a log or report. */
export function redact(value) {
  const s = typeof value === 'string' ? value : JSON.stringify(value);
  return s.replace(/(Authorization"?\s*[:=]\s*"?)(Token|Bearer)\s+[^\s"',}]+/gi, '$1$2 [REDACTED]').replace(/(api[_-]?key"?\s*[:=]\s*"?)[^\s"',}]+/gi, '$1[REDACTED]');
}

export function buildListenUrl(baseWsUrl, manifest, { model, language, extra } = {}) {
  const q = deepgramQueryFor(manifest, { model, language, extra });
  const u = new URL('/v1/listen', baseWsUrl);
  for (const [k, v] of Object.entries(q)) u.searchParams.set(k, v);
  return u;
}

/**
 * Stream one clip and measure.
 * @param {object} o
 * @param {string} o.baseWsUrl     ws://127.0.0.1:port (mock) or wss://api.deepgram.com (live; gated elsewhere)
 * @param {'mock-server'|'deepgram'} o.service
 * @param {string} o.token         credential string; sent only in the Authorization header, never logged
 * @param {object} o.manifest      audio manifest (must be candidate/verified, frame_bytes known)
 * @param {Buffer} o.pcm
 * @param {number} [o.paceFactor=1]
 * @param {object} [o.groundTruth]
 * @param {object} [o.extra]       extra query params (interim_results etc.)
 * @param {number} [o.keepAliveEveryMs]  send KeepAlive text frames on this cadence while connected (docs: every 3-5 s)
 */
export async function streamClip({ baseWsUrl, service, token, manifest, pcm, paceFactor = 1, groundTruth = null, extra = {}, keepAliveEveryMs = null, tailWaitMs = 0, model, language }) {
  if (!Number.isFinite(paceFactor) || paceFactor <= 0) throw new Error('paceFactor must be finite and positive');
  if (manifest.container !== 'none' || manifest.encoding !== 'pcm_s16le') throw new Error('this probe streams raw pcm_s16le only; other formats require separate validation');
  if (!Number.isFinite(manifest.frame_duration_ms) || manifest.frame_duration_ms <= 0) throw new Error('frame_duration_ms must be known, finite and positive');
  if (!pcm.length || pcm.length % (manifest.channels * 2) !== 0) throw new Error('PCM must be nonempty and sample-aligned');
  assertNoSilentResample(manifest, manifest.sample_rate_hz);
  if (!manifest.frame_bytes) throw new Error('frame_bytes unknown in manifest: refusing to invent a chunk size');
  const bps = bytesPerSecond(manifest);
  const timer = new SessionTimer({ bytesPerSecond: bps, service, paceFactor, groundTruth });
  const url = buildListenUrl(baseWsUrl, manifest, { model, language, extra });
  const transcript = [];
  const events = []; // {type, wall_ms}
  timer.markConnectStart();
  const ws = new WebSocket(url, { headers: { Authorization: `Token ${token}` } });
  const closed = new Promise((resolve) => ws.once('close', (code, reason) => { timer.onClose(); resolve({ code, reason: reason.toString() }); }));
  const opened = new Promise((resolve, reject) => {
    ws.once('open', () => { timer.markOpen(); resolve(); });
    ws.once('unexpected-response', (_req, res) => reject(new Error(`handshake rejected: HTTP ${res.statusCode} dg-error=${res.headers['dg-error'] ?? '-'}`)));
    ws.once('error', (e) => reject(new Error(redact(e.message))));
  });
  ws.on('message', (data, isBinary) => {
    if (isBinary) return;
    let msg; try { msg = JSON.parse(data.toString('utf8')); } catch { return; }
    timer.onMessage(msg);
    events.push({ type: msg.type, wall_ms: timer.rel() });
    if (msg.type === 'Results' && msg.channel?.alternatives?.[0]?.transcript) transcript.push({ is_final: msg.is_final, speech_final: !!msg.speech_final, text: msg.channel.alternatives[0].transcript });
  });
  await opened;

  let ka = null;
  if (keepAliveEveryMs) ka = setInterval(() => { if (ws.readyState === ws.OPEN) ws.send(JSON.stringify({ type: 'KeepAlive' })); }, keepAliveEveryMs);

  const frameMs = manifest.frame_duration_ms;
  let k = 0, startMono = null;
  for (const f of frames(pcm, manifest.frame_bytes)) {
    if (startMono === null) startMono = performance.now();
    const due = startMono + (k * frameMs) / paceFactor;
    const wait = due - performance.now();
    if (wait > 0) await sleep(wait);
    ws.send(f, { binary: true });
    timer.onAudioSent(f.length);
    k++;
  }
  if (tailWaitMs) await sleep(tailWaitMs);
  ws.send(JSON.stringify({ type: 'CloseStream' }));
  timer.onCloseStreamSent();
  const closeInfo = await closed;
  if (ka) clearInterval(ka);
  return { report: timer.report(), close: closeInfo, transcript, events, sent: { frames: k, bytes: pcm.length, audio_s: audioSecondsForBytes(manifest, pcm.length) }, url_params: Object.fromEntries(url.searchParams) };
}
