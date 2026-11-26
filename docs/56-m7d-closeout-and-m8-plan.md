# 56. M7D closeout and M8 plan: live AI voice-to-charge (for approval)

**Status:** M7D is closed, pending the read-only ledger verification in §1.2. M8 is **planned only**. Nothing was deployed, pushed or merged. No payment was made, no hardware feature was enabled and no Fable was used.

## 1. M7D closeout

### 1.1 Results (operator report, 2026-11-27)

| Item | Result |
|---|---|
| Reviewed and deployed SHA | `9ba6bdabd4da5c1ee0633b92f6061b544b7fa349` |
| Mac acceptance | R-01 to R-07 PASS (docs/55 §8) |
| ZimaOS deployment | stages 1–6 PASS with package revision 2 (the utility-compatibility fix, docs/55 §9) |
| Live simulator acceptance | L-01 to L-09 PASS |
| Live acceptance charge | `TILL-JHHDXR24J46X`: @johaan_jis, 0.3 GRAM, paid once from the customer testnet wallet; automatic settlement and the Telegram PAID receipt confirmed |
| 2026-11-27 (Asia/Dubai) totals | 0.3 GRAM, 1 paid, 0 problems |

### 1.2 Read-only final ledger verification

The verifier is in `/home/node/artifacts/till-m7d-closeout/`. It contains `till_m7d_closeout.py`, a `README.md` with the exact command, and `SHA256SUMS`. The manifest's SHA-256 is `539614490180119a33d91d83fab00d9d4ceab635d24f38105f551bef67adb6cc`.
- **How it runs:** inside the deployed backend image, as the runtime user, with the database opened `mode=ro` + `query_only`. It writes only `/tmp/till-m7d-closeout/closeout.txt`.
- **What it checks**, against the stage-3 baseline:
  - the schema digest and schema v5;
  - the boundary, and a checkpoint that only moved forward;
  - every baseline ledger and audit row is byte-identical (append-only);
  - exactly one new order and one new payment: `TILL-JHHDXR24J46X`, 300000000 nano, allocated, Telegram receipt delivered;
  - no new correction, approval or delayed confirmation; no open order; no problems;
  - 2026-11-27 Asia/Dubai shows 1 paid / 300000000 nano;
  - lifetime paid totals grew by exactly one 0.3 GRAM sale.
- **Customer rows** may legitimately be refreshed by Telegram `/start`. That is reported as a `NOTE`, not a failure.
- **Tested locally** on the reconstructed v5 database. The test fixture inserted the acceptance rows through the schema's own triggers, which refused invalid orderings.
  - Expected state: PASS.
  - Receipt still pending: FAIL.
  - A modified older order row: FAIL.
  - A refreshed customer: PASS with NOTE.
  - An extra unallocated payment: FAIL.
  - A write through the verifier's connection is refused by SQLite (read-only).

**Baseline preservation.** Keep these untouched as the M7D deployment record. The command records their digests and never modifies them.
- `backups/m7d-9ba6bda/`: the baseline, the verified pre-swap backup, and the stage logs and snapshots;
- the failed revision-1 folder;
- `source.fe29b70`;
- the images `till6c-backend:fe29b70` and the previous web tag.

## 2. M8 starting point (inspected at `a59ebd3`)

### 2.1 What exists from M3

- **Backend pipeline:** `voice_connection.py`, `voice.py`, `stt.py`, `charge_parser.py`.
  - Push-to-talk: `listen_start` / binary PCM / `listen_stop` / `discard_draft`.
  - Bounds: 64,000-byte frames, 960,000 bytes (30 s) in total, 1.5 s of silence after speech, 30 s hard stop.
  - **`DeepgramSTTAdapter`:** direct `wss://api.deepgram.com/v1/listen`, `nova-3`, `linear16`, `mip_opt_out=true`, KeepAlive / Finalize / CloseStream, no retries.
  - **`ClaudeChargeParser`:** raw HTTPS Messages API, `anthropic-version: 2026-10-21`, a strict `create_charge` tool, `tool_choice: auto` + `disable_parallel_tool_use`, an explicit model ID, one request, no retries or fallback model. The tool call is validated locally and never executed.
  - Currency words are rejected deterministically, and only exact customer usernames are accepted.
  - All of this is mock/loopback tested only. **No Deepgram or Claude call has ever been made.**
