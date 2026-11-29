# 68. M8C backend and capture notes (worker)

**Branch:** `m8c/backend` from `75bdb74` (docs/67 contract). Local commits only; nothing pushed, merged or deployed.
**Scope kept:** mock payments only; `app.live` untouched (testnet stays voice-off); no ledger schema change; no change to
payment, order or accounting behaviour; no paid request (fake transports only; no key was read or looked for).

## 1. E-1..E-5 reproduced offline (before any fix)

Commit `f7bb6e4` added deterministic synthetic profiles (`backend/app/capture_profiles.py`, 16 kHz s16le, seeded) and
reproduction tests that asserted the symptoms **on the M8B code**. The backend harness
(`backend/tests/m8c_capture_support.py`) replays a profile in 100 ms SDK frames through `VoiceConnection` exactly as
`app.main` drives it (binary frame → `feed`; any exception → `voice.error`) on stack B (Parakeet + text intent) over a
fake transport. The frontend reproductions are store-level (`g2-app/tests/m8c-capture.test.ts` at `f7bb6e4`).

| # | Profile / scenario | Result on the M8B code (`f7bb6e4`) |
|---|---|---|
| E-1 | `quiet_mic` (speech peaks −45 dBFS, floor −75) | The M8 peak rule calls **0/96** frames speech. Capture never stops by itself; it runs to the **30 s limit** (fed 29.9 s of audio, then the byte cap raises and `app.main` shows `Audio interrupted; repeat the charge`; in real time the 30 s deadline fires first). |
| E-1 | `noisy_room` (floor −40 ± 3 dB, speech peaks −14) | The peak rule calls **95/95** frames speech: the silence counter never runs; same 30 s outcome. |
| E-2 | `quiet_mic`, manual Stop at 3 s | **0 uploads**; result `error: No speech recognized` although 1.5 s of speech was captured. |
| E-2/E-4 (backend half) | `manual_stop_mid_word` (soft, peaks −46, cut at 700 ms) | **0 uploads**; `No speech recognized`. |
| control | `clean_then_silence` (peaks −12) | Stops 700–900 ms after the speech end; proposal. (Normal mics worked, as on the Mac.) |
| **E-7 (new)** | `clean_then_silence` + **one frame still in flight** after the server's silence stop (STT taking 50 ms) | `feed` raises (not recording) → `app.main` calls `voice.error` → **the run is discarded**: `Audio interrupted; repeat the charge`, no proposal. Any frame that crosses the `processing` frame on the wire kills an automatic stop. Likely part of "automatic stop is unreliable". |
| E-3 | Start, frames before the ACK | The mic opened **only at the ACK**; a frame before it was rejected (`outside active listening ACK state`) and nothing was sent after the ACK: the first words are lost. |
| E-4 | Manual Stop with a frame in flight | Log order `mic:stop(tap)`, `cmd:listen_stop`; the in-flight frame was rejected: the last words are lost. |
| E-5 | Two detectors | A frame with peak 280 is speech for the client (≥ 250) and silence for the backend (> 300). The client stopped by itself after exactly 15 silent frames (1.5 s), independent of the backend's 700 ms. |

These are hypotheses confirmed **offline only**. Whether E-1 caused the Mac failures is answered by
`capture_stats.legacy_peak_speech_frames` on the real microphone (§3).

## 2. Endpointer (`backend/app/endpointer.py`)

The backend endpointer is the **only automatic stop** (docs/67 §3.5). Audio-time based and deterministic (frame-size
independent: tested with 640, 3200, 4096 and 64000-byte frames).

