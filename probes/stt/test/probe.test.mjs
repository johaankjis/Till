import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import WebSocket from 'ws';
import {
  makeManifest, validateManifest, simulatedCandidateManifest, docClaimManifest, deepgramQueryFor, bytesPerSecond,
  audioSecondsForBytes, assertNoSilentResample,
} from '../src/manifest.mjs';
import { synthesizeClip, frames, wrapWav } from '../src/synth-audio.mjs';
import { SessionTimer } from '../src/timing.mjs';
import { startMockDeepgram } from '../src/mock-server.mjs';
import { streamClip, redact, buildListenUrl } from '../src/stream-client.mjs';
import { sdkWireCheck } from '../src/sdk-wire.mjs';

let server;
before(async () => { server = await startMockDeepgram({ idleTimeoutMs: 400 }); });
after(async () => { await server.stop(); });
const TOKEN = 'mock-not-a-real-key';

// ---------- manifest ----------
test('candidate manifest is valid; frame arithmetic is exact (20 ms @16k/mono/s16 = 640 bytes)', () => {
  const m = simulatedCandidateManifest(20);
  assert.deepEqual(validateManifest(m), []);
  assert.equal(bytesPerSecond(m), 32000);
  assert.equal(m.frame_bytes, 640);
  assert.equal(audioSecondsForBytes(m, 64000), 2);
  assert.equal(m.status, 'candidate');
  assert.equal(m.provenance.kind, 'simulated');
});
test('unknown facts stay unknown: default manifest has null format and cannot be streamed', () => {
  const m = makeManifest();
  assert.equal(m.sample_rate_hz, null); assert.equal(m.frame_bytes, null); assert.equal(m.status, 'unknown');
  assert.equal(bytesPerSecond(m), null); assert.equal(audioSecondsForBytes(m, 100), null);
  assert.throws(() => deepgramQueryFor(m), /unknown/);
  assert.throws(() => new SessionTimer({ bytesPerSecond: bytesPerSecond(m), service: 'mock-server' }), /unknown/);
});
test('doc-claim manifest keeps frame size unknown and is not verified', () => {
  const m = docClaimManifest();
  assert.deepEqual(validateManifest(m), []);
  assert.equal(m.frame_bytes, null); assert.equal(m.frame_duration_ms, null); assert.equal(m.provenance.kind, 'doc-claim'); assert.notEqual(m.status, 'verified');
});
test('integrated Even audit maps to an STT candidate without inventing hardware cadence', async () => {
  const audit = JSON.parse(readFileSync(new URL('../../../g2-app/audio-handoff-manifest.json', import.meta.url), 'utf8'));
  const a = audit.audio_contract;
  const manifest = makeManifest({
    encoding: a.encoding.value, container: 'none', byte_order: 'little',
    sample_rate_hz: a.sample_rate_hz.value, channels: a.channels.value, sample_width_bits: a.sample_width_bits.value,
    frame_duration_ms: null, frame_bytes: null, status: 'candidate',
    provenance: { kind: 'doc-claim', source: 'g2-app/audio-handoff-manifest.json', evidence: 'Official template/package audit; no device capture' },
  });
  assert.equal(a.frame_shape.real_g2_hardware.frame_duration_ms, 'unknown');
  assert.deepEqual(validateManifest(manifest), []);
  assert.equal(deepgramQueryFor(manifest).encoding, 'linear16');
  assert.equal(deepgramQueryFor(manifest).sample_rate, '16000');
  assert.equal(deepgramQueryFor(manifest).channels, '1');
  assert.notEqual(manifest.status, 'verified');
  await assert.rejects(streamClip({ baseWsUrl: 'ws://127.0.0.1:1', service: 'mock-server', token: TOKEN, manifest, pcm: Buffer.alloc(3200) }), /frame_duration_ms/);
});
test('documented simulator-sized frames work against the mock, without claiming simulator capture', async () => {
  const audit = JSON.parse(readFileSync(new URL('../../../g2-app/audio-handoff-manifest.json', import.meta.url), 'utf8'));
  const spec = audit.audio_contract.frame_shape.simulator_documented;
  const manifest = simulatedCandidateManifest(spec.frame_duration_ms);
  assert.equal(manifest.frame_bytes, spec.frame_bytes);
  const clip = synthesizeClip({ leadSilenceMs: 100, burstMs: 400, trailSilenceMs: 500 });
  const result = await streamClip({ baseWsUrl: server.url, service: 'mock-server', token: TOKEN, manifest, pcm: clip.pcm, paceFactor: 1, extra: { interim_results: 'true', endpointing: '200' } });
  assert.equal(result.sent.frames, 10);
  assert.equal(result.sent.bytes, 32000);
  assert.equal(result.report.valid_as_deepgram_performance, false);
  assert.equal(manifest.provenance.kind, 'simulated');
});
test('simulated or doc-claim audio can never be marked verified; verified needs device evidence', () => {
  const sim = { ...simulatedCandidateManifest(), status: 'verified' };
  assert.match(validateManifest(sim).join(), /verified/);
  const doc = { ...docClaimManifest(), status: 'verified' };
  assert.match(validateManifest(doc).join(), /requires provenance.kind/);
  const dev = makeManifest({ ...docClaimManifest(), status: 'verified', provenance: { kind: 'g2-device-glasses-mic', evidence: 'capture-2026-xx.raw', verified_by: 'assignment-A' } });
  assert.deepEqual(validateManifest(dev), []);
  const noEvidence = makeManifest({ ...docClaimManifest(), status: 'verified', provenance: { kind: 'g2-device-glasses-mic' } });
  assert.match(validateManifest(noEvidence).join(), /evidence/);
});
test('inconsistent frame bytes are rejected', () => {
  const m = { ...simulatedCandidateManifest(20), frame_bytes: 641 };
  assert.match(validateManifest(m).join(), /frame_bytes/);
});
test('Deepgram query: raw PCM sets encoding+sample_rate+channels; containerized omits them; no key in query', () => {
  const q = deepgramQueryFor(simulatedCandidateManifest(), { extra: { interim_results: true } });
  assert.deepEqual(q, { model: 'nova-3', language: 'en-US', encoding: 'linear16', sample_rate: '16000', channels: '1', interim_results: 'true' });
  const wavM = makeManifest({ ...simulatedCandidateManifest(), container: 'wav', encoding: 'pcm_s16le' });
  const qw = deepgramQueryFor(wavM);
  assert.equal(qw.encoding, undefined); assert.equal(qw.sample_rate, undefined);
  assert.ok(!/key|token/i.test(buildListenUrl('ws://h', simulatedCandidateManifest()).search));
});
test('no silent resampling or conversion', () => {
  const m = simulatedCandidateManifest();
  assert.doesNotThrow(() => assertNoSilentResample(m, 16000));
  assert.throws(() => assertNoSilentResample(m, 48000), /no declared conversion/);
  assert.throws(() => assertNoSilentResample(makeManifest(), 16000), /unknown/);
  const conv = makeManifest({ ...simulatedCandidateManifest(), conversion: { applied: true, steps: ['resample 48000->16000'] } });
  assert.throws(() => deepgramQueryFor(conv), /conversion/);
  assert.match(validateManifest({ ...m, conversion: { applied: true, steps: [] } }).join(), /declared steps/);
});
test('unmappable encodings are not guessed (big-endian, mulaw)', () => {
  const be = makeManifest({ ...simulatedCandidateManifest(), byte_order: 'big' });
  assert.throws(() => deepgramQueryFor(be), /no verified Deepgram raw-encoding mapping/);
});

