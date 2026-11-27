# 61. M8B: OpenRouter voice and fast voice navigation (plan and interface contract)

**Baseline:** `c893512` (M8: reviewed application commit `d6df273`, plus a test-only fix and docs).

**Status:** approved by the user on 2026-11-27, being implemented. Everything is local, payments are mock, and the US$5 cumulative ledger is preserved. Not in scope: ZimaOS deployment, push, merge, the physical G2 microphone, payments, and Fable.

## 0. M8 Mac offline acceptance (user, 2026-11-27): PASS

| Check | Result |
|---|---|
| Voice prefilling, corrections, partial updates (O-2, O-3, O-5, O-7) | PASS |
| Over-limit refusal and "send it" refusal (O-6) | PASS |
| Explicit confirmation with Discard focused (O-4) | PASS |
| Mock payment `TILL-D4AUGBCM5A6S`: 3 GRAM to @alex, PAID, mock Telegram receipt | PASS |
| New payment problems | none |

Live AI (M8 Part C, V-0 to V-12) has not been run. The existing Deepgram + Claude implementation stays as the fallback ("stack D").

## 1. Verified provider facts (2026-11-27)

These come from OpenRouter's public `GET /api/v1/models` catalog and documentation, and from Google's model and pricing pages. No key was used, and nothing was billed.

### 1.1 OpenRouter speech-to-text

- **Endpoint:** `POST https://openrouter.ai/api/v1/audio/transcriptions`.
  - **JSON form:** `{model, input_audio:{data:<base64, raw bytes not a data URI>, format:"wav"}}`, plus optional `language`, `keyterms` (string array; "only some providers support it"), `prompt`, `temperature`, `response_format` (`json` or `verbose_json`) and `provider`.
  - **Multipart form:** OpenAI-compatible, also accepted.
- **Response:** `{text, usage:{seconds, input_tokens, output_tokens, total_tokens, cost}}`, where `usage.cost` is in USD.
- **Errors:** `{error:{code, message}}` with codes 400/401/402/403/404/429/502. Failed generations are not billed.
- **Upload only:** OpenRouter transcription is a one-shot upload of recorded audio. No streaming, websocket or SSE transcription is documented, even for the model named "streaming". The audio is therefore sent only after end of speech is detected.
- **Deepgram options:** `provider.options` accepts only `punctuate`, `diarize`, `smart_format` and `detect_language`. Deepgram `numerals` and `keywords` are not passed through, and `keyterms` support for Deepgram is undocumented, so it must be measured.
- **Limits:** 25 MB per request, and a 60 s upstream timeout.

| Approach | Model slug | Catalog price | Providers |
|---|---|---|---|
| A | `deepgram/nova-3` | US$0.0000717/s (≈ $0.0043/min) | Deepgram |
| B | `nvidia/parakeet-tdt-0.6b-v3` | US$0.0000167/s (≈ $0.001/min) | Prime Intellect, Together ($0.000025/s) |

### 1.2 Intent models (text) on OpenRouter

All support `structured_outputs`, `response_format`, `tools` and `tool_choice`.

| Slug | Input / output per M tokens | Role |
|---|---|---|
| `anthropic/claude-haiku-5.5` | $0.10 / $0.50 | Default fast intent model for A and B |
| `google/gemini-3.5-flash-lite` | $0.30 / $2.50 | Second fast intent candidate |

### 1.3 Approach C: Gemini 3.6 Flash with audio input

- **Slugs:** `google/gemini-3.6-flash` on OpenRouter; Google's own ID is `gemini-3.6-flash`, marked Stable.
- **Inputs:** text, image, video, file and **audio**.
- **Price on OpenRouter:** $0.75/M for input including audio, and $3.75/M for output.
- **Google pricing:** promotional through 2026-12-31; from 2027-01-01 it becomes $1.50 / $7.50.
- **Thinking levels:** minimal, low, medium (the default) and high. There is no "off".
- **Audio in chat completions:** a content part `{"type":"input_audio","input_audio":{"data":<base64>,"format":"wav"}}`. Structured outputs use `response_format: {type:"json_schema", json_schema:{name, strict:true, schema}}`.
- **Live API:** not supported for 3.6 Flash, so this is also upload-only.