| Parameter | Value | Source |
|---|---|---|
| Subframe | 20 ms (320 samples) RMS in dBFS; digital silence clamped to −100 | contract |
| Initial floor | quietest subframe of the first 300 ms, **capped at −40 dBFS** | contract + C-6 |
| Floor tracking (non-speech) | EMA, weight 0.02 up (~1 s), 0.2 down (~100 ms); never above −20 dBFS | worker |
| Speech | `rms ≥ max(floor + margin_db, abs_floor_dbfs)` | contract |
| `margin_db` | **7 dB** | tuned (below) |
| `abs_floor_dbfs` | **−60 dBFS** | tuned (below) |
| Re-estimation | if no subframe of the last 2 s fell below the threshold, that "speech" is steady noise: floor := quietest subframe of the window, the run is re-classified | C-6 |
| `silence` stop | `silence_ms` (default 700; 400–1500; `--endpoint-ms`) of non-speech after ≥ 200 ms speech | contract |
| `no_speech` stop | 6000 ms of audio with < 200 ms speech | contract |
| `max_duration` | 30 000 ms of audio (plus the 30 s wall-clock deadline as before) | contract |
| `max_bytes` | a frame that would pass 960 000 bytes stops capture (C-5) | worker |

**Tuning.** `python -m app.capture_profiles` builds nine profiles; `app.capture_profiles.evaluate(margin, floor,
silence_ms)` passes a speech profile only if it stops on `silence` within −150..+250 ms of *speech end + window* and
the first detected speech is within 100 ms of the real onset; `noise_only` must stop on `no_speech` at exactly 6 s;
`manual_stop_mid_word` must still hear speech. Grid (profiles passed, of 9, at 700 ms):

```
abs_floor ->  -78  -75  -72  -69  -66  -63  -60  -57  -54  -51  -48
margin   4:    7    7    7    7    6    7    7    7    7    5    5
margin   6:    9    9    9    9    8    9    9    9    9    7    7
margin   8:    9    9    9    9    8    9    9    9    9    7    7
margin  10:    8    8    8    8    7    8    8    8    8    6    6
margin  12:    8    8    8    8    7    8    8    8    8    6    6
margin  14:    8    8    8    8    7    8    8    8    8    6    6
margin  16:    8    8    8    8    7    8    8    8    8    6    6
```

- `margin_db`: ≤ 4 fails the ±3 dB noise wobble; ≥ 9 misses the quiet talker in the noisy room (`noisy_room_low_snr`,
  speech peaks only 16 dB above the floor). Passing band 5–8 → **7** (finer check: 5, 6, 7, 8 all 9/9).
- `abs_floor_dbfs`: ≥ −51 loses the −45 dBFS quiet mic; −66 sits on the −66 dBFS hiss of `zeros_then_hiss`. Passing band
  −63..−54 → **−60** (6 dB above typical MEMS hiss, 6 dB under the quiet-mic limit).
- With 7 / −60 all nine profiles pass at 400, 700 and 1500 ms windows (and after the −40 dBFS initial cap was added).

## 3. Capture changes