// ---------- synthetic audio ----------
test('synthetic clip is deterministic, s16le, correct length, non-empty frames only', () => {
  const a = synthesizeClip(), b = synthesizeClip();
  assert.ok(a.pcm.equals(b.pcm));
  assert.equal(a.pcm.length, 16000 * 2 * 3.2);
  assert.equal(a.groundTruth.total_ms, 3200);
  const fs = [...frames(a.pcm, 640)];
  assert.equal(fs.length, 160); assert.ok(fs.every((f) => f.length === 640));
  assert.equal([...frames(Buffer.alloc(700), 640)].map((f) => f.length).join(), '640,60');
  assert.throws(() => [...frames(a.pcm, 0)], /positive/);
  const w = wrapWav(a.pcm.subarray(0, 640), { sampleRate: 16000 });
  assert.equal(w.toString('ascii', 0, 4), 'RIFF'); assert.equal(w.readUInt32LE(24), 16000); assert.equal(w.length, 44 + 640);
});

// ---------- timing instrumentation (injected clock: no service involved) ----------
test('SessionTimer arithmetic with an injected clock', () => {
  let t = 1000; const now = () => t;
  const st = new SessionTimer({ bytesPerSecond: 32000, service: 'mock-server', now, groundTruth: { speech_start_ms: 500, speech_end_ms: 1700 } });
  st.markConnectStart(); t += 10; st.markOpen();
  st.onAudioSent(640); // t0 = 1010
  t += 20; st.onAudioSent(640);
  assert.equal(st.m.audio_sent_s, 0.04);
  t += 100; // wall 120ms; audio sent 40ms => interim covering up to 0.02s
  st.onMessage({ type: 'Results', is_final: false, start: 0, duration: 0.02 });
  assert.equal(st.m.interim_lags_ms[0], 20);
  st.onMessage({ type: 'Results', is_final: true, speech_final: true, start: 0, duration: 0.03 });
  const r = st.report();
  assert.equal(r.handshake_ms, 10); assert.equal(r.first_interim_wall_ms, 120); assert.equal(r.first_final_wall_ms, 120);
  assert.equal(r.valid_as_deepgram_performance, false); assert.match(r.WARNING, /MOCK/);
  assert.throws(() => st.onAudioSent(0), /empty frame/);
  assert.throws(() => new SessionTimer({ bytesPerSecond: 1, service: 'other' }), /service/);
});
test('only a real-time-paced run against service=deepgram can be valid_as_deepgram_performance', () => {
  const mk = (service, paceFactor) => {
    const timer = new SessionTimer({ bytesPerSecond: 32000, service, paceFactor });
    assert.equal(timer.report().valid_as_deepgram_performance, false, 'empty run cannot qualify');
    timer.onAudioSent(640);
    timer.onMessage({ type: 'Results', is_final: true, start: 0, duration: 0.02 });
    const eligible = timer.report().valid_as_deepgram_performance;
    timer.onMessage({ type: 'Error', variant: 'test', description: 'simulated failure' });
    assert.equal(timer.report().valid_as_deepgram_performance, false, 'failed run cannot qualify');
    return eligible;
  };
  assert.equal(mk('deepgram', 1), true); assert.equal(mk('deepgram', 10), false); assert.equal(mk('mock-server', 1), false);
});

