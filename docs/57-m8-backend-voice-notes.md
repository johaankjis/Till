# 57. M8 backend voice notes (voice proposal, parser v2, Mac kit, bench)

**Status:** backend implemented and tested **offline only**, on branch `m8/voice-backend` (from `30f716e`). No Deepgram or Anthropic request was made. No key was read, no ZimaOS change, deployment, push, merge or payment was made, and `g2-app` was not modified. Spec: [docs56](56-m7d-closeout-and-m8-plan.md) §2, §3.1, §6, §8.

**Owner-approved rule (docs56 §8):** voice only populates the New Charge form. A voice result never becomes a draft or an order.

## 1. Protocol

- **The proposal replaces `confirm`.** A finished voice interaction sends `voice_proposal {voice_id, transcript, customer|null, amount_nano|null, candidates (≤5), message|null, simulation}` instead of a `confirm` frame. The full contract is in [docs08](08-api-reference.md) § M8.
- **The voice confirm path is removed.** `VoiceConnection.proposal()` is deleted, and `VoiceSession` no longer stores a draft or issues a draft id. `confirm {draft_id}` now accepts **only** the draft stored by `prepare_charge` on the same connection. Every other id gets `error "Unknown or discarded draft"`. That wording replaces the M3 text "Unknown or discarded voice draft", which no longer fits.
- **New capability.** The snapshot advertises the capability `"voice_proposal"`. `voice.live_configured` is unchanged.
- **Refusals versus errors.** This is the choice docs56 left open.
  - Content the seller said that cannot be used is a **refusal proposal**: every field null or empty, plus `message`. That covers another currency, cancel/total/unknown intent, an invalid, zero or over-limit amount, an unknown customer, and nothing usable. The client shows the transcript and the message and leaves the form unchanged.
  - **Infrastructure failures stay `error {stage:"voice"}`.** That covers empty speech, transport or provider errors, timeouts, any `stop_reason` other than `tool_use`, and malformed tool output. The error message is now the seller-safe `VoiceError` text (for example "Charge parser timed out") instead of one fixed sentence.
- **Partial proposals are valid.** Examples: only an amount, only a customer, or candidates, with or without an amount. `message` hints at the missing piece.
- **Unchanged behaviour.**
  - `listen_start` still discards a prepared draft. A voice interaction between Prepare and Send therefore invalidates the card; this is tested.
  - Push-to-talk bounds, the 1.5 s silence stop, the 30 s cap, disconnect, discard and stale-parse handling are unchanged.

**Proof that voice cannot create an order:** `tests/test_m8_voice_protocol.py`.
- **Coverage.** Both offline simulation and a mocked live STT/parser pair, where the parser always proposes a complete, valid charge (the worst case).
- **What it does.** It spies on `OrderEngine.create_order` and runs 12 seeded random sequences of `listen_start` / speech / silence / `listen_stop` / `discard_draft` / forged confirms, plus a full cycle.
- **What it asserts:**
  - no `confirm` frame is ever emitted;
  - every id seen in any frame (including `voice_id`s) is refused by `confirm`;
  - `create_order` is never called;
  - a prepared draft is refused from another connection, and voice between Prepare and Send discards the card.

## 2. Parser v2

This section summarises `app/charge_parser.py`; the full contract is in [docs06](06-voice-pipeline.md).

- **The tool.** Strict tool `create_charge_v2` with `amount_decimal`, `customer_username`, `customer_candidates`, `asset` (`GRAM`) and `intent` (`charge|unknown|cancel|total_today`). `additionalProperties:false`, and every field is required.
- **The request.** `anthropic-version: 2026-10-21`, `tool_choice: auto` + `disable_parallel_tool_use`, one request, no retries and no fallback. `output_config: {"effort": ...}` is explicit (default `low`). Temperature, `top_p`, `top_k` and thinking configuration are never sent.
- **The response.** Thinking and text blocks are ignored when locating the single tool call. `usage.input_tokens` and `usage.output_tokens` are returned in `ParseResult.usage` and `ClaudeChargeParser.last_usage`; this is also reported after a failed stop reason, for cost accounting.
- **Local validation is authoritative.**
  - `decimal_to_nano` with 0 < amount ≤ 20 GRAM.
  - Deterministic currency-word refusal, before any request.
  - Exact roster membership for the username and for every candidate.
  - Intent must be `charge`.
