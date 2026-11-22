# STT probe findings (Milestone 1, Assignment B)

Scope: Deepgram streaming protocol/SDK validation, audio-handoff format manifest, timing instrumentation. Probe only: nothing here is the production voice pipeline.
Retrieval date for every source below: **2026-11-22** (UTC). Repo base commit: `c8268b2460356904c1e17ceeb36ca3b7a29e5c59`.

Status vocabulary: `source-inspected` (read in primary docs/package source), `offline/mock-tested` (exercised against the local mock in this directory), `live-tested` (real service, authorized credentials), `blocked`. (Environment facts about this sandbox are marked "locally executed".)
**Nothing in this file is `live-tested`.** No credential was read, no Deepgram request was made, no Even device/simulator was used.

## 1. Headline

1. The streaming protocol and the official JS SDK are consistent with what `docs/06-voice-pipeline.md` assumes: WebSocket `wss://api.deepgram.com/v1/listen`, binary audio frames, text JSON control frames. **Actual Deepgram transcription latency is `blocked`** (needs an authorized key and a real speech sample).
2. The instrumentation (audio start/end, first interim, first final, wall vs audio time) is implemented and checked **offline against a mock**. Mock timings validate the instrumentation only. They are not Deepgram performance, and the reports say so in a `WARNING` field and in `valid_as_deepgram_performance=false`.
3. Even's public docs *claim* G2 audio is PCM, 16 kHz, signed 16-bit little-endian, mono, with no stated chunk size. That is a **doc claim, not an observation**. The probe's simulated 16 kHz/s16le/mono clip is **candidate-only** and encodes no knowledge of the real G2 frame size. Assignment A owns the real G2 format.
4. Environment finding: `python3 -m venv` **fails here** (`ensurepip` missing, no pip). `docs/04-setup.md` said venv creation was untested; it is now tested and failing in this sandbox. A Python backend needs a working venv/pip first. I used Node for this probe for that reason (not because Node is the intended backend).

## 2. Findings table