test('extra query parameters cannot override manifest format, including containerized inputs', () => {
  for (const manifest of [simulatedCandidateManifest(), makeManifest({ ...simulatedCandidateManifest(), container: 'wav' })]) {
    for (const [key, value] of Object.entries({ encoding: 'mulaw', sample_rate: '48000', channels: '2' })) {
      assert.throws(() => deepgramQueryFor(manifest, { extra: { [key]: value } }), /must come from the manifest/);
    }
  }
});

test('float PCM is not guessed to be Deepgram linear32', () => {
  const manifest = makeManifest({ ...simulatedCandidateManifest(), encoding: 'pcm_f32le', sample_width_bits: 32, frame_bytes: 1280 });
  assert.throws(() => deepgramQueryFor(manifest), /no verified Deepgram raw-encoding mapping/);
});

test('streaming rejects unknown cadence, invalid pacing, containers and unaligned PCM before connecting', async () => {
  const args = { baseWsUrl: 'ws://127.0.0.1:1', service: 'mock-server', token: TOKEN, manifest: simulatedCandidateManifest(), pcm: Buffer.alloc(640) };
  await assert.rejects(streamClip({ ...args, manifest: { ...args.manifest, frame_duration_ms: null } }), /frame_duration_ms/);
  await assert.rejects(streamClip({ ...args, manifest: { ...args.manifest, container: 'wav' } }), /raw pcm_s16le only/);
  await assert.rejects(streamClip({ ...args, pcm: Buffer.alloc(1) }), /sample-aligned/);
  for (const paceFactor of [0, -1, NaN, Infinity]) await assert.rejects(streamClip({ ...args, paceFactor }), /finite and positive/);
});