### 1.4 Approach D: the existing stack (baseline and fallback)

- Direct Deepgram `nova-3` **streaming** websocket, with keyterms and numerals.
- Direct Anthropic `claude-haiku-5-5` or `claude-opus-5-5`.
- This is the only streaming stack, so live transcript text appears while the seller speaks.

### 1.5 OpenRouter key and spend controls

- `GET /api/v1/key` returns `usage` and `limit_remaining`. A key can carry its own credit limit, set in the dashboard.
- Every chat and transcription response includes `usage.cost` in USD.
- Provider preferences: `data_collection:"deny"`, `require_parameters:true` (for structured outputs), `allow_fallbacks` and `zdr`.

**Not verified until the paid benchmark:**
- real latency and accuracy;
- whether Deepgram honours `keyterms` through OpenRouter;
- whether Parakeet providers accept 16 kHz mono WAV;
- whether `usage.cost` is present on every response. If it is missing, the request stays charged at its worst case.

## 2. Architecture

```
mic PCM (16 kHz s16le) --> VoiceConnection (unchanged gate, limits, silence endpoint)
   --> TranscriptionProvider
         streaming: DeepgramDirect (D)
         batch:     OpenRouterSTT(nova-3 | parakeet) (A/B): buffer, then WAV upload at stop
         audio-LLM: GeminiAudioIntent (C): transcript and intent in one call
   --> transcript (final)
   --> 1. LocalNavigationMatcher (deterministic, no network)  --> voice_navigate
   --> 2. Intent parser (LLM, strict schema)                  --> voice_proposal | voice_navigate | refusal
   --> 3. Local validation (authoritative, unchanged rules)  --> frame to the glasses
```

- **Stack selection:** chosen once at kit start (`--voice-stack`), never by the client. Without live flags, the offline simulation path is unchanged.
- **Navigation without an LLM call:** a transcript that matches the navigation table exactly is answered locally and never reaches an LLM. Approach C still pays for its audio call, because it has no transcript before then; measuring that cost is part of the benchmark.
- **The LLM proposes only:**
  - Its output is a strict JSON object with an `intent` enum: `charge`, `navigate`, `refuse` or `unclear`.
  - `navigate` targets are restricted to the enum in §3.
  - Nothing it returns is executed. Local validation (the M8 rules: a roster-only customer, 0 < amount ≤ 20 GRAM, the GRAM asset, at most 5 candidates) produces the frame, or a refusal.
- **Endpointing:**
  - Batch stacks (A/B/C) send audio only after the stop trigger, so the silence window adds directly to perceived latency.
  - The silence window becomes a kit parameter (`--endpoint-ms`, default 700, allowed 400–1500; M8 used a fixed 1500).
  - D may also stop on Deepgram `speech_final`.
  - A manual tap-to-stop always works.

## 3. Interface contract (backend ⇄ frontend)

The M8 frames, gates and `confirm` rules are unchanged unless stated otherwise.

**C-1. Capability.** The snapshot `capabilities` gains `"voice_navigate"`. Its `voice` object gains:
- `stack` (`"offline"|"or-nova3"|"or-parakeet"|"or-gemini-audio"|"direct"`);
- `endpoint_ms` (int);
- `live_configured` (as before).

A frontend without `voice_navigate` in the capabilities must never expect a navigate frame.

**C-2. New server frame**, sent instead of `voice_proposal` for a navigation result:

```json
{"type":"voice_navigate","voice_id":"<id>","transcript":"<≤500 chars>",
 "target":"HOME|TODAY|PENDING|HISTORY|CUSTOMERS|STATUS","simulation":true|false}
```

