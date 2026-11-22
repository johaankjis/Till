// Offline probe runner: mock server + instrumented client + SDK wire check.
// Everything here is MOCK/offline. Output is explicitly labelled and never claims Deepgram performance.
import { mkdirSync, writeFileSync } from 'node:fs';
import { startMockDeepgram } from './mock-server.mjs';
import { streamClip } from './stream-client.mjs';
import { sdkWireCheck } from './sdk-wire.mjs';
import { simulatedCandidateManifest, validateManifest } from './manifest.mjs';
import { synthesizeClip } from './synth-audio.mjs';

const paceFactor = Number(process.argv.find((a) => a.startsWith('--pace='))?.split('=')[1] ?? 1);
const manifest = simulatedCandidateManifest(20);
const problems = validateManifest(manifest);
if (problems.length) throw new Error(problems.join('; '));
const clip = synthesizeClip();
const server = await startMockDeepgram();
try {
  const extra = { interim_results: 'true', vad_events: 'true', utterance_end_ms: '1000', endpointing: '300' };
  const raw = await streamClip({ baseWsUrl: server.url, service: 'mock-server', token: 'mock-not-a-real-key', manifest, pcm: clip.pcm, paceFactor, groundTruth: clip.groundTruth, extra });
  const sdk = await sdkWireCheck({ baseUrl: server.url, pcm: clip.pcm, frameBytes: manifest.frame_bytes, query: { model: 'nova-3', language: 'en-US', encoding: 'linear16', sample_rate: 16000, channels: 1, interim_results: 'true', endpointing: 300 } });
  const out = {
    LABEL: 'MOCK/OFFLINE RUN — NOT DEEPGRAM PERFORMANCE',
    generated_utc: new Date().toISOString(),
    node: process.version,
    manifest, ground_truth: clip.groundTruth,
    raw_client: { report: raw.report, close: raw.close, sent: raw.sent, url_params: raw.url_params, event_order: raw.events.map((e) => e.type) },
    sdk_wire_check: { sdk: '@deepgram/sdk@5.20.0', ...sdk, server_saw: server.log.handshakes.at(-1) },
  };
  mkdirSync(new URL('../out/', import.meta.url), { recursive: true });
  writeFileSync(new URL('../out/offline-report.json', import.meta.url), JSON.stringify(out, null, 2));
  console.log(JSON.stringify(out, null, 2));
} finally { await server.stop(); }