// ---------- mock protocol ----------
test('handshake rules: missing auth -> 401 with dg-error; encoding without sample_rate -> 400', async () => {
  const tryConnect = (path, headers) => new Promise((resolve) => {
    const ws = new WebSocket(`${server.url}${path}`, { headers });
    ws.once('unexpected-response', (_q, res) => resolve({ status: res.statusCode, dgError: res.headers['dg-error'], hasReqId: !!res.headers['dg-request-id'] }));
    ws.once('open', () => { ws.terminate(); resolve({ status: 101 }); });
    ws.once('error', () => {});
  });
  const noAuth = await tryConnect('/v1/listen?encoding=linear16&sample_rate=16000', {});
  assert.equal(noAuth.status, 401); assert.match(noAuth.dgError, /AUTH/); assert.ok(noAuth.hasReqId);
  const half = await tryConnect('/v1/listen?encoding=linear16', { Authorization: `Token ${TOKEN}` });
  assert.equal(half.status, 400);
  const ok = await tryConnect('/v1/listen?encoding=linear16&sample_rate=16000', { Authorization: `Token ${TOKEN}` });
  assert.equal(ok.status, 101);
  const containerized = await tryConnect('/v1/listen', { Authorization: `Token ${TOKEN}` });
  assert.equal(containerized.status, 101);
});

test('end to end against MOCK: interim -> final -> UtteranceEnd -> Metadata -> close 1000; instrumentation consistent', async () => {
  const clip = synthesizeClip(); const manifest = simulatedCandidateManifest(20);
  const res = await streamClip({ baseWsUrl: server.url, service: 'mock-server', token: TOKEN, manifest, pcm: clip.pcm, paceFactor: 20, groundTruth: clip.groundTruth, extra: { interim_results: 'true', vad_events: 'true', utterance_end_ms: '1000', endpointing: '300' } });
  const r = res.report;
  assert.equal(res.sent.frames, 160); assert.equal(res.sent.audio_s, 3.2);
  assert.equal(r.audio.total_s, 3.2); assert.equal(r.audio.start_wall_ms, 0);
  assert.ok(r.first_interim_wall_ms !== null && r.first_final_wall_ms !== null);
  assert.ok(r.first_interim_wall_ms <= r.first_final_wall_ms);
  assert.ok(r.first_interim_audio_sent_s > 0.5, 'first interim must come after speech start (0.5 s)');
  assert.ok(r.first_final_audio_sent_s > 1.7, 'first final must come after speech end (1.7 s)');
  const order = res.events.map((e) => e.type);
  assert.ok(order.indexOf('SpeechStarted') < order.indexOf('Results'));
  assert.ok(order.includes('UtteranceEnd')); assert.equal(order.at(-1), 'Metadata');
  assert.deepEqual(res.close.code, 1000);
  assert.equal(r.valid_as_deepgram_performance, false); assert.match(r.WARNING, /not Deepgram performance/);
  assert.equal(r.transcript_lag_ms.comparable_across_runs, false);
  assert.ok(res.transcript.every((t) => t.text.startsWith('[MOCK]')));
  assert.equal(r.relative_to_ground_truth.first_final_wall_ms_after_speech_end, null, 'wall-based value withheld when not real-time paced');
  const hs = server.log.handshakes.at(-1);
  assert.equal(hs.auth_scheme, 'Token'); assert.equal(hs.query.encoding, 'linear16'); assert.equal(hs.query.sample_rate, '16000'); assert.equal(hs.query.channels, '1');
});