- **Backend gates:** live voice needs every one of `--enable-live-voice --authorize-paid-api --verified-audio-format --claude-model <id> --deepgram-key-file --claude-key-file`. Keys are read only from private files. The snapshot advertises `voice.live_configured`. The ZimaOS deployment runs without these flags.
- **Frontend gates:**
  - `canStartNativeVoice()` requires `verifiedFormatGate`, `liveBackendConfigured`, a healthy backend, `snapshot.voice.live_configured` and attached native audio hooks. **Both option gates default to false and nothing sets them.**
  - `sdk-bridge` opens the microphone only through `audioControl(true, AudioInputSource.Glasses)` and forwards only `audioEvent`s whose source is Glasses.
- **Gap 1 (frontend):** the M7 merchant screens **discard** every voice draft (`handleConfirmDraft` requires `voice_id === undefined`). `VOICE_SHORTCUT` is a placeholder with only "Go to New Charge" and "Back".
- **Gap 2 (backend):** a voice result is sent as a `confirm` frame with its own draft, and `confirm {draft_id}` can create an order from it through `voice.proposal()`. That is a second confirmation path that bypasses M7C's server-validated `prepare_charge`.

### 2.2 Verified external facts (2026-11-27)

| Fact | Source and status |
|---|---|
| Claude model IDs and prices per MTok, input/output: `claude-opus-5-5` $4/$20, `claude-sonnet-5-5` $2/$10, `claude-haiku-5-5` $0.10/$0.50 (to 100K input) | Claude API reference, cached 2026-11-03. Live access with the operator's key is **unverified** until stage V-0. |
| `anthropic-version: 2026-10-21` is valid; `temperature`/`top_p`/`top_k` return 400 on it (the parser sends none) | Claude API reference |
| `strict: true` tools and `tool_choice: auto` + `disable_parallel_tool_use` are supported. Forced `tool_choice` (`any`/`tool`) returns 400 on Opus 5.5 and Sonnet 5.5. | Claude API reference; matches the M3 parser |
| Opus 5.5 / Haiku 5.5: thinking is always adaptive, effort defaults to `medium`. Set `output_config.effort` explicitly (`low` for latency). | Claude API reference. The parser sets no effort today. |
| Deepgram streaming: `nova-3` is in the `/v1/listen` model enum, `encoding=linear16` is supported, and `keyterm` boosting works on Nova-3 (500-token limit) | developers.deepgram.com listen-streaming reference |
| Deepgram Nova-3 English streaming: **$0.0048/min** (promotional, was $0.0077), billed per second; $200 credit for new accounts | deepgram.com/pricing |
| Simulator 0.9.5 emits `audioEvent`s: 16 kHz, s16le, 100 ms / 3,200 bytes / 1,600 samples (mono) from the Mac's audio input; it has `--list-audio-input-devices` and `--aid` | `evenhub-simulator/README.md` §Audio. This is exactly the backend's verified format, but **not yet observed** on the Mac. |
| SDK 0.0.16: `bridge.audioControl(isOpen, AudioInputSource.Glasses \| Phone)`; `AudioEvent {audioPcm, source, direction, speakerRole}` | `even_hub_sdk/dist/index.d.ts` |
| Physical G2 microphone cadence, format and ergonomics | **Unverified. Stays gated off** (docs47). |

**Estimated cost per voice charge:**
- **Deepgram:** about 10 s of audio, ≈ $0.0008.
- **Claude:** about 700 input + 300 output tokens. Opus 5.5 ≈ $0.009; Haiku 5.5 ≈ $0.0002.
- **A 300-utterance acceptance and eval programme:** under $3 with Opus 5.5 plus Deepgram, which the $200 credit covers.

## 3. Smallest practical M8 design

**Core rule: speech only fills in the New Charge form.** A voice result never becomes a draft or an order. It fills the M7C hub selection (customer and/or amount), and everything after that is the existing, deployed, reviewed path:
- `[Prepare Draft ->]`;
- server-validated `prepare_charge {customer_id, amount_nano}`;
- the Discard-focused confirm card;
- an explicit `[Send Request]`.

This removes Gap 2 rather than reviewing a second confirmation path.

### 3.1 Backend (separate Opus 5.5 worker, isolated worktree)

1. **Protocol.**
   - A voice finish now sends `voice_proposal {voice_id, transcript, customer: {customer_id, username} | null, amount_nano: string | null, candidates: [{customer_id, username}] (≤5), message | null}`.
   - Voice no longer sends `confirm`, and `confirm` no longer accepts voice drafts. The `voice.proposal()` path is removed.
   - The snapshot adds the capability `"voice_proposal"`, plus `voice.live_configured` as today.
   - An old client receives an unknown frame and ignores it. It can no longer create orders by voice. This is a safety tightening, recorded as a deliberate change.