- Exactly one of `voice_proposal`, `voice_navigate` or `error` (stage `voice`) ends a run. It is followed by `voice_metrics`.
- `target` must be one of the six enum strings; anything else is a protocol error, and the frontend ignores the frame.
- Target to screen:

  | Target | Screen |
  |---|---|
  | HOME | HOME_DASHBOARD |
  | TODAY | DAILY_SUMMARY |
  | PENDING | ACTIVE_ORDER_QUEUE |
  | HISTORY | HISTORY_LIST |
  | CUSTOMERS | the customer list (CUSTOMER_SELECT, view only until the seller taps a customer, which only sets the form's customer) |
  | STATUS | SETTINGS_STATUS |

**C-3. Local navigation table** (backend, deterministic):
- **Matching:**
  - Lowercase the transcript and strip punctuation.
  - Remove leading politeness and filler words (`please`, `can you`, `could you`, `hey till`, `ok`, `now`).
  - Remove leading verbs (`show`, `show me`, `open`, `go to`, `take me to`, `switch to`, `back to`) and possessives (`my`, `the`).
  - Then require the **whole** remainder to equal a phrase in the target's list.
- **Never navigation:** an utterance that contains a number (digit or number word), a known customer username or first name, or any of `charge bill send pay confirm cancel refund delete approve discard`. It always goes to the intent parser.
- **Phrase lists:** versioned, at least 8 phrases per target, including:
  - HOME: "home", "go home", "main menu"
  - TODAY: "today's sales", "today", "sales today", "daily summary"
  - PENDING: "pending payments", "pending", "active orders", "open orders", "queue"
  - HISTORY: "payment history", "history", "past payments", "recent payments"
  - CUSTOMERS: "customers", "customer list"
  - STATUS: "system status", "status", "settings"

**C-4. Charges and corrections.** Charges keep using `voice_proposal`, unchanged, with the M8 merge rule: stated fields overwrite and unstated fields keep their value. "Change it to five grams" yields amount only. "Actually, charge Maria" yields customer only, or the candidate list when the name is ambiguous. The intent prompt must say that a bare correction states only the field it changes.

**C-5. Refusals are unchanged.** Any utterance asking to send, confirm, pay, cancel, approve, discard or refund is answered with the M8 refusal (an `error` frame at stage `voice` with a seller-safe message). It is never mapped to navigation or to any action.

**C-6. Metrics.** `voice_metrics.metrics` gains these fields (milliseconds from the run's `start`, numbers ≥ 0):

| Field | Meaning |
|---|---|
| `last_speech_ms` | The last frame above the speech threshold, which stands in for end of speech |
| `stop_ms` | The stop trigger |
| `stt_ms` | Transcription time |
| `intent_ms` | 0 when matched locally |
| `result_ms` | The result frame was sent |
| `eos_to_result_ms` | `result_ms − last_speech_ms` |
| `path` | 0 = local navigation, 1 = LLM, 2 = audio LLM (a number keeps the metrics map numeric) |
| `cost_usd_micro` | Integer micro-USD actually settled for this run |

`stack` is reported in the snapshot, not here. The frontend records when the result is **visible** (render committed) and shows `eos→visible` on the companion (`eos_to_result_ms` + client delta).

**C-7. Frontend application rules (safety):**
- `voice_navigate` is applied only when:
  - its `voice_id` is the active run's;
  - the voice phase is `processing`;
  - the seller is still on the voice screen.

  Otherwise it is dropped (stale).
- Navigation uses the existing route function, so the existing guards apply: unpaired, origin and offline guards still win.
- Navigation never clears the New Charge form selection (customer and amount), and voice never starts from CONFIRM_CHARGE, CANCEL_CONFIRM, CONFIRM_BLOCKED, PAID_CELEBRATION or a guard screen. A prepared draft therefore cannot be lost silently. If the frontend design ever lets voice start while `awaitingPrepare` is true, it must first show an explicit "Leave New Charge?" step with Stay focused.
- No frontend code path turns any voice frame into `prepare_charge`, `confirm`, `cancel_order` or `discard_draft` of an order draft. Ending the voice session itself is the only discard voice may do.
- Double-tap stays native exit (the mic closes first). Long press and native menus stay disabled.

**C-8. Keys.** The OpenRouter key lives only in a 0600 file on the Mac, read once by the backend kit (`--openrouter-key-file`), and is never sent to the frontend, logged or placed in an error. The frontend contains no provider names, URLs or keys.

## 4. Spend control (US$5 cumulative, preserved)

- **Same ledger:** `~/.till/voice-bench-ledger.json` keeps every earlier entry. The new providers use the same reserve-then-settle rule.
- **Reserve:** before each paid request (OpenRouter transcription, OpenRouter chat, direct Claude), the worst case is computed from catalog prices × (audio seconds, input estimate + `max_tokens`) and reserved.
- **Settle:** after the request, the entry is settled from `usage.cost` (OpenRouter) or token usage (Anthropic). A missing `usage.cost` stays charged at its worst case.
- **No retries.** A run's `--budget-usd` cap also applies.
- **Deepgram direct** (D) remains covered by its own free credit and is recorded as US$0.

**Expected cost of one full benchmark** (≈100 clips × 4 stacks): ≈ $0.02 (A transcription) + $0.005 (B) + ≈ $0.10 (C) + ≈ $0.03 (Haiku intents) + D Haiku ≈ $0.01, so **≈ $0.20**, well inside the cap.

## 5. Benchmark design

- **Eval set v3:**
  - the 70 M8 charge cases;
  - ≥ 36 navigation cases, 6 per target, with paraphrases;
  - ≥ 12 navigation-like must-not-navigate cases (e.g. "show me Bob's payment", "cancel pending payments", "send today's sales");
  - ≥ 10 context corrections, each with a `prior` hub state;
  - ≥ 10 multi-turn "actually …" cases.

  Every case is labelled `expect.intent`.
- **Audio:** the kit generates clips on the Mac for free with macOS `say` (16 kHz LEI16 WAV) from the case text. These are synthetic voices and are labelled as such. The seller can add their own recorded clips (`s bench-record`).
- **Measured per stack, on the same clips:**
  - transcript WER-lite (exact normalized match);
  - intent accuracy;
  - field exact match;
  - false-proposal and false-navigation rates on must-refuse cases;
  - refusal rate;
  - p50/p90 of `stt_ms`, `intent_ms` and `eos_to_result_ms`, at a stated endpoint setting;
  - cost from `usage.cost`.
- **Latency targets** (navigation < 1 s, charge < 2 s, from end of speech to visible result):
  - Each is reported as **met / not met** with p50/p90 for each stack.
  - Benchmark processing latency and the live simulator (which adds endpointing, render and network) are reported separately.
  - No target is claimed without measured evidence.

## 6. Work split

| Role | Who | Isolation |
|---|---|---|
| Architecture, contract, integration, acceptance | Manager (Claude Opus 5.5, `claudeAgent`/`claude-opus-5-5`) | main checkout |
| Provider abstraction, OpenRouter STT/LLM/audio, navigation matcher, ledger, metrics, benchmark harness, kit flags | Worker: `claudeAgent` / `claude-opus-5-5` | worktree from the contract commit; backend only |
| Voice navigation UX and frontend (C-1, C-2, C-6, C-7), entry points, tests, renderer dump | Argon: `antigravity` / `gemini-4-argon` | worktree from the contract commit; `g2-app` only, plus a design doc |
| Fresh exact-commit review of the integrated commit | a new Argon task (`antigravity` / `gemini-4-argon`) | read-only on the integrated SHA |

## 7. Acceptance (after integration)

- **Automated:**
  - frontend and backend suites;
  - offline benchmark (zero false proposals and zero false navigations on must-refuse cases in the offline and mocked pipelines);
  - provider failure tests (401/402/403/429/5xx, timeout, malformed JSON, schema violation, unknown target, missing `usage.cost`);
  - stale results (discard, a new start, leaving the voice screen while a provider is slow);
  - a key never appears in a log, frame, error or repr.
- **Mac, offline:** navigation by typed phrases through the voice panel, form preservation across voice navigation, refusal of "send/confirm/cancel" phrasing.
- **Mac, paid** (after Part B key setup): `s bench-audio`, then `s bench-stacks` (A–D), then live simulator runs on the best stack and on D.