test('real-time paced MOCK run: wall time tracks audio time (instrumentation sanity, not performance)', async () => {
  const clip = synthesizeClip({ leadSilenceMs: 100, burstMs: 400, trailSilenceMs: 500 });
  const res = await streamClip({ baseWsUrl: server.url, service: 'mock-server', token: TOKEN, manifest: simulatedCandidateManifest(20), pcm: clip.pcm, paceFactor: 1, groundTruth: clip.groundTruth, extra: { interim_results: 'true', endpointing: '200' } });
  const r = res.report;
  assert.ok(Math.abs(r.audio.end_wall_ms - (r.audio.total_s * 1000 - 20)) < 80, `sender drifted: end=${r.audio.end_wall_ms}`); // last frame is sent 20ms before audio end
  assert.ok(r.pacing_drift_ms_max < 40, `pacing drift ${r.pacing_drift_ms_max}`);
  assert.ok(r.relative_to_ground_truth.first_final_wall_ms_after_speech_end !== null);
  assert.equal(r.valid_as_deepgram_performance, false);
});

test('Finalize returns from_finalize Results; KeepAlive is a text frame with no reply; unknown control message -> Error SchemaError', async () => {
  const clip = synthesizeClip({ leadSilenceMs: 50, burstMs: 400, trailSilenceMs: 0 });
  const got = [];
  const ws = new WebSocket(`${server.url}/v1/listen?encoding=linear16&sample_rate=16000&channels=1`, { headers: { Authorization: `Token ${TOKEN}` } });
  ws.on('message', (d, bin) => { if (!bin) got.push(JSON.parse(d.toString())); });
  await new Promise((r) => ws.once('open', r));
  for (const f of frames(clip.pcm, 640)) ws.send(f, { binary: true });
  ws.send(JSON.stringify({ type: 'KeepAlive' }));
  ws.send(JSON.stringify({ type: 'Finalize' }));
  ws.send(JSON.stringify({ type: 'Bogus' }));
  await new Promise((r) => setTimeout(r, 200));
  const fin = got.find((m) => m.from_finalize);
  assert.ok(fin && fin.is_final === true);
  assert.ok(!got.some((m) => m.type === 'KeepAlive'));
  const err = got.find((m) => m.type === 'Error'); assert.equal(err.variant, 'SchemaError');
  ws.terminate();
});

test('idle connection closes with NET-0001 after the (shortened) idle window; KeepAlive prevents it', async () => {
  const open = () => new Promise((resolve) => { const ws = new WebSocket(`${server.url}/v1/listen?encoding=linear16&sample_rate=16000`, { headers: { Authorization: `Token ${TOKEN}` } }); ws.once('open', () => resolve(ws)); });
  const a = await open();
  const closeA = await new Promise((r) => a.once('close', (c, reason) => r({ c, reason: reason.toString() })));
  assert.equal(closeA.reason, 'NET-0001');
  const b = await open(); let closedB = false; b.once('close', () => { closedB = true; });
  const ka = setInterval(() => b.send(JSON.stringify({ type: 'KeepAlive' })), 150);
  await new Promise((r) => setTimeout(r, 1000)); clearInterval(ka);
  assert.equal(closedB, false, 'KeepAlive every 150ms should hold a 400ms idle window open');
  b.terminate();
});

test('empty binary frame is refused by the mock as the docs warn (and the timer refuses to account for one)', async () => {
  const ws = new WebSocket(`${server.url}/v1/listen?encoding=linear16&sample_rate=16000`, { headers: { Authorization: `Token ${TOKEN}` } });
  await new Promise((r) => ws.once('open', r));
  ws.send(Buffer.alloc(0), { binary: true });
  const c = await new Promise((r) => ws.once('close', (code) => r(code)));
  assert.equal(c, 1011);
  assert.ok(server.log.connections.some((x) => x.empty_frames === 1));
});

// ---------- SDK wire check (source: @deepgram/sdk 5.20.0 against the local mock) ----------
test('official @deepgram/sdk@5.20.0 speaks the expected wire protocol to the mock', async () => {
  const clip = synthesizeClip();
  const before = server.log.connections.length;
  const out = await sdkWireCheck({ baseUrl: server.url, pcm: clip.pcm, frameBytes: 640, query: { model: 'nova-3', language: 'en-US', encoding: 'linear16', sample_rate: 16000, channels: 1, interim_results: 'true', endpointing: 300 } });
  const hs = server.log.handshakes.find((h) => h.query.endpointing === '300' && h.auth_scheme === 'Token');
  assert.ok(hs, 'SDK handshake not seen');
  assert.deepEqual({ e: hs.query.encoding, s: hs.query.sample_rate, c: hs.query.channels, i: hs.query.interim_results }, { e: 'linear16', s: '16000', c: '1', i: 'true' });
  const conn = server.log.connections[before];
  assert.equal(conn.binary_frames, 160); assert.equal(conn.binary_bytes, clip.pcm.length);
  assert.deepEqual(conn.text_messages, ['KeepAlive', 'Finalize', 'CloseStream']);
  assert.ok(out.types.some((t) => t === 'Results:interim')); assert.ok(out.types.includes('Metadata')); assert.deepEqual(out.errors, []);
});