- **`OfflineChargeParser`** produces the same v2 shape deterministically and never returns candidates. Simulation mode keeps working.

## 3. Deepgram

`DeepgramSTTAdapter` gains two options.
- **`keyterms`**, sent as repeated `keyterm` query parameters. Bounds: at most 50 terms, each at most 40 characters of `[a-z0-9 ]` (single spaces), no duplicates, and at most 400 characters in total. That stays below Deepgram's 500-token keyterm limit even at one token per character.
- **`numerals`** (`numerals=true`).

`stt.roster_keyterms(usernames)` builds the terms: `gram` and `grams`, then the roster usernames split on `_`. Digit-only and one-character parts are skipped, and terms past the bounds are dropped.

`VoiceConnection` passes roster keyterms only to a factory that opts in with `wants_keyterms = True`. The Mac kit's factory does. A plain factory keeps the M3 `factory(None)` call, so `app.live` (ZimaOS) is unchanged.

The kit's adapter uses `nova-3`, `language=en`, `interim_results=true`, `mip_opt_out=true` and `numerals=true`, with no retries.

## 4. Mac kit: `python -m app.voice_kit serve --database <mock.db>`

- **Mock only.**
  - `TILL_MODE` must be unset or `mock`.
  - The database must be an existing provisioned mock database. It is checked read-only with `provision._readonly_mock_precheck`, exactly like `app.demo_fixtures`. Testnet-demo, foreign, unprovisioned and missing databases are refused before any key is read or any byte is written.
  - The app is composed from an explicit `AppConfig(TILL_MODE=mock)`, so `create_app` also refuses live payment transports.
- **Roster.** `DEMO_CUSTOMERS` plus `KIT_CUSTOMERS` (`johaan_jis` 1005, `maria_santos` 1006, for V-2 and V-6), registered idempotently. Ids are synthetic.
- **Live voice needs every flag:** `--enable-live-voice --authorize-paid-api --verified-audio-format --claude-model <id> --deepgram-key-file <path> --claude-key-file <path>`.
  - `--parser-effort` takes `low|medium|high|xhigh|max` and defaults to `low`.
  - `--claude-model` must be exactly `claude-opus-5-5` or `claude-haiku-5-5`.
  - A live option without `--enable-live-voice` is refused. Without the flags the kit serves offline/simulated voice, with `live_configured:false`.
- **Key files.** Each must be a regular file (checked with `lstat`, then opened with `O_NOFOLLOW` and confirmed by `fstat` to be the same inode), owned by the current uid, mode exactly `0600`, non-empty and at most 4 KiB. A file is read once. Errors are fixed text naming only the key type, never a path or the value. The key lives only inside the parser and the factory objects, and their `repr` never shows it.
- **Network.** It binds `127.0.0.1` only.
- **`app.live` is untouched.** Voice is not enabled on the testnet runtime.

## 5. Benchmark: `python -m app.voice_bench`

- **Eval set: `app/voice_eval_set.json`, 70 cases (25 must-refuse).**
  - Synthetic seven-customer roster, including the ambiguous `maria_coffee_roasters` / `maria_santos` pair.
  - Tags: plain, natural_amount, name, ambiguity, correction, currency, limit, missing, command, injection, send_phrase.
  - Each case has its expectation, plus an optional scripted `model` output. Hostile scripted outputs (an `attacker` username, six candidates, 25 GRAM) check that local validation refuses what a misbehaving model returns.
- **`--offline` (free, CI).**
  - Runs `OfflineChargeParser`.
  - Runs the real `ClaudeChargeParser` request and validation pipeline over a deterministic mocked transport.
  - Cost is shown as *modelled* (Opus prices on the mocked usage); nothing is billed.
- **Live mode.**
  - **Flags.** It requires `--authorize-paid-api --claude-key-file <0600 file> --models claude-opus-5-5[,claude-haiku-5-5] --budget-usd <=5.00`.
  - **Requests.** One request per case and model, interleaved by case, with no retries.
  - **Spend guard.** Before each request the worst case (request bytes + 1,500 tokens of overhead as the input estimate, plus `max_tokens` of output, default 2,048) is checked against the run budget and the ledger's remaining total cap. It is reserved in the ledger (fsync + atomic replace, mode 0600, exclusive `flock`) **before** sending. It is settled from the returned usage. A response without usage stays charged at its worst case.
  - **Ledger.** The default ledger `~/.till/voice-bench-ledger.json` has a fixed US$5.00 total cap, so repeated runs cannot exceed it. An unreadable ledger is refused and never reset.
  - **Prices per MTok.** Opus 5.5: $4 input, $20 output. Haiku 5.5: $0.10 input, $0.50 output, up to 100K input tokens; larger Haiku requests are refused.
