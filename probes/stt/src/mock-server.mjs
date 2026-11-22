// LOCAL MOCK of the Deepgram /v1/listen WebSocket protocol. NOT Deepgram.
//
// Purpose: offline protocol + instrumentation checks. Message shapes follow the AsyncAPI spec at
// https://developers.deepgram.com/reference/speech-to-text/listen-streaming.md (retrieved 2026-11-22).
// Everything it "transcribes" is a fixed placeholder string chosen by a trivial energy gate.
// Timings it produces are synthetic and must never be reported as Deepgram latency.
//
// Behaviours that the public docs do NOT pin down are marked ASSUMED in comments (e.g. close codes).

import { WebSocketServer } from 'ws';
import { randomUUID, createHash } from 'node:crypto';

const SUPPORTED_RAW = { linear16: 2 }; // bytes per sample the mock can interpret

export async function startMockDeepgram({
  host = '127.0.0.1',
  idleTimeoutMs = 10_000, // docs: NET-0001 after 10 s without audio or KeepAlive
  processingDelayMs = 30, // synthetic server "thinking" time; deliberately labelled synthetic
  interimEveryMs = 250, // audio-time cadence of interim results
  defaultEndpointingMs = 300,
  speechRmsThreshold = 1000,
} = {}) {
  const log = { handshakes: [], connections: [] };
  const wss = new WebSocketServer({
    host, port: 0,
    verifyClient: (info, cb) => {
      const url = new URL(info.req.url, 'ws://x');
      const auth = info.req.headers['authorization'] ?? '';
      const q = Object.fromEntries(url.searchParams.entries());
      // Never record the credential itself, only the scheme.
      const rec = { path: url.pathname, query: q, auth_scheme: auth.split(' ')[0] || null, has_auth: auth.length > 0, protocols: info.req.headers['sec-websocket-protocol'] ?? null };
      log.handshakes.push(rec);
      const fail = (code, msg) => cb(false, code, msg, { 'dg-error': msg, 'dg-request-id': randomUUID() });
      if (url.pathname !== '/v1/listen') return fail(404, 'unknown path');
      if (!/^(token|bearer) \S+$/i.test(auth)) return fail(401, 'INVALID_AUTH: missing or malformed Authorization header');
      // Docs: raw audio requires encoding AND sample_rate; containerized must omit them.
      if (!!q.encoding !== !!q.sample_rate) return fail(400, 'encoding and sample_rate must be provided together (raw audio) or both omitted (containerized audio)');
      if (q.encoding && !(q.encoding in SUPPORTED_RAW)) return fail(400, `mock supports encoding ${Object.keys(SUPPORTED_RAW).join(',')} only`);
      cb(true);
    },
  });
  await new Promise((r) => wss.once('listening', r));
  const { port } = wss.address();

  wss.on('connection', (ws, req) => {
    const url = new URL(req.url, 'ws://x');
    const q = Object.fromEntries(url.searchParams.entries());
    const conn = { binary_frames: 0, binary_bytes: 0, text_messages: [], sent_types: [], closed: null, empty_frames: 0 };
    log.connections.push(conn);
    const bytesPerSample = SUPPORTED_RAW[q.encoding ?? 'linear16'] ?? 2;
    const rate = Number(q.sample_rate ?? 16000), channels = Number(q.channels ?? 1);
    const bps = rate * channels * bytesPerSample;
    const wantInterim = q.interim_results === 'true', wantVad = q.vad_events === 'true';
    const endpointingMs = q.endpointing && q.endpointing !== 'false' ? Number(q.endpointing) : defaultEndpointingMs;
    const utteranceEndMs = q.utterance_end_ms ? Number(q.utterance_end_ms) : null;
    const requestId = randomUUID();
    const sha = createHash('sha256');

    let cursorS = 0, inSpeech = false, speechStartS = 0, lastSpeechEndS = 0, lastInterimS = -Infinity, utt = 0, awaitingUtteranceEnd = null;
    let idleTimer = null;
    const send = (obj, delay = processingDelayMs) => {
      const fire = () => { if (ws.readyState === ws.OPEN) { conn.sent_types.push(obj.type); ws.send(JSON.stringify(obj)); } };
      delay > 0 ? setTimeout(fire, delay) : fire();
    };
    const meta = () => ({ request_id: requestId, sha256: sha.copy().digest('hex'), created: new Date().toISOString(), duration: cursorS, channels });
    const results = ({ final, speechFinal = false, start, duration, text, fromFinalize = false }) => ({
      type: 'Results', channel_index: [0, 1], duration, start, is_final: final, speech_final: speechFinal,
      channel: { alternatives: [{ transcript: text, confidence: 0.0, words: [] }] },
      metadata: { request_id: requestId, model_info: { name: 'mock', version: 'mock', arch: 'mock' }, model_uuid: 'mock' },
      ...(fromFinalize ? { from_finalize: true } : {}),
    });
    const armIdle = () => {
      clearTimeout(idleTimer);
      idleTimer = setTimeout(() => {
        // ASSUMED: Deepgram docs name the error (NET-0001) but not the numeric close code. 1011 is a guess.
        conn.closed = { code: 1011, reason: 'NET-0001 (mock; close code assumed)' };
        ws.close(1011, 'NET-0001');
      }, idleTimeoutMs);
    };
    armIdle();

    const flushFinal = ({ fromFinalize = false, speechFinal = true } = {}) => {
      if (!inSpeech) { if (fromFinalize) send(results({ final: true, start: cursorS, duration: 0, text: '', fromFinalize: true })); return; }
      inSpeech = false; utt++;
      const dur = Math.max(0.01, lastSpeechEndS - speechStartS);
      send(results({ final: true, speechFinal, start: speechStartS, duration: dur, text: `[MOCK] simulated utterance ${utt}`, fromFinalize }));
      if (utteranceEndMs) awaitingUtteranceEnd = { lastWordEnd: lastSpeechEndS };
    };

    ws.on('message', (data, isBinary) => {
      armIdle();
      if (isBinary) {
        if (data.length === 0) {
          // Docs warn empty frames cause unexpected closure; ASSUMED close code.
          conn.empty_frames++; conn.closed = { code: 1011, reason: 'empty frame (mock; code assumed)' }; return ws.close(1011, 'DATA-0000');
        }
        conn.binary_frames++; conn.binary_bytes += data.length; sha.update(data);
        const startS = cursorS; cursorS += data.length / bps;
        // trivial energy gate over int16 samples
        let acc = 0; const n = Math.floor(data.length / 2);
        for (let i = 0; i < n; i++) { const s = data.readInt16LE(i * 2); acc += s * s; }
        const rms = n ? Math.sqrt(acc / n) : 0;
        if (rms > speechRmsThreshold) {
          if (!inSpeech) { inSpeech = true; speechStartS = startS; awaitingUtteranceEnd = null; if (wantVad) send({ type: 'SpeechStarted', channel: [0, 1], timestamp: startS }); }
          lastSpeechEndS = cursorS;
          if (wantInterim && (cursorS - lastInterimS) * 1000 >= interimEveryMs) {
            lastInterimS = cursorS;
            send(results({ final: false, start: speechStartS, duration: cursorS - speechStartS, text: `[MOCK] interim ${Math.round((cursorS - speechStartS) * 1000)}ms` }));
          }
        } else {
          if (inSpeech && (cursorS - lastSpeechEndS) * 1000 >= endpointingMs) flushFinal();
          if (awaitingUtteranceEnd && (cursorS - awaitingUtteranceEnd.lastWordEnd) * 1000 >= utteranceEndMs) {
            send({ type: 'UtteranceEnd', channel: [0, 1], last_word_end: awaitingUtteranceEnd.lastWordEnd }); awaitingUtteranceEnd = null;
          }
        }
        return;
      }
      // Text frame => control message (JSON). Docs: KeepAlive MUST be a text frame.
      let msg;
      try { msg = JSON.parse(data.toString('utf8')); } catch { msg = null; }
      conn.text_messages.push(msg?.type ?? '<unparseable>');
      switch (msg?.type) {
        case 'KeepAlive': break; // no response, per docs
        case 'Finalize': flushFinal({ fromFinalize: true, speechFinal: false }); break;
        case 'CloseStream':
          flushFinal();
          send({ type: 'Metadata', transaction_key: 'deprecated', ...meta() }, processingDelayMs);
          setTimeout(() => { conn.closed = { code: 1000, reason: 'CloseStream' }; ws.close(1000, 'CloseStream'); }, processingDelayMs * 2 + 5);
          break;
        default:
          send({ type: 'Error', variant: 'SchemaError', description: 'could not parse client message', message: data.toString('utf8').slice(0, 200) }, 0);
      }
    });
    ws.on('close', () => { clearTimeout(idleTimer); conn.closed ??= { code: null, reason: 'client closed' }; });
  });

  return {
    port, url: `ws://${host}:${port}`, log,
    stop: () => new Promise((resolve) => { for (const c of wss.clients) c.terminate(); wss.close(() => resolve()); }),
  };
}
