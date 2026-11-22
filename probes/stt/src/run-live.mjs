// LIVE Deepgram probe — BLOCKED BY DEFAULT and NEVER RUN BY THE AUTHOR OF THIS PROBE.
//
// It needs (1) an authorized Deepgram API key supplied by the operator in their own shell, and
// (2) a real speech recording as raw PCM plus a manifest describing exactly that file.
// Default behaviour is a dry run that prints what is required and exits 2 WITHOUT reading any environment variable.
//
//   node src/run-live.mjs                                   # dry run: prints blockers, exit 2
//   DEEPGRAM_API_KEY=... node src/run-live.mjs --confirm-live-authorized \
//        --pcm path/to/speech.raw --manifest path/to/manifest.json [--pace=1]
//
// Results are labelled service="deepgram" only when --pace=1 (real-time pacing); otherwise they are flagged invalid.
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { validateManifest } from './manifest.mjs';
import { streamClip } from './stream-client.mjs';

const args = process.argv.slice(2);
const flag = (n) => args.includes(n);
const val = (n) => args.find((a) => a.startsWith(`${n}=`))?.split('=')[1] ?? (args.includes(n) ? args[args.indexOf(n) + 1] : undefined);

if (!flag('--confirm-live-authorized')) {
  console.log(JSON.stringify({
    status: 'BLOCKED',
    reason: 'live Deepgram step not authorized in this run; no credential was read and no network request was made',
    needs: [
      'DEEPGRAM_API_KEY from an authorized account (operator-supplied in the shell; never committed)',
      '--pcm: a real speech recording of raw PCM bytes (not the synthetic tones)',
      '--manifest: JSON manifest describing exactly that file (status candidate|verified; frame_bytes/frame_duration_ms set)',
      'the manifest format must match what the G2 path really delivers once Assignment A verifies it; otherwise results say nothing about the G2 pipeline',
    ],
  }, null, 2));
  process.exit(2);
}

// ---- everything below runs only with explicit operator confirmation ----
const pcmPath = val('--pcm'), manifestPath = val('--manifest');
if (!pcmPath || !manifestPath) { console.error('--pcm and --manifest are required'); process.exit(2); }
const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));
const problems = validateManifest(manifest);
if (problems.length) { console.error(`invalid manifest: ${problems.join('; ')}`); process.exit(2); }
const token = process.env.DEEPGRAM_API_KEY; // read lazily, only here
if (!token) { console.error('DEEPGRAM_API_KEY not set'); process.exit(2); }
const paceFactor = Number(val('--pace') ?? 1);
const res = await streamClip({
  baseWsUrl: 'wss://api.deepgram.com', service: 'deepgram', token, manifest, pcm: readFileSync(pcmPath), paceFactor,
  extra: { interim_results: 'true', vad_events: 'true', utterance_end_ms: '1000', endpointing: '300', smart_format: 'true' },
});
mkdirSync(new URL('../out/', import.meta.url), { recursive: true });
// Transcript text is customer-adjacent content: not written to the report unless the operator opts in.
const report = { generated_utc: new Date().toISOString(), manifest, report: res.report, close: res.close, sent: res.sent, url_params: res.url_params };
writeFileSync(new URL('../out/live-report.json', import.meta.url), JSON.stringify(report, null, 2));
console.log(JSON.stringify(report, null, 2));
