# probes/stt — Deepgram streaming probe (nonproduction)

Milestone 1, Assignment B. Standalone Node probe; **not** part of the Till app and not the production voice pipeline.
Read [FINDINGS.md](FINDINGS.md) first: it holds every sourced finding, the format requirements, blockers and the manual checklist.

## What is here

| Path | Purpose |
|---|---|
| `src/manifest.mjs` | Audio handoff manifest, validation, Deepgram query mapping, no-silent-resample guard |
| `src/synth-audio.mjs` | Deterministic **simulated** audio (tones, not speech) + framing helpers |
| `src/timing.mjs` | `SessionTimer`: audio start/end, first interim/final, transcript lag, wall vs audio time |
| `src/mock-server.mjs` | Local **mock** of the Deepgram `/v1/listen` protocol (not Deepgram) |
| `src/stream-client.mjs` | Instrumented raw-WebSocket client (`ws`) |
| `src/sdk-wire.mjs` | Drives `@deepgram/sdk@5.20.0` against the mock to check its wire behavior |
| `src/run-offline.mjs` | Offline end-to-end run → `out/offline-report.json` (ignored) |
| `src/run-live.mjs` | **Blocked by default.** Live run, needs operator-supplied key + real speech sample. Never executed by the probe author |
| `fixtures/*.manifest.json` | Unknown template, Even doc-claim manifest, simulated candidate manifest |
| `fixtures/offline-report.mock.json` | Sample MOCK report. Not Deepgram performance |
| `test/probe.test.mjs` | 27 offline tests after manager review and cross-probe follow-up |

## Run

```bash
npm ci                          # pinned: @deepgram/sdk 5.20.0, ws 8.23.0 (project-local, no global installs)
npm test                        # offline only: no credential, no external network
npm run probe:offline -- --pace=1
node src/run-live.mjs           # prints BLOCKED + requirements, exits 2, reads no environment variables
```

Node v24.22.2 / npm 11.19.1 were used. `package.json` allows Node >=20 but only 24.22.2 was exercised.

## Rules this probe enforces

- Unknown audio facts stay `null`; unknown manifests cannot be streamed.
- PCM 16 kHz/s16le/mono is a **candidate** taken from Even's *documentation*, never verified from a device here.
- No silent resampling; no phone/browser mic presented as G2 audio.
- Extra query parameters cannot override manifest encoding, sample rate or channels. Streaming is restricted to headerless `pcm_s16le` with known cadence and nonempty, aligned samples; other formats have no validated streaming path here.
- Mock timings validate instrumentation only and are labelled as such; performance eligibility also requires a real-time `service=deepgram` run with submitted audio, a final result and no reported service errors. This flag alone does not prove real speech quality or real G2 capture.
- No secrets in fixtures or logs (`redact()` + a repo-scan test). The mock uses the literal placeholder `mock-not-a-real-key`.

Two cross-probe tests read `../../g2-app/audio-handoff-manifest.json` from this integrated repository. A standalone copy of only this package no longer supplies those tests' external fixture; copy the G2 evidence manifest too or run from the full checkout. They validate candidate schema mapping/simulated frame sizing, not real capture.