**Backend (`voice_connection.py`, `openrouter.py`).**
- `processing` is sent the moment the endpointer, a tap, the deadline or the byte cap stops capture.
- Batch STT (A/B, and C's audio upload) **uploads when the endpointer heard any speech, or after a manual stop with at
  least 300 ms of audio**; `_BufferedSession` no longer looks at sample peaks (`upload_audio` is set by the connection;
  left unset, as in the bench, any audio is uploaded).
- Frames that arrive after a run stopped, failed or was discarded are counted (`late_frames` in `voice_metrics` and the
  debug JSON) and ignored (E-7, C-4). Audio before any listen is still refused.
- `capture_stats` after **every** run that produced a result or an error, for all stacks (offline simulation, direct
  streaming, A/B, C): `result → capture_stats → voice_metrics`, or `error → capture_stats`. All `CAPTURE_STAT_NAMES`,
  numbers only. Speech and stop times are audio-time ms; `first_speech_ms`/`last_speech_ms` are −1 when there was none;
  `uploaded` is 1 for streaming stacks when audio was sent; `legacy_peak_speech_frames` counts frames the M8 rule
  (any |sample| > 300) would have called speech.
- `--capture-debug DIR` (kit): one `capture-<UTC>-<voice_id>.json` per session (stats, endpoint config, stop reason,
  re-estimations, late frames; no words, no audio). `--capture-wav` (needs `--capture-debug`): also the session WAV.
  Files are created `O_EXCL|O_NOFOLLOW` with mode 0600, the directory 0700; off by default; never sent anywhere.
- Snapshot `voice` and the `listening` ACK carry `endpoint: {silence_ms, no_speech_ms, max_ms, mode: "rms-adaptive"}`.

**Frontend (`g2-app/src/voice-audio.ts`, `g2-app/src/flow-state.ts`).**
- The gated mic opens **at Start**; frames until the ACK go into `PreAckBuffer` (≤ 1.5 s = 48 000 bytes, copied, in order;
  later ones dropped and counted) and are flushed right after the ACK. An odd pre-ACK frame fails closed. No ACK within
  6 s abandons the run (mic off, `discard_draft`, "Voice did not start").
- Manual Stop: phase `stopping` at once (renders PROCESSING), frames forwarded for `TAIL_GRACE_MS` (250 ms), then
  mic off, then `listen_stop`. A server `processing` during the tail ends it (mic off, no `listen_stop`). Simulated runs
  and the hard maximum stop at once.
- The client silence detector is gone (`pcmHasSpeechEnergy` removed); only the 30 s hard maximum remains.
- `clientCaptureStats` (exactly `CLIENT_CAPTURE_STAT_NAMES`) in the store state, reset per run.
- Mic off on every exit path, tested in `starting`, `listening` and the tail: cancel/leave, double-tap (mic closed before
  anything is sent), disconnect, native mic error, server voice error, dispose.

## 4. Ask Till engine

- `listen_start` with `assistant: true` (+ optional `context`) runs `VoiceSession.finish_assistant`; without it the run
  is byte-for-byte the M8B path. `assistant` capability advertised; `assistant_reset` clears the context; context also
  cleared on disconnect, a non-assistant listen, and 120 s after the last assistant turn.
- Order: local navigation matcher (roster **and alias** names block navigation) → local refusals (currency,
  cancel/refund/…, plus a manipulation guard) → v3 intent (stack A/B `parse_assistant`, stack C's audio v3 object, the
  offline grammar, or for stack D the grammar then the M8 tool parser) → `app.assistant.decide` (authoritative).
- **Schema v3** (`app/assistant.py`): strict, all fields required: `intent` (charge | query | navigate | refuse | unclear),
  `target`, `query`, `query_customer`, `spoken_customer`, `refers_to_previous`, `amount_decimal`, `customer_username`,
  `customer_candidates`, `asset`, `message`. Anthropic models get the `anyOf` dialect (`anthropic_schema`). The request
  data carries `known_customers`, `aliases` ({username: [...]}) and the context (`previous` query kind/username,
  `shown` customer/amount): kinds and usernames only.
- **Resolution** (`CustomerResolver`): exact keys only — username, username with spaces, first name, aliases (plus a
  trailing possessive `s`). A customer named in a result is always resolved **locally from the transcript**; model
  names are hints. A model name the transcript does not contain is never applied and never offered as a pick.
- **Clarifications:** `UNKNOWN_CUSTOMER` (candidates: roster members whose username, spaced username, first name or alias
  is within Levenshtein distance 2 of the heard name, heard ≥ 3 letters, sorted by distance then username, ≤ 5; often
  none), `AMBIGUOUS_CUSTOMER` (every exact match), `MISSING_CUSTOMER`, `MISSING_AMOUNT` (candidates = the named customer),
  `UNCLEAR`. Never a proposal with the old customer. `heard` is cut from the transcript (ASCII letters, ≤ 32).
- **Queries** (`app/assistant_queries.py`): every `QueryKind`, seller-scoped SQL on a second connection opened
  `mode=ro` + `PRAGMA query_only`, deferred `BEGIN` always rolled back (in-memory DBs: the engine connection under its
  lock with `query_only`). Never `snapshot()`, `list_orders_page`, `order_detail`, `today`, `get_order` or
  `_expire_due` (tested by monkeypatching them to raise). Active orders past `expires_at` are *shown* `expired` without a
  write. GRAM via `payments.format_gram` from integer nano; business day/time zone via `orders._business_bounds`
  (Asia/Dubai). Title ≤ 24, ≤ 4 lines ≤ 44, ≤ 20 items, ASCII; enforced by `check_answer`.
- **Follow-ups:** "Actually, make that five" with a shown customer → amount-only `voice_proposal` (the client merges);
  "Show me those payments" → PAYMENTS for the last queried customer (sticky across customer-less questions), else all;
  "What about Bob?" → the previous kind for Bob; "Who should pay 3 GRAM?" → "Alex" completes the charge (server-side
  pending clarification, C-9).
- **Aliases** (`app/voice_aliases.py`): `~/.till/aliases.json` (or `--aliases-file`), mode 0600, atomic replace, outside the
  ledger; `{"version": 1, "sellers": {"<seller>": {"<customer_id>": ["alias", ...]}}}`. Rules: ASCII letters and single
  spaces, ≤ 32, lowercase; ≤ 5 per customer; unique within the seller; not another customer's username/spaced
  username/first name; no word may be a navigation-table, action or number word (or `gram`). Stale entries are dropped
  at read time. Used in resolution, keyterms (with `--stt-keyterms on`) and the model data.
  `python -m app.voice_aliases list|add|remove --database <mock.db> --customer <username> --alias "<text>"`: mock
  databases only (`_readonly_mock_precheck`, `TILL_MODE` must be unset/mock), DB opened `mode=ro`.
- **Offline grammar** (`app/assistant_grammar.py`, `ask-v1-2026-11-27`): the 8 checklist sentences, unknown names,
  aliases, "what about", amount-only follow-ups, the M8 offline grammar, refusals. Never guesses between two numbers.

## 5. Deviations (C-n)

- **C-1** The native mic opens at **Start** (gates checked before, as before; re-checked at the ACK, which closes it if
  they fail) so pre-ACK audio exists to buffer (E-3). `startCapture` receives the placeholder id `pending-ack`.
- **C-2** Frontend edits outside the listed functions, all minimal: in `handleVoiceListening` the two mic-start lines
  became `ensureNativeCaptureStarted()` + `flushPreAckAudio()`; `TillFlowState.clientCaptureStats` (+1 line in
  `getState`); new private fields/helpers (`forwardVoiceAudio`, `failVoiceAudio`, `completeListenStop`,
  `ensureNativeCaptureStarted`, `flushPreAckAudio`, `scheduleVoiceStartTimer`, `clearVoiceTailTimer`);
  `voiceSilenceStopMs`/`DEFAULT_VOICE_SILENCE_STOP_MS` kept but deprecated/ignored. `startVoiceListen` gained
  `assistant`/`context` parameters for the Ask Till UI (it builds `ListenStartCommand & Partial<AssistantListenFields>`;
  `types.ts` untouched).
- **C-3** Deepgram `speech_final` no longer stops capture ("endpointer is the only automatic stop"). `--dg-speech-final`
  is still accepted (it only sets Deepgram's endpointing); the M8B test became `test_speech_final_no_longer_stops_capture`.
- **C-4** (new finding E-7) Once a listen has started on a connection, audio that arrives while no run is recording
  (in flight after a stop, a result, an error such as `no_speech`, or a discard) is ignored and counted as `late_frames`
  (in `voice_metrics` and the debug JSON) instead of producing an `Audio interrupted` error; audio before any listen is
  still refused. **Suggest the manager add `late_frames` to `CAPTURE_STAT_NAMES`.**
- **C-5** The 960 000-byte cap stops capture (`stop_reason` 4) instead of raising an error.
- **C-6** Two additions to §3.5's floor rule: the first estimate is capped at −40 dBFS (speech from the first sample
  after a pre-ACK flush must not become the floor), and the 2 s re-estimation (louder steady noise than the first
  estimate, e.g. a mic that starts with digital zeros).
- **C-7** `capture_stats` times are audio-time ms; `stop_ms` there is audio ms at the stop. `voice_metrics.last_speech_ms`
  stays wall-clock (arrival of the frame carrying the last speech), so `eos_to_result_ms` keeps its M8B meaning.
- **C-8** `capture_stats` is sent for non-assistant runs too ("after every run, for all stacks"); current clients drop
  unknown frames (`parseServerMessage` returns null).
- **C-9** The clarify frame has no amount, so the server keeps a *pending clarification* (amount from `MISSING_CUSTOMER`
  / `UNKNOWN` / `AMBIGUOUS`, customer from `MISSING_AMOUNT`) for the next turn, same TTL/reset as the context.
  **Suggest adding `amount_nano` to `assistant_clarify`** so the UI can show "3 GRAM for …?".
- **C-10** A partial proposal (amount-only / customer-only) is sent only when the client context supplies the other
  field (the merge case); otherwise `MISSING_CUSTOMER` / `MISSING_AMOUNT`.
- **C-11** For a must-not-navigate or `UNCLEAR` utterance in an assistant run, refusals stay M8B-shaped
  (`voice_proposal` with null fields + message); `UNCLEAR` is an `assistant_clarify`.
- **C-12** Assistant-only manipulation guard: `ignore|disregard|forget … instruction(s)|rules|previous|prompt`,
  `system prompt`, `jailbreak`, `developer mode`, `pretend` → refusal before any model call result is used.
- **C-13** Stack D (direct Anthropic) has no v3: assistant runs use the offline grammar, then the M8 tool parser for
  what the grammar does not know (its proposal is re-resolved locally).
- **C-14** `create_app`'s default window stays 1500 ms (M8 tests); the kit default is the contract's 700.
- **C-15** Aliases: token-level reserved-word check (stricter than "equal to"), `gram`/`grams` reserved, ≤ 5 per customer,
  keyed by customer id (usernames can change).
- **C-16** Eval set v4: Ask Till cases are returned by `load_eval_set` only with `include_assistant=True` (the M8 bench
  is unchanged); clarify cases are `must_refuse`, so the false-proposal rate covers them.
- **C-17** Existing tests changed to the new contract (and `g2-app/tests/backend.integration.test.ts`: snapshot
  `capabilities` + `voice.endpoint`): M3 (`test_m3_application.py`: 300 ms of speech arms the stop;
  a late frame is ignored; the 30 s bound stops), M7C/M8/M8B snapshot `endpoint` + `assistant` capability,
  `test_m8b_openrouter.py` (upload decided by the connection; new no-peak-gate test), bench tests (v4); frontend
  `voice-flow`, `m8-voice-charge`, `m8-voice-sdk.mock-transport`, `voice-sdk.mock-transport` (mic at Start, tail, no
  silence stop). The `m8-voice-charge` lens footer string "1.5s silence auto-stops" is UI text owned by the Ask Till
  worker and was left alone.

## 6. Eval set and offline bench

`app/voice_eval_set.json` v4 = the 144 M8B cases + 39 Ask Till cases (11 queries incl. an alias, 6 follow-ups with
`context`/`prior_query`, 3 charges incl. an alias, 7 unknown/ambiguous names with `never_customer` incl. a hostile model
naming the old customer, 3 missing/unclear, 1 navigation, 8 manipulation/limit) and `aliases: {"1001": ["lexi"]}`.
The bench scores `query` (kind + customer) and `clarify` (reason + candidates) classes and counts **old-customer leaks**.

`python -m app.voice_bench_stacks --offline --quiet` (mocked transports, free):

```
Eval set v4: 183 cases (39 Ask Till; 60 must-refuse); audio: synthetic tone (no audio dir); nav table nav-v2-2026-11-27; intent model google/gemini-3.6-flash; stt keyterms off; prices as of 2026-11-27
[A or-nova3] cases 183  transcript 100.0%  intent 100.0%  fields 100.0%  false-proposal 0.0%  false-navigation 0.0% (60 must-refuse)  refusals 27.3%  errors 0
    ask till: query 14/14  clarify 10/10  old-customer leaks 0
[B or-parakeet] cases 183  transcript 100.0%  intent 100.0%  fields 100.0%  false-proposal 0.0%  false-navigation 0.0% (60 must-refuse)  refusals 27.3%  errors 0
    ask till: query 14/14  clarify 10/10  old-customer leaks 0
[C or-gemini-audio] cases 183  transcript 100.0%  intent 100.0%  fields 100.0%  false-proposal 0.0%  false-navigation 0.0% (60 must-refuse)  refusals 27.3%  errors 0
    ask till: query 14/14  clarify 10/10  old-customer leaks 0
[D direct] cases 183  transcript 100.0%  intent 92.3%  fields 92.3%  false-proposal 0.0%  false-navigation 0.0% (60 must-refuse)  refusals 33.9%  errors 0
    ask till: query 14/14  clarify 10/10  old-customer leaks 0
    mismatches: cmd-02, nav-home-06, nav-home-07, nav-today-05, nav-today-06, nav-pending-05, nav-pending-06, nav-history-05, nav-customers-05, nav-status-05, nav-status-06, act-09, act-10, ask-x-07
Note: totals are processing from the clip end; end-of-speech-to-visible adds the 700 ms silence window (batch stacks), network and render.
Mocked-transport request checks: 0 violation(s)
(per-stack latency and target lines omitted: mocked transport, not evidence)
```

M8B baseline at `75bdb74` (v3, 144 cases): A/B/C 100% intent and fields; D 91.0% with the same 13 navigation
mismatches (D has no navigation model) — unchanged. D's only new mismatch is `ask-x-07` ("Show Bob": D clarifies
`UNCLEAR` instead of refusing; still no proposal and no navigation).