| # | Finding | Source URL | Version / commit | Evidence method | Status |
|---|---|---|---|---|---|
| F1 | Endpoint `wss://api.deepgram.com/v1/listen`; auth by header `Authorization: Token <API key>`. The SDK builds `Authorization: Token …` (prefix constant `"Token "`). Browser WebSockets cannot set headers; irrelevant while the key stays on the backend, as `docs/02` requires. | https://developers.deepgram.com/reference/speech-to-text/listen-streaming.md ; https://developers.deepgram.com/docs/stt-troubleshooting-websocket-data-and-net-errors.md | AsyncAPI `listen.v1`; `@deepgram/sdk@5.20.0` `dist/esm/auth/HeaderAuthProvider.mjs`, `environments.mjs` | source-inspected + offline/mock-tested (SDK handshake seen by mock: scheme `Token`, path `/v1/listen`) | source-inspected, offline/mock-tested |
| F2 | Raw (headerless) audio **requires** both `encoding` and `sample_rate` in the query; containerized audio (WAV, Ogg, WebM…) must **omit** them. `channels` defaults to 1. | https://developers.deepgram.com/docs/determining-your-audio-format-for-live-streaming-audio.md ; https://developers.deepgram.com/docs/encoding.md ; https://developers.deepgram.com/docs/sample-rate.md | docs pages as served 2026-11-22 (no page version stamp) | source-inspected; probe maps manifest → query (`deepgramQueryFor`) and refuses unknown/unmappable formats | source-inspected, offline/mock-tested (mock *implements our reading*, it is not evidence about Deepgram behavior) |
| F3 | Raw `encoding` enum: `linear16, linear32, flac, alaw, mulaw, amr-nb, amr-wb, opus, ogg-opus, speex, g729`. `linear16` = 16-bit little-endian signed PCM. | https://developers.deepgram.com/docs/encoding.md ; AsyncAPI `ListenV1Encoding` | as above | source-inspected | source-inspected |
| F4 | Client→server: binary frames = audio; **text** JSON frames = control: `KeepAlive`, `Finalize`, `CloseStream`, `Configure`. Server answers `CloseStream` with `Metadata` then closes. `Finalize` flushes; reply may carry `from_finalize: true`. | https://developers.deepgram.com/docs/audio-keep-alive.md ; …/close-stream.md ; …/finalize.md ; AsyncAPI | as above | source-inspected; SDK sends these (`sendMedia/sendKeepAlive/sendFinalize/sendCloseStream`) and the mock saw them as binary/text exactly as expected | source-inspected, offline/mock-tested |
| F5 | `KeepAlive` every 3–5 s; no audio **and** no KeepAlive for 10 s ⇒ close with `NET-0001`. KeepAlive must be a *text* frame; binary may be mishandled. Empty (zero-byte) audio frames cause unexpected closure. Numeric close codes are **not documented** (mock assumes 1011; marked ASSUMED in code). | audio-keep-alive.md ; stt-troubleshooting-…errors.md | as above | source-inspected; mock reproduces the documented behaviors (shortened idle window in tests) | source-inspected, offline/mock-tested. Real close codes: unknown |
| F6 | Server→client: `Results` (`is_final`, `speech_final`, `start`, `duration`, `channel.alternatives[].transcript`, `from_finalize`), `Metadata`, `UtteranceEnd` (`last_word_end`; requires `interim_results=true` + `utterance_end_ms`), `SpeechStarted` (`vad_events=true`), `Error` (`variant`, `description`), `ConfigureSuccess/Failure`. Required-field lists verified against what the mock emits. | AsyncAPI `listen.v1`; utterance-end.md; interim-results.md | as above | source-inspected; schema-required-field check on mock output | source-inspected, offline/mock-tested |
| F7 | `endpointing` default is **10 ms** and drives `speech_final`; `interim_results` default false; `smart_format` default false. Implication for `docs/06` ("stop on 1.5 s backend-detected silence"): Deepgram's endpointing is a short-pause finalizer, not a 1.5 s push-to-talk end. Till's backend must own the 1.5 s decision and then send `Finalize`/`CloseStream`. Design implication only; not tested. | endpointing.md ; AsyncAPI query defaults | as above | source-inspected | source-inspected |
| F8 | Vendor latency guidance: measure **transcript lag = audio submitted − (result.start + result.duration) on interim results only** (finals are delayed by endpointing); don't use Deepgram's `start/duration` for ms-precise latency; use 20–100 ms send buffers; vendor "typical" total transcript latency 200–500 ms, ≤300 ms transcription. These are **vendor claims, unverified**, and not Till's measured numbers. Till's `<700 ms final` target remains unverified. | https://developers.deepgram.com/docs/measuring-streaming-latency.md | as above | source-inspected; method implemented in `src/timing.mjs` | source-inspected (method); **blocked** (actual latency) |
| F9 | JS SDK `@deepgram/sdk@5.20.0` (npm `latest`, published 2026-11-12; depends on `ws ^8.20.0`; Node ≥18). API: `new DeepgramClient({apiKey, baseUrl?}).listen.v1.connect({...})`, then `connect()`, `waitForOpen()`, `sendMedia(Uint8Array)`, `sendKeepAlive/Finalize/CloseStream({type})`, `close()`. **`connect()` wraps a `ReconnectingWebSocket` (default `maxRetries` 30)**; must call `conn.close()` or the Node process stays alive; reconnect resets Deepgram timestamps to 0 and drops audio produced meanwhile (vendor warning), so production must set `reconnectAttempts` deliberately. Observed offline: no reconnect after a normal server close 1000. | https://registry.npmjs.org/@deepgram/sdk/latest ; https://developers.deepgram.com/docs/live-streaming-audio.md ; …/recovering-from-connection-errors-and-timeouts-when-live-streaming-audio.md | `@deepgram/sdk@5.20.0`, lock hash in `package-lock.json` | source-inspected (`dist/esm/api/resources/listen/resources/v1/client/{Client,Socket}.mjs`); offline/mock-tested (`test/probe.test.mjs`, "official @deepgram/sdk…") | source-inspected, offline/mock-tested |
| F10 | Python SDK `deepgram-sdk` latest on PyPI is **7.19.0** (`requires_python >=3.10,<4.0`); docs use `deepgram.listen.v1.connect(...)` as a context manager with `send_media` / `start_listening`. **Not installed or run** (no pip/venv here; see F13). The backend is Python 3.11 per `docs/03`, so the manager must choose: Python SDK, or a raw `websockets` client following F4–F6. | https://pypi.org/pypi/deepgram-sdk/json ; https://developers.deepgram.com/docs/live-streaming-audio.md | `deepgram-sdk==7.19.0` (metadata only) | source-inspected (docs snippet + PyPI metadata) only | source-inspected; **Python path untested** |
| F11 | Even Hub docs: `bridge.audioControl(true, AudioInputSource.Glasses \| .Phone)`; audio arrives in `event.audioEvent.audioPcm` (`Uint8Array`); "**PCM 16 kHz, signed 16-bit little-endian, mono**" "on both sources"; overview says "4-mic array, single stream, 16 kHz PCM". Permissions `g2-microphone` / `phone-microphone`. **Chunk size, cadence, and any container are not stated.** Glasses source requires `createStartUpPageContainer` first. | https://hub.evenrealities.com/docs/build/device-apis ; https://hub.evenrealities.com/docs/get-started/overview | pages stamped "Last updated: 2026-08-29"; SDK `@evenrealities/even_hub_sdk` not inspected (Assignment A) | source-inspected (doc claim only) | source-inspected; **device/simulator observation: blocked/other assignment** |
| F12 | Containerized alternative: Deepgram reads the header (WAV/Ogg/WebM) when `encoding`/`sample_rate` are omitted; probe has `wrapWav()` only to show the request shape. Not tested against the service. | determining-your-audio-format… ; supported-audio-formats.md | as above | source-inspected; unit-tested header bytes only | source-inspected |
| F13 | Sandbox: Node v24.22.2 / npm 11.19.1 work (`npm install` of pinned deps succeeded). **`python3` 3.11.2 has no `ensurepip`: `python3 -m venv` fails, `python3 -m pip` absent.** | n/a (environment) | python 3.11.2 | executed locally | locally executed (environment fact about this sandbox; not an external service) |
| F14 | Privacy-relevant `mip_opt_out` defaults false. Manager follow-up directly read its program documentation: true excludes the request from model improvement; vendor says opted-out data is retained only to process it. The live runner currently does not set it; explicit policy configuration/account review remains necessary before real audio. | https://developers.deepgram.com/docs/the-deepgram-model-improvement-partnership-program.md ; AsyncAPI query list | public pages retrieved 2026-11-22 | direct source inspection; no service/account validation | source-inspected; live policy/account configuration pending |
| F15 | Flux STT (separate conversational model with `EndOfTurn`/`EagerEndOfTurn`) exists per the Deepgram docs index; supports raw `linear16/opus/…` per encoding.md. **Not evaluated** here: Nova-3 on `/v1/listen` is what `docs/06` and this probe target. | https://developers.deepgram.com/llms.txt ; encoding.md ; measuring-streaming-latency.md | n/a | source-inspected (index lines only) | unevaluated |

