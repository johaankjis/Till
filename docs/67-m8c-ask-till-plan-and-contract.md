# 67. M8C: Ask Till assistant and voice capture fix (plan and interface contract)

**Baseline:** `bd202f9` (M8B kit).

**User acceptance on the Mac:**
- the six offline navigation commands passed;
- Parakeet + Gemini 3.6 Flash is the preferred stack;
- the real Mac microphone recognized sales navigation and a 3 GRAM charge for Alex.

**Reported problems:** automatic silence stop is unreliable, and a manual Stop sometimes returns NO SPEECH.

**Scope limits:** local only, mock payments, the cumulative US$5 ledger is unchanged, and there are **no paid requests until the updated kit is ready**. No ZimaOS change, no push or merge, no Fable, and no physical G2 features. The design should not get in the way of multi-merchant onboarding later, but that work belongs to M9.

## 1. Voice capture: evidence from the code (before any redesign)

These were found by reading the code at `bd202f9`. They are **hypotheses about the Mac failures until the capture diagnostics in §3.6 confirm them on the user's microphone.**

| # | Finding (file) | Possible symptom |
|---|---|---|
| E-1 | "Speech" is decided by a fixed **single-sample peak**: frontend `pcmHasSpeechEnergy` (any sample with abs ≥ 250), backend `VoiceConnection.feed` (any sample > 300), and `_BufferedSession.feed` (> 300). One sample at about −42 dBFS in a 100 ms frame counts as speech. | **Noisy room or high gain:** almost every frame contains such a sample, so the silence counter never runs and capture continues to the **30 s limit**. **Quiet microphone:** nothing counts as speech, so automatic stop never arms. |
| E-2 | Stacks A/B (`_BufferedSession.finish`) upload **only if a sample exceeded 300**; otherwise they emit an empty transcript, which shows as "No speech recognized". | Manual Stop with soft speech or a low-gain mic gives **NO SPEECH** even though speech was captured. |
| E-3 | The frontend sends audio only in phase `listening` (after the server's `listening` ACK). Frames delivered while `starting` are **rejected, not buffered**. | The first words, spoken right after the tap, are lost. |
| E-4 | Manual Stop **closes the mic first** (`stopNativeCaptureIfActive`), then sends `listen_stop`. Frames already queued in the SDK or bridge arrive in phase `stopping` and are rejected. | The last word(s) are lost. A short utterance can lose most of its audio. |
| E-5 | There are **two independent silence detectors**: frontend `VOICE_SILENCE_STOP_MS = 1500` (frame based plus a wall-clock timer) and backend `--endpoint-ms` (700 by default in the kit). They use different thresholds. | Stopping is inconsistent, and the configured silence is not what the seller experiences. |
| E-6 | No per-session level, cadence or stop-reason data is recorded anywhere. | The real cause cannot be told apart yet. |

## 2. Architecture

```
mic (simulator audioEvent, 16 kHz s16le) -> frontend capture (pre-ACK buffer, tail grace, stats)
  -> WS binary frames -> VoiceConnection
       -> Endpointer (backend; the ONLY automatic stop): RMS per 20 ms, adaptive noise floor
       -> STT session (stack A/B/C/D, unchanged adapters; no peak-threshold upload gate)
  -> transcript -> Assistant engine
       1. LocalNavigationMatcher (unchanged)
       2. Local refusals (cancel/refund/currency/...) (unchanged)
       3. Intent model (strict schema v3: charge | query | navigate | refuse | unclear)
       4. Local validation + resolution (roster + aliases; never invent a customer)
       5. charge -> voice_proposal (unchanged path) | unknown/ambiguous/missing -> assistant_clarify
          query  -> read-only seller-scoped query -> templated assistant_answer
          navigate -> voice_navigate (unchanged)
```

**The AI never produces a number, status or name that is shown as fact.** Answers are built locally from database reads; the model only chooses which query to run and its parameters.

## 3. Contract (backend <-> frontend)

The shared constants live in the files written with this plan:
- `backend/app/assistant_contracts.py`
- `g2-app/src/assistant-contract.ts`

Both workers import them and change them only through the manager.

### 3.1 Opt-in and compatibility
- **Client opt-in:** `listen_start` gains `"assistant": true`, plus an optional `"context": {"customer_id": int|null, "amount_nano": "<digits>"|null}`, which is what the Ask Till screen currently shows. The server validates the context against the roster (unknown ids are dropped) and the M8 amount bounds.
- **Without `assistant: true`:** the M8B behaviour is unchanged (`voice_proposal` / `voice_navigate` only).
- **Snapshot:** `capabilities` gains `"assistant"`; `voice` gains `endpoint: {silence_ms, no_speech_ms, max_ms, mode: "rms-adaptive"}`.
- **`listening` ACK:** gains the same `endpoint` object.

### 3.2 New server frames (assistant runs only)
Exactly one result frame ends a run, followed by `capture_stats` and then `voice_metrics`. The result frame is one of:
- `voice_proposal`
- `voice_navigate`
- `assistant_answer`
- `assistant_clarify`
- `error` (stage `voice`)

```text
assistant_answer  {type, voice_id, transcript, query: QueryKind, title, lines[], items[], simulation}
   QueryKind = TODAY_SALES | PENDING | CUSTOMER_STATUS | CUSTOMERS | SYSTEM_STATUS | PAYMENTS
   title  <= 24 ASCII chars;  lines <= 4, each <= 44 ASCII chars (rendered as-is)
   items  <= 20 of {code, customer, amount_nano:"<digits>", status, at}  (read-only list; Down pages)
assistant_clarify {type, voice_id, transcript, reason: ClarifyReason, question, heard, candidates[], simulation}
   ClarifyReason = UNKNOWN_CUSTOMER | AMBIGUOUS_CUSTOMER | MISSING_CUSTOMER | MISSING_AMOUNT | UNCLEAR
   question <= 44 ASCII; heard: the spoken name, sanitized ASCII <= 32 or null;
   candidates <= 5 of {customer_id, username}: roster members only
capture_stats     {type, voice_id, stats: {<name>: number}}   (names in §3.6)
```

### 3.3 Client command
`assistant_reset {}` clears the server-side assistant context. The client sends it when the seller leaves Ask Till. The server also clears the context on:
- disconnect, or a different session or seller;
- `listen_start` without `assistant: true`;
- 120 s since the last assistant turn.

### 3.4 Safety rules (binding)
1. **Voice never sends, confirms, cancels or pays.** No new frame leads to `prepare_charge`, `confirm`, `cancel` or `discard_draft` of an order draft. Prepare → Discard-first card → Down → Send stays the only order path.
2. **Unknown customer:**
   - If a name was spoken (`spoken_customer`) and it does not resolve uniquely through roster + aliases, the result is `assistant_clarify` with reason `UNKNOWN_CUSTOMER` or `AMBIGUOUS_CUSTOMER`.
   - The frontend **clears** any previously shown customer for that proposal and never keeps the old customer.
   - An amount stated in the same utterance may be kept in the clarification state, but no proposal is "complete" until a roster customer is picked.
3. **Amounts:** exact integer nano via `decimal_to_nano` (no float, no rounding; at most 9 decimals; 0 < x ≤ 20 GRAM).
4. **Answers:**
   - Built only from read-only, seller-scoped queries. **Assistant queries must not call `snapshot()`, which expires due orders (a write).** They use read-only SQL in a read-only transaction.
   - Numbers come from integer nano and are formatted with the existing exact GRAM formatter.
   - No model text is ever shown, except the transcript (labelled as heard).
5. **Instruction manipulation and unsupported actions** (refund, cancel, delete, "ignore instructions", other currencies) are refused, as in M8B.
6. **Microphone:** on only between an explicit Start and the end of the tail grace; off on every exit path.

### 3.5 Endpointing (backend is the only automatic stop)
- **Frame analysis:** 20 ms subframes. RMS in dBFS. The noise floor is estimated from the first 300 ms and then tracked slowly during non-speech.
- **What counts as speech:** a subframe with `rms ≥ max(floor + margin_db, abs_floor_dbfs)`. The worker tunes `margin_db` and `abs_floor_dbfs` on synthetic profiles and documents them.
- **Stop rules:**
  - stop after `silence_ms` (default **700**, configurable 400–1500) of non-speech that follows at least 200 ms of speech;
  - stop with NO_SPEECH after `no_speech_ms` (default 6000) with no speech;
  - hard maximum 30 s.
- **The frontend has no independent silence detector.** It keeps only the hard maximum as a safety net.
- **Batch STT (A/B) upload rule:** upload when the endpointer saw any speech, **or** the seller stopped manually with at least 300 ms of audio. Never decide by a fixed peak threshold.
- **Frontend capture:**
  - Frames delivered between Start and the ACK are buffered (at most 1.5 s, in order) and flushed after the ACK.
  - On a manual Stop, the frontend shows **Processing immediately** and keeps forwarding for a 250 ms tail grace. Then it closes the mic and sends `listen_stop`.
  - Frames that arrive after that are counted, not sent.

### 3.6 Capture diagnostics (evidence for §1)
- **`capture_stats.stats`, server side:**
  - frames and bytes: `frames`, `bytes`, `audio_ms`, `frame_bytes_min`, `frame_bytes_max`;
  - frame timing: `gap_ms_p50`, `gap_ms_max`;
  - levels: `rms_dbfs_p10`, `rms_dbfs_p50`, `rms_dbfs_p90`, `peak_dbfs_max`, `noise_floor_dbfs`;
  - speech and stop: `speech_ms`, `first_speech_ms`, `last_speech_ms`, `stop_reason` (0 tap, 1 silence, 2 no_speech, 3 max_duration, 4 max_bytes), `stop_ms`;
  - outcome: `uploaded` (0/1), `transcript_chars`;
  - comparison: `legacy_peak_speech_frames`, the number of frames the M8 peak rule would have called speech.
- **Client side** (frontend, on the companion): `pre_ack_frames_buffered`, `pre_ack_frames_dropped`, `tail_frames_sent`, `post_stop_frames_dropped`, `sdk_frames`, `sdk_frame_bytes_min`, `sdk_frame_bytes_max`.
- **Kit option `--capture-debug DIR`:** writes one stats JSON per session (no audio). With `--capture-wav` it also writes the session WAV, as mode-0600 files in the operator's own folder. Both are off by default, local only, and never sent anywhere.

### 3.7 Latency
`voice_metrics` keeps `eos_to_result_ms` (end of speech = the endpointer's `last_speech_ms`). The frontend shows `eos→visible` on the companion. The companion and the Ask Till Ready screen show the configured silence, for example `Stops after 0.7 s quiet`.

## 4. Conversation

- **Intent schema v3** (strict; Anthropic gets the anyOf dialect):
  - `intent`: `charge | query | navigate | refuse | unclear`;
  - `query`: QueryKind, or null;
  - `query_customer`: username, or null;
  - `spoken_customer`: the name as said, or null;
  - `refers_to_previous`: bool;
  - plus the M8B charge fields.
- **Short-lived context** (server, per connection):
  - the last query (kind and customer);
  - the context the client sent with `listen_start` (the shown customer and amount);
  - the time of the last turn.
- **How the context resolves follow-ups:**
  - "Actually, make that five" gives an amount-only proposal; the client merges it into the shown proposal.
  - "Show me those payments" gives PAYMENTS for the last query's customer (or a recent list).
- **Offline grammar** (free kit checklist, deterministic): the 8 example sentences from the request, plus unknown-name and alias cases.

**Aliases** (merchant-defined pronunciations):
- **Storage:** a seller-scoped file `aliases.json` (mode 0600, kit state folder, keyed by `seller_id`), **outside the ledger database: no schema change**.
- **Rules:** ASCII letters and spaces, at most 32 characters, unique within the seller, and not equal to another customer's username or first name, a navigation-table word, an action word or a number word.
- **Where they are used:** in resolution, in STT keyterms (when on) and in the model's roster data.
- **Managed with:** `python -m app.voice_aliases list|add|remove --database <mock.db> --customer <username> --alias "<text>"`.

## 5. Interface (frontend)

- **Home rows, in order:** `Ask Till`, `New Charge`, `Active Queue`, `History`, `Today Summary`, `System Status`.
  - The default focus rules are unchanged: Active Queue when alerts exist, otherwise New Charge.
  - Voice rows on other screens (added in M8B) are **removed**. Ask Till is the single entry point.
- **Ask Till states:** Ready, Listening, Processing, Answer, Charge proposal, Clarification, Error.
  - They use the existing renderer, line budget and companion mirror.
  - Charge proposal reuses the M8 proposal screen and Use → hub.
  - Clarification shows the candidates as a pick list, or "Say a customer name" with Speak Again.
  - Answer shows the title and up to 4 lines; Down pages the items, read-only.
- **Long press (designed, disabled):** `ASSISTANT_LONG_PRESS_ENABLED = false`.
  - When it is enabled later, after the input event has been verified on the simulator, a long press on any main screen opens Ask Till.
  - Never on the confirm, cancel, blocked or celebration screens, or on guard screens.
  - Double-tap stays native exit.

## 6. Work split (verified provider/model IDs; isolated worktrees from the contract commit)

| Role | Who | Files |
|---|---|---|
| Architecture, contract, integration, benchmark analysis, acceptance | Manager, `claudeAgent` / `claude-opus-5-5` | contract files, docs |
| Backend assistant, read-only queries, context, aliases, endpointer, capture lifecycle (backend **and** the frontend capture path), safety, eval set and bench | Worker, `claudeAgent` / `claude-opus-5-5` | `backend/**`; `g2-app/src/voice-audio.ts`; in `g2-app/src/flow-state.ts` only `sendVoiceAudioFrame`, `stopListeningInternal`, `startVoiceListen`, the voice timers and the native-capture helpers; capture tests |
| Ask Till interface, Home, states, answer and clarification rendering, companion parity, long-press design (disabled) | Argon, `antigravity` / `gemini-4-argon` | `g2-app/src/{types,ws-client,merchant-model,merchant-nav,merchant-lens,lens-view-model,main,companion-mirror}.ts`, `index.html`, the frame handlers in `flow-state.ts` (outside the worker's functions), UI tests |
| Exact-commit review after integration and fixes | A new Argon task | read-only |

## 7. Acceptance (after integration)

- **Automated:**
  - backend and frontend suites;
  - offline bench including assistant cases;
  - endpointer tests on synthetic profiles: quiet mic, noisy room, speech then silence, speech before the ACK, manual stop mid-word;
  - every unknown-name case yields a clarification and never the old customer;
  - no frame causes an order-mutating command;
  - answers equal fixture database values.
- **Free offline Mac checklist:** the typed assistant phrases through the real backend.
- **Controlled real-microphone checklist:** diagnostics on, three level conditions (quiet room, normal, background noise). It records `stop_reason`, levels and `eos→visible`, confirms or refutes E-1 to E-5 with data, and measures accuracy and latency on the preferred stack (Parakeet + Gemini 3.6 Flash). Paid steps are capped.