// ---------- Results schema (required fields per AsyncAPI ListenV1_ListenV1Results / Metadata) ----------
test('mock messages carry the AsyncAPI-required fields', async () => {
  const msgs = [];
  const ws = new WebSocket(`${server.url}/v1/listen?encoding=linear16&sample_rate=16000&interim_results=true&utterance_end_ms=500&vad_events=true`, { headers: { Authorization: `Token ${TOKEN}` } });
  ws.on('message', (d, bin) => { if (!bin) msgs.push(JSON.parse(d.toString())); });
  await new Promise((r) => ws.once('open', r));
  for (const f of frames(synthesizeClip({ leadSilenceMs: 50, burstMs: 400, trailSilenceMs: 800 }).pcm, 640)) ws.send(f, { binary: true });
  ws.send(JSON.stringify({ type: 'CloseStream' }));
  await new Promise((r) => ws.once('close', r));
  const req = { Results: ['type', 'channel_index', 'duration', 'start', 'channel', 'metadata'], Metadata: ['type', 'transaction_key', 'request_id', 'sha256', 'created', 'duration', 'channels'], UtteranceEnd: ['type', 'channel', 'last_word_end'], SpeechStarted: ['type', 'channel', 'timestamp'] };
  const seen = new Set();
  for (const m of msgs) { seen.add(m.type); for (const k of req[m.type]) assert.ok(k in m, `${m.type} missing ${k}`); }
  assert.deepEqual([...seen].sort(), ['Metadata', 'Results', 'SpeechStarted', 'UtteranceEnd']);
});

// ---------- hygiene ----------
test('redact() strips Authorization tokens and api keys', () => {
  assert.ok(!redact({ Authorization: 'Token abc123SECRET' }).includes('abc123SECRET'));
  assert.ok(!redact('apiKey=abc123SECRET').includes('abc123SECRET'));
});
test('live runner is blocked by default: exit 2, no network, no env access', () => {
  const r = spawnSync(process.execPath, ['src/run-live.mjs'], { cwd: new URL('..', import.meta.url), encoding: 'utf8', env: { PATH: process.env.PATH } });
  assert.equal(r.status, 2); const j = JSON.parse(r.stdout); assert.equal(j.status, 'BLOCKED'); assert.match(j.reason, /no credential was read/);
  const src = readFileSync(new URL('../src/run-live.mjs', import.meta.url), 'utf8');
  const before = src.split("if (!flag('--confirm-live-authorized'))")[1].split('process.exit(2);')[0];
  assert.ok(!before.includes('process.env'), 'env must not be touched in the dry-run branch');
});
test('no credential-shaped strings in committed sources/fixtures', () => {
  const walk = (d) => readdirSync(d).flatMap((n) => (n === 'node_modules' || n === 'out' ? [] : (statSync(`${d}/${n}`).isDirectory() ? walk(`${d}/${n}`) : [`${d}/${n}`])));
  const root = new URL('..', import.meta.url).pathname.replace(/\/$/, '');
  for (const f of walk(root).filter((p) => /\.(mjs|json|md)$/.test(p) && !p.endsWith('package-lock.json'))) {
    const s = readFileSync(f, 'utf8');
    assert.ok(!/\b[0-9a-f]{40}\b/.test(s.replace(/c8268b2460356904c1e17ceeb36ca3b7a29e5c59|ce3fb97b6d49b9c3968e78e90963ba16160e6a0d/g, '')), `40-hex string in ${f}`);
    assert.ok(!/(Token|Bearer) [A-Za-z0-9]{20,}/.test(s), `bearer-like string in ${f}`);
  }
});
