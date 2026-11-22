# 17. Milestone 3 voice integration contracts

Base branch `milestone-2/thin-payment-flow`, clean base `6d0dcd9d29b61cdaf903f3c0a8fa8439d5e10dc2`. Integration branch `milestone-3/voice-to-charge`. Preserve M2 fallback and original baseline. No mainnet, push, deploy, Fable or additional workers.

## Ownership

- Claude `claudeAgent / claude-opus-5-5`: `backend/app/charge_parser.py`, `backend/app/voice.py`, `backend/tests/test_parser*.py`, `backend/tests/test_voice_session*.py`. No engine/schema/main/shared contracts edits.
- OpenCode `opencode / openrouter/z-ai/glm-5.3`: `backend/app/stt.py`, `backend/tests/test_stt*.py`. Use installed locked websockets/standard library, no dependency or probe edits.
- Antigravity `antigravity / gemini-4-neon`: `g2-app/` and frontend tests/docs. Preserve M2 fallback, probes, integration acceptance test.
- Manager: shared types, FastAPI routing, customer query, locks, integration tests and shared docs. Worker commits stay within ownership; no delegates/subagents.

All workers start on the shared-contract commit descended from the user base. Read docs 06, 07, 08, 14, 16 and relevant probes. Verify exact runtime model/base/worktree and return thread link, commit, checks and blockers. New public API claims require primary-source verification. No existing credentials may be discovered or read. No manual device/wallet actions.

## Backend interfaces

`app.voice_contracts` provides `TranscriptEvent(text:str, final:bool, speech_final:bool=False, simulation:bool=False)` and `AudioFormat(encoding='s16le', sample_rate=16000, channels=1, sample_width_bits=16)` plus bounds. `VoiceError` subclasses DomainError with safe errors.

STT module:
- `OfflineSTTAdapter(transcript='Twelve gram to at Alex')`, `DeepgramSTTAdapter(api_key, *, model='nova-3', ...)`: async `.start(audio_format, on_event) -> session`. Callback is async accepting TranscriptEvent. Credentials only explicit constructor args; no env lookup/logs. Offline result carries simulation=true; Deepgram result false.
- Session async `.feed(pcm:bytes)`, `.finish()`, `.close()`. finish flushes final events before returning; close cancels tasks/resources and never starts new listening. Feed rejects non-bytes, empty/unaligned/oversize data. Adapter/session errors use VoiceError without provider/credential details.
- Offline adapter emits deterministic partial on feed and final on finish, including empty audio (explicit text simulation). Manager constructs it with per-session `simulation_text` only in offline mode; max 500 characters. No actual recognition implied.
- Live validates explicit known PCM format, bounded stream/time, keepalive, finalize/close, interim/final handling; no hidden retries replay audio. Stage metrics/session `.metrics` dict contains numeric durations only, no text/keys/audio. Optional buffered Whisper fallback only with explicit supported injected transport/config; unsupported fallback reports unavailable instead of substitution.

Parser module:
- `decimal_to_nano(text, max_nano=20000000000) -> int`: approved exact regex/32-char limit, signed int64 and max; no float, no rounding.
- `OfflineChargeParser` and `ClaudeChargeParser(api_key, model, ...)`: async `.parse(transcript:str, customers:list[dict]) -> dict` validated `{amount_nano:int, customer_id:int, customer_username:str}`. Customers are seller-scoped `{customer_id:int,username:str}` with current names. Claude API model ID must be explicitly supplied; T3 coding model availability is not Anthropic API access evidence. Strict tool schema from docs06; exactly one tool call, validate locally, never execute tool/order. No credentials/env discovery. Bounded timeout/response, safe errors.
- Deterministic offline parser is explicitly simulated and conservative; supports acceptance utterances, ordinary decimal amounts and explicit last correction; no fuzzy identity guesses. Amount-only `Twelve, no, fifteen gram` extracts 15 but cannot form a charge without a customer. Provide `extract` for tool-output-level tests if useful. Unsupported currencies, ambiguities, malformed output fail closed.
- `VoiceSession(parser, customers_callable)` per connection; `.start(voice_id:str)` clears draft/transcript, `.accept(event)` stores partial/final text and returns `{type:'transcript',voice_id,text,is_final,simulation}`; async `.finish()` parses final text, creates cryptographically random draft ID and stores `.draft`, returning existing confirm frame `{type:'confirm',draft_id,amount_nano:string,asset:'GRAM',customer,alternatives:[],voice_id,simulation}`. `.draft` contains customer_id, customer_username, amount_nano, draft_id; no order creation. `.discard()` resets all transient state. Enforce lifecycle, transcript bounds, final-only parse and safe errors. Manager revalidates membership/current username/max at confirmation through existing engine. New listen/correction replaces old draft; no merging ambiguous partial commands.