## 3. Audio format requirements for Deepgram (what Till must hand it)

Raw PCM route (recommended candidate because Even documents PCM):

| Field | Required value | Note |
|---|---|---|
| container | none (headerless) | otherwise omit `encoding` and `sample_rate` |
| `encoding` | `linear16` | = signed 16-bit **little-endian** PCM. Big-endian or other widths are **not** `linear16` and need explicit conversion |
| `sample_rate` | the **true** capture rate, as an integer query param | must equal the manifest. The docs say missing `encoding`/`sample_rate` on raw audio means Deepgram cannot decode it; behavior on a *wrong* rate is not documented, so the probe refuses to send when it differs from the manifest without a declared conversion |
| `channels` | 1 (default) | G2 doc says mono; verify |
| frame size | 20–100 ms recommended by Deepgram | at 16 kHz/s16/mono: 20 ms = 640 B, 40 ms = 1,280 B, 100 ms = 3,200 B. **G2's real chunk size is unknown**; never assume it matches |
| empty frames | never send | documented closure risk |
| silence | send audio or `KeepAlive` at least every 3–5 s | 10 s ⇒ `NET-0001` |

Fallback choices (none implemented, none needed until Assignment A reports the real format):

1. **Real G2 format differs** (other rate, 24-bit, stereo, Opus, mu-law): map to another `encoding` from F3 if Deepgram supports it natively (preferred, no DSP); otherwise declare an explicit conversion step in the manifest (`conversion.applied=true` with `steps`). The probe deliberately refuses to stream a manifest with a declared conversion, since implementing DSP is out of scope; resampling must never be silent.
2. **Buffered (non-streaming) Deepgram request**: `POST https://api.deepgram.com/v1/listen?...` with `Authorization: Token …` is shown in the docs' encoding example. It would allow whole-utterance upload after the seller's second tap, at the cost of the streaming interim display. Not tested.
3. **Phone microphone** (`AudioInputSource.Phone`) has the same documented format, but it is **not G2 mic audio**. If used as a fallback it must be labelled `g2-device-phone-mic`, never `g2-device-glasses-mic`; likewise a plain browser mic is `browser-mic`. The manifest validator enforces the label discipline.
4. **Whisper fallback** (`docs/03`): not researched in this assignment; no claims made. Needs its own verification (a WAV container or other supported input, buffering, and an explicit config switch per `docs/06`).

## 4. Manifest contract (`src/manifest.mjs`, examples in `fixtures/`)

Fields: `encoding`, `container`, `sample_rate_hz`, `channels`, `sample_width_bits`, `byte_order`, `frame_duration_ms`, `frame_bytes`, `frame_size_observed`, `conversion{applied,steps}`, `status` (`unknown|candidate|verified`), `provenance{kind,source,created_utc,evidence,verified_by,notes}`.

