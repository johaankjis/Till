# 18. Milestone 3 implementation evidence

Evidence date: 2026-11-22. Integration branch: `milestone-3/voice-to-charge`. The manager handback records the final documentation/integration commit SHA. Implementation and latency artifact reference: `0780aed3c7b5cb3c838cba6ed68635250e58411a`; subsequent changes in this handback are documentation only. No push, default-branch merge or deployment was performed.

User base: `milestone-2/thin-payment-flow` at `6d0dcd9d29b61cdaf903f3c0a8fa8439d5e10dc2`. Clean common worker base after shared contracts: `c95c4443c9fc52bdf978b9a82ca15bc38ffab1c6`. Both remain ancestors. Original pre-hackathon documentation baseline `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d` remains preserved. Existing probes, fixtures and dependency locks are unchanged by M3.

## Worker provenance

T3 capability and runtime metadata checks verified the requested providers/models. All workers used separate T3-created worktrees from the shared contract commit, with disjoint ownership. Codex owned contracts, shared WebSocket/application wiring, review and integration. No model substitution, additional worker or Fable was used.

| Assignment | Actual provider / model | Worktree / branch | Source commit | Accepted integration commit |
|---|---|---|---|---|
| Parser and voice session | `claudeAgent` / `claude-opus-5-5` | `/home/node/.t3/worktrees/Till/t3-322c2499`, `t3/m3-parser-voice-session` | `d96bfa9aa27216e39349fb901c9c7e98664214dc` | `c7043dff5dba3061e652b732553544971e1966b3` |
| Streaming STT | `opencode` / `openrouter/z-ai/glm-5.3` (OpenRouter runtime `z-ai/glm-5.3`) | `/home/node/.t3/worktrees/Till/t3-cff6a37c`, `t3/m3-stt-adapters` | `8a33c9b5fc2ed9dc010dfa80aa590a3074488fc5` | `db7dcf38330c4e378f0a389518006603305fb489` |
| G2 voice client | `antigravity` / `gemini-4-neon` | `/home/node/.t3/worktrees/Till/t3-2a9f0246`, `t3/m3-g2-voice-frontend` | `d1b25d8543ff3c3172ba48382a39967783e1cb87` | `8e8102543516c43e98736ffeec17c2a2221a80cc` |

Worker threads:

- Parser: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3Aa85589b7-b410-4833-8fe8-fc7936964341%3Adelegate-task%3Acbe789a1-74b1-452d-9d86-e95ecfc154da>
- STT: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3Aa85589b7-b410-4833-8fe8-fc7936964341%3Adelegate-task%3Ad5e676de-3f64-4c5d-b02f-11183b6160fe>
- G2: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3Aa85589b7-b410-4833-8fe8-fc7936964341%3Adelegate-task%3Ae7bb7581-3ec1-403e-82da-10541dd1c529>

## Implemented behavior

The authenticated client can explicitly select simulated voice, enter LISTENING, receive partial/final transcripts, stop and receive an ephemeral charge proposal. Only a separate seller confirmation creates an order through the existing idempotent engine. The default remains the M2 hardcoded 0.5-GRAM fallback. Both paths reach mock Telegram request, fabricated transaction matching and PAID via real localhost WebSocket communication.

`Twelve gram to at Alex` produces 12 GRAM for the current registered customer. `Twelve, no, fifteen gram to at Alex` produces 15 GRAM. The amount-only correction produces no order because a username is required. Offline grammar is deliberately narrow: exact usernames, number words through twenty or decimal digits, explicit corrections, and no fuzzy matching. Ambiguous commands, unsupported currencies, invalid amounts and unknown customers fail safely. Voice amounts are positive exact integer nano, at most nine fractional digits and at most 20 GRAM. Membership and current username are rechecked on confirmation.

Voice sessions are connection-scoped. Disconnect, replacement, discard and exit cancel unfinished capture/parsing/drafts; stale results cannot restore them. Capture is bounded to 30 seconds, 960,000 bytes and aligned 64,000-byte frames. Silence after speech stops at 1.5 seconds using a candidate PCM energy threshold that still needs physical validation. No continuous listening, voice cancellation/total commands or contextual-menu gesture bindings were added. Root double-tap stops capture, discards unfinished work and invokes native exit mode 1; persisted orders remain intact.

Native microphone hooks use SDK 0.0.16 and have mock transport coverage. Local verified-format/backend gates default false. Backend `snapshot.voice.live_configured` is independent of payment `simulation`; explicitly configured live speech can coexist with mock payments without mislabelling either. Preview and offline voice always select separate deterministic adapters and never invoke injected live providers. Default application composition does not discover service credentials or enable live providers.