## WebSocket and frontend contract

Existing authentication, snapshots and payment routes unchanged. M2 `prepare_charge` remains the explicit fallback mode. Voice commands:

- `{type:'listen_start', simulation:true, simulation_text:'Twelve gram to at Alex', audio_format:{encoding:'s16le',sample_rate:16000,channels:1,sample_width_bits:16}}` for explicit offline preview. Omit simulation_text in a configured live session. Raw binary frames are PCM, only between start and stop, max 64000 bytes/frame, even byte length; total <=960000 bytes (30 seconds). No continuous capture. Stop at next tap, 1.5 seconds PCM silence after speech, or hard 30-second bound. Silent/unknown audio cannot authorize a charge.
- Server `{type:'listening',voice_id,simulation:true|false}` acknowledges start. Client must wait before sending audio. `{type:'transcript',voice_id,text,is_final,simulation}` reports partial/final. `{type:'processing',voice_id}` marks parse. Then confirm frame above, or `{type:'error',stage:'voice',message:<safe>,voice_id}`. Voice-scoped events are ignored by client when stale. Metrics frame `{type:'voice_metrics',voice_id,simulation,metrics:{...numeric milliseconds}}` distinguishes provider timings from offline instrumentation.
- `listen_stop` ends capture/finishes STT/parses once. `discard_draft` cancels recording/parsing/draft. Disconnect/session failure/native exit stops microphone and discards unfinished voice state. Existing confirmation is explicit and idempotent via durable draft ID. No parse creates an order. Background snapshots must not overwrite active LISTENING/processing/CONFIRM UI.
- Client mode defaults to the existing hardcoded M2 flow for regression/demo safety; explicit preview voice mode selects simulated speech text and LISTENING. Native voice uses verified `audioControl(true, AudioInputSource.Glasses)` and `audioEvent.audioPcm`; physical format/cadence remains unverified, so native streaming must require an explicit verified-format gate and configured live backend. Source-inspected format must not be advertised as measured hardware evidence. No long-press/menu bindings. Root double-tap uses shutdown mode 1 and stops recording first.
- Initial implementation app defaults to offline voice adapters and mock payment services. Real STT/parser transports are constructor-injected for tests/future authorized runs; no live API mode silently enabled from environment. Provider interruption fails safely; no hidden model fallback. Charge parser never controls settlement.

## Limits and evidence

Voice amounts max 20 GRAM, checked at parse and confirm. Transcript 500 chars; capture 30 s, 960000 bytes, 64000-byte aligned frames. Audio candidate format 16kHz/s16le/mono; simulated PCM is marked simulated. Preserve probes unchanged. Real device cadence, live Deepgram latency, exact Anthropic API model/account access and optional Whisper dependency/provider support remain verification tasks. Offline latency is instrumentation only, not a vendor-performance result.

## Manager integration clarifications

- Live voice composition is explicit injection into `create_app(voice_parser=..., voice_stt_factory=..., verified_live_voice=True)`. The factory accepts None for native input (no simulation text). Default CLI/Uvicorn composition remains offline; native input is refused by default. Even with live providers configured, selecting offline simulation uses separate deterministic offline adapters and never contacts them.
- Deepgram `finish()` now requires a final `from_finalize` acknowledgement and waits for its transcript callback to complete before returning. An ordinary final message or elapsed timeout cannot prove the tail was processed; missing acknowledgement fails closed. This conservative policy needs live confirmation.
- The parser rejects explicit unsupported currencies before sending a Claude request. Offline tokenization rejects unknown symbols instead of dropping them. Amount-only corrected speech cannot create a charge without a current registered username.
- Backend PCM silence detection uses a candidate amplitude threshold, not hardware-validated VAD. Final client/server build, regression and native validation outcomes are reported separately.

- Authenticated snapshots now include `voice:{live_configured:boolean}`. This explicit capability drives the native gate independently of `simulation` (payment provenance). Default capability is false. Real-voice ACKs/transcripts retain `simulation:false`; mock payment snapshots retain `simulation:true`. Frontend still requires verified format, configured backend and native hooks.