- Unknown facts stay `null`/`unknown` (`fixtures/unknown-template.manifest.json`); an unknown manifest cannot be turned into a query or a timer.
- `verified` requires device/simulator provenance, evidence, verifier, and all format fields known. `simulated` and `doc-claim` can never be `verified`.
- `frame_bytes` must equal rate × channels × width/8 × duration when all are known.
- `fixtures/even-doc-claim.manifest.json` = Even docs text, frame size unknown. `fixtures/simulated-candidate.manifest.json` = this probe's synthetic clip. Neither is an observation of the G2.

## 5. Timing instrumentation (`src/timing.mjs`)

Clock: monotonic `performance.now()`. `t0` = instant the first audio byte is sent.

| Quantity | Definition |
|---|---|
| audio start/end | `audio.start_wall_ms` (0) / `audio.end_wall_ms` (last byte sent), `audio.total_s` from bytes ÷ bytes-per-second of the manifest |
| first interim / first final | wall ms since `t0` **and** audio-seconds submitted at receipt (`first_interim_*`, `first_final_*`, `first_speech_final_*`) |
| transcript lag | vendor method: audio submitted − (`start`+`duration`) on interim results; n/p50/p95/max |
| pacing drift | worst wall elapsed − audio elapsed ÷ pace factor at send time (sender accuracy) |
| ground truth (simulated clips only) | audio-seconds after known speech start/end; wall-based end-of-speech→first-final only when `pace_factor=1` |
| handshake | connect start → `open` |
| control | Finalize sent/ack, CloseStream sent → Metadata → close |

Rules enforced in code/tests after manager review: `valid_as_deepgram_performance` requires `service='deepgram'`, `pace_factor=1`, submitted audio, a final result and no reported service errors. It is an eligibility check, not proof of G2 capture or recognition quality. Mock reports carry a `WARNING`; `transcript_lag_ms.comparable_across_runs` also requires an interim measurement. Sped-up runs (pace>1) inflate audio-time lag, so they are flagged, not compared. No actual Deepgram performance has been measured.

## 6. What was run (all offline)

`npm test` → 22 tests pass, including a mutation check I did by hand (disabling the encoding/sample-rate handshake rule and the no-resample guard made 2 tests fail; restored). `npm run probe:offline -- --pace=1` writes `out/offline-report.json` (ignored); a labelled sample is committed as `fixtures/offline-report.mock.json`.

Manager review reran the original 22 tests and offline probe, then hardened manifest/query override protection, removed an unverified float-PCM mapping, rejected unknown cadence/invalid pacing/unaligned samples before connection, and withheld performance eligibility for empty/failed runs. The updated 25 tests passed on Node 24.22.2/npm 11.19.1. Headerless signed 16-bit little-endian PCM is the only streaming format exercised; container query construction is tested separately, not container streaming. No additional external-service call or credential read was made.

## 7. Blockers and manual checklist

Blocked (not attempted, by instruction):

- [ ] **Authorized Deepgram API key** supplied by the operator in their own shell (this probe never reads one by default). Needed for any real latency number.
- [ ] **Real speech sample** (raw PCM + manifest describing exactly that file). The synthetic tones are not speech and cannot test recognition or realistic endpointing.
- [ ] Run `DEEPGRAM_API_KEY=… node src/run-live.mjs --confirm-live-authorized --pcm <file> --manifest <file>` (real-time pace, repeated runs, report p50/p95); this script has **never been executed** and is untested code.
- [ ] **Actual G2 audio format**, chunk size and cadence from Assignment A (device or simulator). Replace the candidate manifest with a `verified` one with evidence. Re-check `sample_rate`/chunk size mapping.
- [ ] Decide Python path (Python SDK 7.19.0 vs raw `websockets`) once a working venv/pip exists; neither was exercised.
- [ ] Configure an explicit `mip_opt_out`/retention policy before using real audio; the parameter documentation has now been read by the manager, but actual account terms and service behavior remain untested.
- [ ] Verify real close codes, rate limits/concurrency, quota/credits and model availability (`nova-3`) with the real account; docs `13` lists these as Day-1 tasks.
- [ ] Confirm Even phone-lock/background behavior for the audio stream (outside this probe).

Manager prerequisite-free follow-up added two integrated cross-probe tests (27 total, all passing): official-source audio audit maps to candidate/null-cadence STT manifest, and documented simulator-sized chunks run only against the mock. Full source evidence and conditional Android lifecycle correction are recorded in `docs/14-integration-validation.md`.