The Deepgram adapter has bounded streaming, partial/final callbacks, KeepAlive, explicit finalization/close and numeric stage metrics. Manager review tightened finalization: `finish()` requires a final `from_finalize` acknowledgement after awaited transcript delivery. Ordinary final messages or elapsed timeout cannot authorize parsing potentially incomplete speech. Missing acknowledgement fails closed; actual provider compatibility remains unverified. Whisper is an explicit unavailable adapter until separately configured and validated, with no hidden substitution.

The Claude parser validates one structured tool proposal locally; it has no order/payment access. Manager review added malformed-container, symbol, amount-boundary and deterministic unsupported-currency rejection before provider transport. Real Claude/Deepgram calls were not made.

## Validation and reproduction

Use the [root runbook](../README.md). Existing Python environment and npm dependencies were reused; no system packages or new dependencies were installed for M3. Python 3.11.2, Node 24.22.2 and npm 11.19.1 were used.

| Check | Result and evidence scope |
|---|---|
| `cd backend && .venv/bin/python -m pytest -q` | 410 tests, including previous payment regressions, parser, voice sessions, orchestration, provider mocks and actual loopback WebSocket tests; no vendor service calls |
| `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test` | 46 tests, including both actual localhost frontend/backend flows; external speech/payment/Telegram/SDK transport simulated |
| Default `npm --prefix g2-app test` | 44 tests; two localhost integration tests opt-in |
| `npm --prefix g2-app run typecheck` | TypeScript validation |
| `npm --prefix g2-app run pack` | Production build and local Even package generation; no upload/install |
| `npm --prefix g2-app audit --ignore-scripts` | 0 vulnerabilities reported by the registry advisory check |

Preserved probes also pass: TON 6 tests (`python3 -m unittest discover -s probes/ton -v`) and STT 27 tests (`npm --prefix probes/stt test`), both offline/mock fixture evidence.

Backend tests emit one existing Starlette TestClient/httpx deprecation warning. Localhost tests run temporary Uvicorn instances and exercise the actual client state machine/socket protocol, including confirmation, settlement and reconnect. They do not test browser rendering, native simulator or hardware. STT tests include five real loopback WebSocket cases; their server is local and does not establish Deepgram acceptance.

## Measured offline instrumentation

[Machine-readable latency evidence](references/m3-offline-latency.json) records 30 in-process TestClient runs at implementation commit `0780aed3c7b5cb3c838cba6ed68635250e58411a`. The transcript is scripted and the parser deterministic. These are local orchestration measurements, **not Deepgram, Claude, browser, network or device performance**. The artifact explicitly records `simulation:true` and `valid_as_provider_performance:false`.

| Stage | p50 ms | p95 ms |
|---|---:|---:|
| First transcript | 0.646 | 0.735 |
| Final transcript | 1.189 | 1.300 |
| Parse | 0.241 | 0.339 |
| Backend proposal | 1.705 | 1.907 |
| In-process client proposal | 2.511 | 2.903 |

Reproduce with `backend/.venv/bin/python backend/scripts/measure_offline_voice.py`; output varies by host/run. Provider stage clocks are exposed for future authorized live measurements; none are claimed here.

## Remaining live verification gates

- Physical G2 sample format, frame size/cadence, BLE/audio timing, silence threshold, input/optical behavior and phone-lock/background teardown. The documented 16-kHz s16le mono format is source-inspected, not measured hardware evidence.
- Supported desktop simulator: this headless host still lacks GTK/WebKit/ALSA libraries. No browser rendering or native simulator test was run.
- Reachable HTTPS/WSS, CORS/origin allowlist and nonempty manifest network whitelist for the companion environment.
- Explicit authorized Deepgram key and consented speech: account/model/quota, actual finalization acknowledgement, close/error behavior, MIP/retention terms and live p50/p95. `mip_opt_out=true` is a configured request, not proof of account policy.
- Explicit Anthropic API key/model access: coding-worker availability does not prove Messages API access. Verify strict nullable schema support, API headers/tool compatibility, live parser quality and latency before enabling live use.
- Whisper fallback configuration and dependency/model verification. It remains unavailable.
- Existing Telegram, Till-owned testnet receiver/wallet, genuine coded receipt, chain success/restart and manual settlement gates from [M2](16-milestone-2-results.md) remain open. Never fund the synthetic receiver. Conservative late-payment handling remains unchanged: processing after expiry records late evidence for operator reconciliation, without automatic credit or refund.
- Portal/Beta/icon checks, hosting persistence, repository license and hackathon eligibility remain external verification tasks.