- **Report, per parser/model.** Exact-match accuracy, field accuracy (customer, amount, candidates), false-proposal rate on must-refuse cases, errors, p50/p90 latency, tokens and cost. `--json` writes the metrics to a file.

Offline output at this commit:

```text
Eval set: 70 cases, 25 must-refuse
[offline-simulated-parser] cases 70/70  exact 45.7%  fields 65.2%  false-proposal 0.0% (25 must-refuse)  errors 0
[claude-pipeline/mocked-transport] cases 70/70  exact 100.0%  fields 100.0%  false-proposal 0.0% (25 must-refuse)  errors 0
    requests 63  tokens in 91518 out 5040  cost $0.466872 (modelled; mocked transport, nothing billed)
```

The offline grammar's 45.7% is expected. It accepts only `to/at/@ username` and digit or number-word amounts, never natural fractions or first names. What matters is that its false-proposal rate is 0%.

The mocked-transport row proves the pipeline and local validation, **not model quality**. Live accuracy, latency and cost for Opus 5.5 and Haiku 5.5 must come from the approved live run.

## 6. Deviations and open items

| ID | Deviation | Reason |
|---|---|---|
| D-1 | Unusable content is a null `voice_proposal` with a `message`, not an `error` frame | The transcript stays visible next to the reason ("Heard: … / Only GRAM charges are supported"). `error {stage:"voice"}` is kept for failures where nothing trustworthy was parsed |
| D-2 | `customer_candidates` has no `maxItems` in the wire schema; ≤5 is enforced locally and stated in the description | Strict tool schemas do not support array-size constraints; sending one risks a 400 |
| D-3 | The prompt adds "a name that matches no known customer → intent `unknown`" | Otherwise the model would return an amount-only partial for "charge carol five grams", and the hub would change (V-7 requires it unchanged) |
| D-4 | The voice error frame message is now the `VoiceError` text, not one fixed sentence | V-9 asks for a safe, specific provider-failure message; `VoiceError` text is seller-safe by contract |
| D-5 | The unknown-draft error wording changed to "Unknown or discarded draft" | Voice drafts no longer exist |
| D-6 | `--audio-dir` (WAV through Deepgram + parser) is not implemented; the flag is refused | Kept small; future work needing the live Deepgram key and recorded fixtures |
| D-7 | Keyterms reach Deepgram only through an opt-in factory (`wants_keyterms`) | Keeps `app.live` and the M3 `factory(None)` contract unchanged |
| D-8 | `DeepgramSTTAdapter`'s default language is still `en-US`; the kit passes `en` | The default is pinned by existing tests and used by `app.live` |

**Frontend impact (fixed in the later frontend task; `g2-app` is not modified here).** `npm test` with `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1`: 259 passed and 2 failed of 261.
1. `tests/backend.integration.test.ts`, "M7C: native navigation picks a non-default customer…": it pins `snapshot.capabilities` to the four M7C entries, and the list now ends with `voice_proposal`.
2. `tests/voice.backend.integration.test.ts`, "runs simulated voice -> binary PCM -> confirm -> WAITING -> PAID…": it waits for the voice `confirm` draft (screen `CONFIRM`), which the server no longer sends. It times out after 5 s. Its later steps (a voice `>20 GRAM` error frame leading to `PROBLEM`) also assume M3 semantics; such an utterance is now a refusal `voice_proposal`.

## 7. Tests

New files:
- `test_m8_voice_protocol.py`
- `test_m8_voice_kit.py`
- `test_m8_voice_bench.py`
- `test_m8_stt_keyterms.py`

Updated for the v2 contract and the removed voice confirm path:
- `test_parser.py`
- `test_voice_session.py`
- `test_m3_application.py`
- `test_m3_injection.py`
- `test_m3_parser_boundaries.py`
- `test_m7c_merchant_protocol.py`

No test opens a network connection. The "keys" are throwaway strings in temporary files.