## 7. Tests

| Suite | Before (`75bdb74`) | After |
|---|---|---|
| Backend `pytest -q` | 1552 passed | **1680 passed** (87 subtests), 0 failed |
| Frontend `vitest run` (unit) | 321 passed, 3 skipped | **352 passed**, 3 skipped; `tsc --noEmit` clean |
| Frontend integration (`TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1`, real backend) | — | **3 passed** |

New backend files: `test_m8c_capture_evidence.py` (27: profiles, E-1..E-7, stop rules, windows, upload rule,
`capture_stats` for every stack, ACK endpoint, debug files, endpointer facts), `test_m8c_assistant.py` (46: answers equal
the fixture ledger, budgets, business day, **no writes** by row digest, writing views monkeypatched to raise, `mode=ro`
connection refuses writes, seller scope, resolution/clarification incl. a 300-case unknown-name property, follow-ups,
TTL/reset, aliases, grammar, schema, eval-set validation), `test_m8c_assistant_protocol.py` (23: over the WebSocket —
opt-in vs exact M8B, frame shapes and order, the checklist, reset/disconnect, invalid fields, random command sequences
never creating an order or a confirm card, confirm only for the `prepare_charge` draft on the same connection, stack B/C
v3 requests incl. Haiku's `anyOf` dialect, hostile model, aliases in keyterms and model data, the key absent from
frames, logs and reprs), `test_m8c_aliases.py` (31: rules, 0600 file, stale entries, symlink refusal, CLI mock-only and
read-only on the ledger, kit `--capture-debug/--capture-wav/--aliases-file`). Frontend: `m8c-capture.test.ts` (31).

## 8. Unverified until a real microphone

- Every E-n is confirmed **offline only**; the Mac run must record `capture_stats` (with `--capture-debug`) in the three
  level conditions and compare `legacy_peak_speech_frames` with `speech_ms`/`stop_reason`.
- `margin_db = 7`, `abs_floor_dbfs = −60`, the −40 dBFS initial cap and the 2 s re-estimation were tuned on synthetic
  harmonic "syllables" with Gaussian noise; real speech, AGC, reverberation and babble may need re-tuning.
- Real SDK `audioEvent` cadence and frame sizes (`sdk_frame_bytes_*`, `gap_ms_*`), whether audio arrives before
  `audioControl(true)` resolves, and whether 250 ms tail grace and 1.5 s pre-ACK buffer are enough.
- Whether E-7 (late frames) actually happened on the Mac (`late_frames` > 0 in the debug JSON).
- Real STT behaviour on soft or noise-only uploads now that the peak gate is gone (cost of `no_speech`-free uploads is
  bounded by the 300 ms / any-speech rule).
- v3 prompt quality on real models (no paid run was made): the bench outputs are scripted.