2. **Parser v2** (`ClaudeChargeParser`, strict tool `create_charge_v2`):
   - fields `amount_decimal | null`, `customer_username | null`, `customer_candidates: string[]`, `asset: "GRAM"`, `intent: charge | unknown | cancel | total_today`.
   - **Prompt rules:**
     - Spoken natural-language amounts ("zero point three", "half a gram", "one and a half", "two fifty" only when clearly 2.50) become plain decimal text.
     - A spoken name maps to a username only when exactly one known customer matches (first-name or spoken-underscore forms, e.g. "Johaan" → `johaan_jis`). Several matches become `customer_candidates`; none becomes null.
     - The last explicit self-correction wins.
     - Never guess.
   - **Local validation stays authoritative:**
     - `decimal_to_nano` and the 0 < amount ≤ 20 GRAM limit;
     - the deterministic currency refusal;
     - username and candidates must be a subset of this seller's roster;
     - intent must be `charge`.
   - **Request settings:** `output_config.effort` is set explicitly (default `low`, configurable). The model comes from the operator flag. Keep the one-request rule and no retries. A `refusal` or `max_tokens` stop fails closed.
3. **Deepgram:** add bounded `keyterm`s (the roster's usernames split on `_`, plus "gram"/"grams") and `numerals=true`. Keep `nova-3`, `en`, interim results and `mip_opt_out`.
4. **Kit entrypoint for the Mac only:** mock payments and mock Telegram, plus live Deepgram and Claude.
   - Keys come from private files (`--deepgram-key-file`, `--claude-key-file`, mode 600, outside the repo).
   - It needs all of the existing explicit flags.
   - It refuses any testnet database.
   - **Nothing in the ZimaOS deployment changes in M8.**
5. **Tests:**
   - parser v2 against a mocked transport;
   - an offline transcript eval set of 60 or more cases (amount phrasings, names, ambiguity, corrections, refusals);
   - a protocol test proving no voice path can call `create_order`;
   - existing M3 bounds kept.

### 3.2 Frontend (one worker task after the backend; recommended in §5)

- **`VOICE_SHORTCUT` becomes `VOICE_CHARGE`:**
  - Click starts listening. Status reads `LISTENING`, with the live partial transcript on the primary lines.
  - Click, 1.5 s of silence or the 30 s cap stops it, then `PROCESSING`, then a proposal screen.
  - Proposal screen, for example `Heard: charge johaan 0.3`, `@johaan_jis`, `0.3 GRAM`. Rows: **`[Use in New Charge ->]`** (default) / `[Speak Again]` / `[< Back Home]`.
- **Use:** fills the hub selection and lands on `[Prepare Draft ->]`. A missing field leaves that hub row focused ("Customer: not heard").
- **Ambiguity:** a candidates list, which reuses the customer-select layout. A pick goes to the hub.
- **Corrections across utterances:** Speak Again keeps the previous proposal. Fields stated in the new utterance overwrite, unstated fields are kept, and the screen shows exactly what changed.
- **Mic gate:**
  - The mic opens only when the backend advertises `voice_proposal` and `live_configured`, and an explicit `?voice=sim` kit flag sets `verifiedFormatGate` for the simulator session.
  - The first frames must be 3,200-byte aligned s16le, or capture stops with "Mic format unverified".
  - With no flag, the screen reads `Voice not configured` and the mic never opens.
  - **No physical-G2 enablement.** The page can't reliably tell the simulator from G2, so live voice is never deployed to ZimaOS in M8.
- **Unchanged:** double-tap exits natively and stops the mic first; long press and the menu stay gated off.

## 4. Prerequisites (operator)

1. **A Deepgram API key** (new accounts get $200 credit). Saved on the Mac as a private file, for example `~/till-voice-keys/deepgram.key` with mode 600. Never pasted into chat, a command line or the repo.
2. **An Anthropic API key** with access to the chosen model (D2), saved the same way as `~/till-voice-keys/anthropic.key`.
3. **A spend approval** for the live eval and acceptance (proposed cap: US$5 of Claude usage; Deepgram is covered by the credit).
4. **macOS microphone permission** for the simulator, and the chosen input device (`s sim --list-audio-input-devices`).
5. **No ZimaOS or testnet change and no wallet use.** M8 runs in the isolated Mac kit.

## 5. Worker assignments (provider/model verified via `orchestrator_capabilities`, 2026-11-27)

| Role | Provider / model | Scope |
|---|---|---|
| Manager | Claude Code, `claude-opus-5-5` (this session) | Architecture, integration, regressions, kit, acceptance, records |
| Backend implementation | `claudeAgent` / `claude-opus-5-5`, isolated worktree | §3.1 |
| Interaction design, then exact-commit review | `antigravity` / `gemini-4-argon` | Voice screen design: states, lens text within budgets, ambiguity and correction flows, failure copy. Later, an independent review of the integrated commit. |
| Frontend implementation | **D3:** the same `claude-opus-5-5` worker as a second task (recommended), or the manager | §3.2, implementing Argon's approved design |

Sequence:
1. Argon design, run in parallel with the backend worker.
2. The manager reviews the design and you approve it.
3. The frontend task.
4. Manager integration and full regressions.
5. Argon exact-commit review.
6. Mac kit, then your acceptance.

## 6. Acceptance checklist (Mac simulator, mock payments, live Deepgram and Claude)

**Automated:**
- parser v2 eval: 60 or more transcripts, mocked transport;
- the "no voice path reaches `create_order`" protocol test;
- frontend property walks proving that voice frames and gestures never send `prepare_charge` or `confirm` without Prepare and Send;
- lens budgets and parity;
- the existing 261 frontend and 1143 backend tests.

**Live eval (approved budget):** 30 to 50 recorded or typed-to-speech utterances through real Deepgram and Claude. Report the accuracy and the p50/p90 `voice_metrics`.

**Manual, in the simulator:**

| ID | Check |
|---|---|
| V-0 | Without keys the Voice screen reads `Voice not configured` and the mic never opens. With keys, the simulator's audio events are observed at 3,200 B / 100 ms (probe). |
| V-1 | Push-to-talk: start, live partial transcript, stop by click, silence and the 30 s cap |
| V-2 | "Charge Johaan zero point three grams" → proposal `@johaan_jis`, `0.3 GRAM` → Use → hub prefilled, focus `[Prepare Draft ->]` |
| V-3 | Natural amounts: "half a gram", "one and a half grams", "two point five", "twenty grams" |
| V-4 | Correction inside one utterance: "half a gram to bob, no, make that seven tenths" → bob, 0.7 |
| V-5 | Correction across utterances: Speak Again "make it one gram" keeps the customer and changes only the amount |
| V-6 | Ambiguity: an utterance matching two fixture customers shows candidates, and a pick goes to the hub |
| V-7 | Refusals that leave the hub unchanged: an unknown customer, "five dollars", "25 grams", "zero", a cancel or total command |
| V-8 | **Never automatic:** saying "send it", "confirm", "yes, send the request" creates nothing (payment tab and Telegram log stay empty). Only Prepare → card (Discard focused) → Down → Send creates an order. |
| V-9 | Provider failure (wrong key, network off) gives a safe error, and the hub is unchanged |
| V-10 | Double-tap while listening closes the mic and exits natively; nothing is sent |
| V-11 | One complete mock voice charge: speak → Use → Prepare → Send → mock pay → PAID, exactly one order |
| V-12 | Glasses and companion match on every voice screen; nothing clipped; latency noted |

**Not in M8:**
- physical G2 microphone;
- live testnet or ZimaOS voice;
- long press, the menu, and the Phone mic source.

Each would be a separate milestone with its own approval.

## 7. Decisions requested

| ID | Decision | Recommendation |
|---|---|---|
| D1 | Speech only fills the New Charge form, and the voice `confirm` path is removed (§3) | Approve. One reviewed confirmation path. |
| D2 | Parser model | `claude-opus-5-5` at effort `low` (the default), measured in the live eval. `claude-haiku-5-5` is the cheaper, faster alternative to compare in the same eval if you approve it. |
| D3 | Frontend implementer | The same Opus 5.5 worker, as a second task |
| D4 | Live eval and acceptance spend cap | US$5 Claude; Deepgram from the free credit |
| D5 | M8 stays Mac-kit only (no ZimaOS voice, no physical G2 mic) | Approve |

## 8. M7D closed; M8 approved (2026-11-27)

**M7D final ledger closeout: PASS**, operator report. Baseline preserved, exactly one 0.3 GRAM sale added, no problems, schema v5 intact. M7D is closed.

**M8 approved:**
1. Voice only populates the New Charge form.
2. Benchmark `claude-opus-5-5` and `claude-haiku-5-5` for accuracy, latency and cost.
3. A separate Opus 5.5 worker builds the backend, then the frontend.
4. Argon does the voice interaction design and the independent exact-commit review.
5. The API testing budget is capped at US$5.
6. Mac simulator only, with mock payments.

**Order of work:** build and test offline first. Deliver the updated Mac kit and the secure API-key setup before any live AI test.

**Still mandatory or forbidden:** explicit payment confirmation stays mandatory. No ZimaOS deployment, no physical G2 microphone, no push or merge, no payments, no Fable.
