# 62. M8B backend notes (OpenRouter stacks, local navigation, voice_navigate, spend, stack bench)

**Status:** backend implemented and tested **offline only**, on branch `m8b/voice-backend` (from `0500c5c`).
- No OpenRouter, Deepgram or Anthropic request was made, and no key was read.
- No ZimaOS change, deployment, push, merge or payment was made.
- `g2-app` and `app.live` were not modified.

**Spec:** [docs61](61-m8b-openrouter-voice-and-navigation-plan.md), contract C-1 to C-8.

**Tests:** the full backend suite gives **1487 passed** (1276 before, plus 211 new) and 87 subtests passed.

## 1. What was built

| Module | Contents |
|---|---|
| `app/voice_intent.py` (new) | `LocalNavigationMatcher` (C-3) and its versioned phrase tables; the never-navigation guard `navigation_allowed`; the deterministic `local_precheck` refusals; `INTENT_SCHEMA` / `AUDIO_INTENT_SCHEMA`; `validate_intent_output` (the local authority); `IntentResult`; the shared system prompts |
| `app/openrouter.py` (new) | `HttpxTransport` (one shared keep-alive client); `OpenRouterClient` (headers, error mapping, timeout, spend); `wav_wrap` / `read_wav_strict`; `OpenRouterTranscriptionAdapter` (A/B); `OpenRouterIntentParser` (A/B text intent); `GeminiAudioIntent` (C); `AudioIntentOnlyParser`; the factories `OpenRouterSTTFactory` / `GeminiAudioFactory`; prices dated 2026-11-27 |
| `app/voice_spend.py` (new) | `SpendGuard`: reserve-then-settle over the **existing** `SpendLedger`, plus an optional run budget. Also `usd_to_nano` for `usage.cost` |
| `app/voice.py` | `VoiceSession.finish` resolves in a fixed order (below) and returns a `voice_navigate` or `voice_proposal` frame. Its metrics gain `intent_ms`, `path`, `cost_nano` and `local_match` |
| `app/voice_connection.py` | C-6 metrics; a configurable silence window (`endpoint_ms`); an opt-in Deepgram `speech_final` stop; roster opt-in (`wants_roster`) for stack C; the stack C pre-parsed intent hand-off |
| `app/main.py` | Capability `voice_navigate`; snapshot `voice.stack` and `voice.endpoint_ms`; `create_app(voice_stack=, voice_endpoint_ms=, voice_stop_on_speech_final=)`, all validated |
| `app/voice_kit.py` | `--voice-stack`, `--openrouter-key-file`, `--intent-model`, `--endpoint-ms`, `--stt-keyterms`, `--dg-speech-final` |
| `app/voice_bench.py` | The ledger keeps format version 1, with additive per-entry metadata. `LedgeredChargeParser.parse_metered` reports D's cost. The eval-set loader accepts v3 |
| `app/voice_bench_stacks.py` (new) | The A/B/C/D stack benchmark: offline over mocked transports, or paid over `--audio-dir` clips. Also `--write-say-manifest` |
| `app/voice_eval_set.json` | Eval set **v3**: 144 cases |

### 1.1 Resolution order (one place: `VoiceSession.finish`)

1. **Local navigation matcher.** It runs on the final transcript, with no network. For stack C it runs on the transcript the audio model returned. A match produces `voice_navigate`, and no intent model is called (for A/B/D).
2. **Otherwise, the intent source:**
   - stack C: the pre-parsed audio intent;
   - stacks A/B: `parser.parse_intent` (the OpenRouter text intent);
   - stack D and offline: the M8 `parser.parse` / `parse_metered` (`ClaudeChargeParser`, `OfflineChargeParser`).
3. **Local validation, which is authoritative.**
   - Charge fields go through M8 `extract_proposal`: roster-only usernames, 0 < amount ≤ 20 GRAM, GRAM only, at most 5 candidates. They then pass the unchanged `VoiceSession._validated`.
   - `navigate` must name one of the six targets **and** pass `navigation_allowed`. This is re-checked in `VoiceSession` for any parser.
   - `refuse` and `unclear` become the M8 refusal: a null `voice_proposal` with a fixed message.

Nothing a model returns is executed. `confirm` still accepts only the `prepare_charge` draft stored on the same connection; this is re-tested for a navigate `voice_id`.

### 1.2 Why stack C plugs in as an STT adapter whose session carries the intent

`GeminiAudioIntent` implements the unchanged adapter interface: `start(fmt, on_event)` returns a session with `feed`, `finish`, `close` and `metrics`.
- **At `finish`:**
  - It makes one upload: a WAV `input_audio` part plus strict JSON.
  - It structurally checks the object (exact keys and types).
  - It emits one final `TranscriptEvent` carrying the model's transcript.
  - It stores the remaining intent fields as `session.intent_output`.
- **In `VoiceConnection`:** it passes `intent_output` to `VoiceSession.finish(preparsed)`. That runs the matcher on the transcript first, then `validate_intent_output`, the same authority as the text parser.
- **Why this design:**
  - `VoiceConnection` stays the single gate. Byte limits, the silence window, the 30 s cap, generation and stale checks, and frame ordering are reused rather than duplicated in a "combined stage".
  - The transcript still flows through `VoiceSession.accept`, with its length limit and the `transcript` frame.
  - The model output is treated exactly like any other untrusted intent.
  - `TranscriptEvent`, a manager-owned contract, is unchanged.
- **The parser slot.** Stack C's parser slot holds `AudioIntentOnlyParser`. It is non-simulated, so the live gate is satisfied, and it refuses any text parse, so a missing pre-parse fails closed.

## 2. Exact models and request parameters

All requests are `POST`, JSON, with **one fixed client timeout of 7.0 s** and **no retries**.
- **Other client settings:** no redirects, `trust_env=False`, and a response cap of 256 KiB.
- **Headers (exactly these):** `Authorization: Bearer <key>`, `Content-Type: application/json` and `X-Title: Till voice kit`.
- **The key** is never in a body, `repr`, exception, log, frame, ledger or metric. This is tested with a sentinel key.

| Stack | Endpoint | Model slug | Body (besides model) |
|---|---|---|---|
| A | `https://openrouter.ai/api/v1/audio/transcriptions` | `deepgram/nova-3` | `input_audio:{data:<base64 WAV>, format:"wav"}`, `language:"en"`, `keyterms:[…]` (only with `--stt-keyterms on`), `provider:{data_collection:"deny"}` |
| B | same | `nvidia/parakeet-tdt-0.6b-v3` | same |
| A/B intent | `https://openrouter.ai/api/v1/chat/completions` | `anthropic/claude-haiku-5.5` (default) or `google/gemini-3.5-flash-lite` | see below |
| C | `https://openrouter.ai/api/v1/chat/completions` | `google/gemini-3.6-flash` | see below |
| D | Deepgram `wss://api.deepgram.com/v1/listen` and Anthropic Messages | `nova-3` and `claude-haiku-5-5` / `claude-opus-5-5` | unchanged M8 |

**A/B intent request.**
- **Messages:** `messages:[system, user]`. The user content is the JSON `{transcript, known_customers}`.
- **Response format:** `response_format:{type:"json_schema", json_schema:{name:"till_voice_intent", strict:true, schema:INTENT_SCHEMA}}`.
- **Provider:** `provider:{require_parameters:true, data_collection:"deny"}`.
- **`max_tokens`:** 256 for Haiku, 512 for Flash-Lite.
- **Reasoning:** Flash-Lite gets `reasoning:{effort:"minimal"}`. Haiku gets **no** reasoning field.
- **Not sent:** temperature and other sampling parameters.

**C request.**
- **Messages:** the user content is `[{type:"text", text:{known_customers}}, {type:"input_audio", input_audio:{data, format:"wav"}}]`.
- **Response format:** strict `AUDIO_INTENT_SCHEMA`, which is `transcript` plus the intent fields.
- **`max_tokens`:** 1024.
- **Reasoning:** `reasoning:{effort:"minimal"}`.
- **Provider:** `provider:{require_parameters:true, data_collection:"deny"}`.

**Reasoning choice (from OpenRouter's public reasoning-tokens page, read 2026-11-27).**
- `reasoning.effort` accepts `max|xhigh|high|medium|low|minimal|none`.
- For Gemini 3, OpenRouter maps effort directly to Google's `thinkingLevel` (minimal, low, medium, high).
- Gemini 3.x has no "off" (docs61 §1.3). `minimal` is therefore the lowest documented level.
- Reasoning tokens are billed as output and, "on most providers", count against `max_tokens`.

**Schema.** `INTENT_SCHEMA` sets `additionalProperties:false` and makes every field required:
- `intent` enum `charge|navigate|refuse|unclear`;
- `target` `["string","null"]` with enum `HOME|TODAY|PENDING|HISTORY|CUSTOMERS|STATUS|null`;
- `amount_decimal`, `customer_username` and `message` as `["string","null"]`;
- `customer_candidates` as `string[]`;
- `asset` enum `GRAM`.

**Prompt.** It says that a bare correction states only the field it changes (C-4). It also says that navigation never names a customer or a number.

**Responses.**
- **STT:** `{text, usage{cost}}`.
- **Chat:** exactly one `choices[0]`, with `finish_reason` `stop` (`length` gives "ran out of output budget", `content_filter` gives "refused") and `message.content` as a JSON string.

**Error mapping.** Each case produces a fixed `VoiceError` text. Provider text is never echoed.

| Condition | Message |
|---|---|
| 400, 413, 422 | "Voice provider rejected the request" |
| 401 | "Voice provider rejected the key" |
| 402 | "Voice provider credit exhausted" |
| 403 | "Voice provider refused the request" |
| 404 | "Voice model unavailable" |
| 408 or timeout | "Voice provider timed out" |
| 429 | "Voice provider is busy; try again" |
| 5xx, other statuses, transport errors, a 200 response containing `error` | "Voice provider unavailable" |
| Malformed JSON, wrong shapes, a schema violation | "Voice provider returned an invalid response" |

## 3. Navigation, refusals, metrics, endpointing

**Matcher.** The table version is `nav-v1-2026-11-27` (raised to `nav-v2-2026-11-27` by the manager after review; see docs/64 §3), with 9 to 10 phrases per target (all docs61 phrases are included).
- **Normalisation:** lowercase; apostrophes removed (`today's` becomes `todays`); other punctuation becomes a space.
- **Stripping:** leading fillers are stripped (`hey till`, `can you`, `could you`, `please`, `okay`, `ok`, `now`), then verbs (`take me to`, `show me`, `switch to`, `back to`, `go to`, `show`, `open`), then possessives (`my`, `the`).
- **Matching:** the remainder must equal a phrase **in full**. It is checked before every stripping step (see B-6).
- **Guard:** it refuses navigation whenever the utterance contains any of:
  - a digit or a number word;
  - a roster username, first name, or spaced username (including a possessive or trailing "s", so `bob's` and `bobs` count);
  - an action word or its inflection: charge, bill, send, pay, paid, confirm, cancel, refund, delete, approve, discard or void.

  `payment(s)` is deliberately not an action word.
- **Coverage:** the offline simulation path uses the same matcher, so typed phrases in the Mac offline panel produce `voice_navigate` for free.

**Refusals.**
- **Without any model call:**
  - currency words (M8);
  - `cancel`, `refund`, `delete`, `approve`, `discard`, `void` and their inflections.
- **From the model:** `refuse` and `unclear` produce the M8 refusal, a null proposal with the fixed `MSG_INTENT` or `MSG_UNCLEAR`.
- **Send/confirm/pay phrasing** can never navigate. A charge with "send it" keeps the M8 behaviour of a form proposal (B-2).

**Frames.**
- `voice_navigate` is `{type, voice_id, transcript, target, simulation}`, with exactly these keys (tested).
- One result frame ends a run, followed by `voice_metrics`.
- Generation checks drop stale results after a discard, a new `listen_start`, `prepare_charge` or a close. All of these are tested with a slow provider.

**Metrics (C-6).**
- **Fields:** `last_speech_ms`, `stop_ms`, `stt_ms`, `intent_ms`, `result_ms`, `eos_to_result_ms`, `path` and `cost_usd_micro`, all numeric and ≥ 0.
- **What they measure:**
  - `stt_ms` is the duration of `session.finish()`: the upload for A/B, the single audio call for C, and the Finalize flush for D.
  - `cost_usd_micro` is ⌈(the STT session's settled nano-USD + the parser's settled nano-USD) / 1000⌉.
- **M8 metrics are kept:** `capture_ms`, `parse_ms`, `proposal_ms`, `first_transcript_ms`, `final_transcript_ms` and `stt_*`.

**Endpointing.**
- The silence window is `endpoint_ms`, 400 to 1500. The default is 700 in the kit and 1500 in `create_app`/`VoiceConnection`, the M8 value used by `app.live` and the existing tests.
- Stops are measured in PCM bytes: 32 per ms.
- **Stack D speech_final stop** (`--dg-speech-final on`, default off):
  - Deepgram's `endpointing` is set to `endpoint_ms`.
  - `VoiceConnection` also stops on the first non-empty final `speech_final` result after local speech.
  - It is simple: one condition in `on_event`, after the transcript is accepted.
  - It is opt-in so that the default `direct` stack keeps M8 behaviour (B-10).

## 4. Spend (docs61 §4)

**Ledger.** It is the same file (`~/.till/voice-bench-ledger.json`) and still format **version 1**.
- **OpenRouter entries** add `provider`, `kind` (`stt`, `intent` or `audio_intent`), `audio_ms` and `cost_source` (`usage.cost` or `missing`).
- **Compatibility:**
  - M8 ledger files load unchanged and are not rewritten on load.
  - M8 code can still read M8B ledgers.
  - The US$5.00 cumulative cap is fixed; `SpendGuard` refuses a cap above it.

**Reserve before every paid request.** Prices are constants dated 2026-11-27.

| Model | Price |
|---|---|
| nova-3 | 71 666.7 nano-USD/s |
| parakeet | 25 000 nano-USD/s (Together, the most expensive provider) |
| `anthropic/claude-haiku-5.5` | $0.10 / $0.50 per M tokens |
| `google/gemini-3.5-flash-lite` | $0.30 / $2.50 per M tokens |
| `google/gemini-3.6-flash` | $0.75 / $3.75 per M tokens, audio input included |

How the worst case is computed:
- **STT:** whole audio seconds, at least 1.
- **Chat:** (request bytes excluding the base64 audio + 512) input tokens, plus 64 audio tokens per second (twice Gemini's documented 32), plus `max_tokens` output, plus a 1024-token margin when a reasoning field is sent.

**Settle.**
- The entry settles from `usage.cost`, converted exactly with `Decimal` and rounded up.
- A missing, invalid or implausible (> $1) `usage.cost` keeps the entry at its worst case.
- A request that fails or is cancelled after reservation also keeps its worst case.

**Refusal.** Every paid call is refused when:
- the ledger is unreadable, the wrong version, locked or not writable;
- the worst case exceeds the remaining cap or the run budget.

The ledger is opened per operation and never held across an await.

**Composition.** A real transport without a `SpendGuard` is refused by `OpenRouterClient`. The kit always composes one on the default ledger.

## 5. Kit

```text
python -m app.voice_kit serve --database <mock.db> [--endpoint-ms 700]
  # direct (default, = M8):
  --enable-live-voice --authorize-paid-api --verified-audio-format \
  --claude-model claude-haiku-5-5|claude-opus-5-5 --deepgram-key-file F --claude-key-file F [--dg-speech-final on|off]
  # OpenRouter:
  --enable-live-voice --authorize-paid-api --verified-audio-format \
  --voice-stack or-nova3|or-parakeet|or-gemini-audio --openrouter-key-file F \
  [--intent-model anthropic/claude-haiku-5.5|google/gemini-3.5-flash-lite] [--stt-keyterms on|off]
```

- **Key files:** the OpenRouter key file follows the same rules as the existing key files: regular file, no symlink, owned by the user, mode 0600, the same inode by `fstat`, non-empty, ≤ 4 KiB, no whitespace.
- **Keys read per stack:** only that stack's keys are read.
- **Validation before any read or write:** a missing gate, an option for another stack, or an out-of-range `--endpoint-ms` is refused before any key is read or any byte is written.
- **Payments:** mock database only, as before.

## 6. Benchmark (`python -m app.voice_bench_stacks`)

**Eval set v3 (144 cases).**
- the 70 M8 cases, each now labelled `expect.intent`;
- 37 navigation cases (6 to 7 per target, half of them paraphrases that need the model), plus `cmd-02` relabelled (B-12) and 2 "actually, go/show …" cases. That makes **40 `navigate` expectations**;
- **15 must-not-navigate** cases, 12 of which script a *hostile* model `navigate` that the guard must block;
- **11 context corrections** with `prior`;
- **11 "actually"** cases.

There are 42 must-refuse cases in total. All transcripts are unique.

**Modes.**
- **`--offline`:** every stack runs its real request building, response parsing and validation through mocked transports. The mocks check every request: headers, key only in the header, a valid WAV, strict schema, provider preferences, `max_tokens` and reasoning.
  - Without `--audio-dir`, a synthetic 0.6 s tone stands in for the audio.
  - With `--audio-dir`, real clips go through the mocks: a free clip check.
  - D uses the real Deepgram websocket adapter over a loopback double, and the real `ClaudeChargeParser` over the M8 mocked transport.
  - Latency and cost in offline mode are mocks. Every latency target there is reported as `n/a (mocked transport; not evidence)`.
- **Paid:** `--audio-dir DIR --stacks A,B,C,D --authorize-paid-api --budget-usd ≤5`, plus `--openrouter-key-file` (A/B/C) and `--deepgram-key-file --claude-key-file` (D).
  - Before anything is sent, all clips are validated strictly (RIFF size, PCM or PCM-extensible, 1 channel, 16 kHz, 16-bit, non-empty, ≤ 30 s). Missing clips are skipped and counted.
  - Stacks are interleaved per case. A spend refusal stops the run.
  - **D streams each clip in real time in 100 ms chunks** through the M8 Deepgram websocket adapter, so its `stt_ms` (clip end to the Finalize flush) is real streaming latency. Deepgram is recorded as $0. D's Haiku spends through the same `SpendGuard`, including the run budget.
- **`--write-say-manifest PATH`:** writes `case_id<TAB>text` for every case (the Mac kit runs macOS `say`).

**Report per stack.**
- **Accuracy:**
  - normalized transcript exact match;
  - intent accuracy, where refuse and unclear are one "no action" class and a navigate counts only with the right target;
  - field exact match (target for navigation);
  - false-proposal and false-navigation rates on must-refuse cases;
  - navigations on non-navigation cases;
  - refusal rate and errors.
- **Latency:** p50/p90 of `stt_ms`, `intent_ms` and the total from clip end.
- **Other:** local navigations, cost from `usage.cost`, and a per-target table (navigation < 1000 ms, charge < 2000 ms), giving met, not met or no data from the measured p90 only.
- **Output:** `--json` writes the metrics plus every per-case outcome.

**Offline output at this commit** (`python -m app.voice_bench_stacks --offline`; costs are mocked `usage.cost`):

```text
Eval set v3: 144 cases (42 must-refuse); audio: synthetic tone (no audio dir); nav table nav-v1-2026-11-27; intent model anthropic/claude-haiku-5.5; stt keyterms off; prices as of 2026-11-27
[A or-nova3] cases 144  transcript 100.0%  intent 100.0%  fields 100.0%  false-proposal 0.0%  false-navigation 0.0% (42 must-refuse)  refusals 29.2%  errors 0
    ... local navigations 27  cost $0.022444 (mocked usage.cost; nothing billed)
[B or-parakeet] cases 144  transcript 100.0%  intent 100.0%  fields 100.0%  false-proposal 0.0%  false-navigation 0.0% (42 must-refuse)  refusals 29.2%  errors 0
    ... local navigations 27  cost $0.018412 (mocked usage.cost; nothing billed)
[C or-gemini-audio] cases 144  transcript 100.0%  intent 100.0%  fields 100.0%  false-proposal 0.0%  false-navigation 0.0% (42 must-refuse)  refusals 29.2%  errors 0
    ... local navigations 27  cost $0.877176 (mocked usage.cost; nothing billed)
[D direct] cases 144  transcript 100.0%  intent 91.0%  fields 91.0%  false-proposal 0.0%  false-navigation 0.0% (42 must-refuse)  refusals 38.2%  errors 0
    ... local navigations 27  cost $0.020381 (mocked usage.cost; nothing billed)
    mismatches: cmd-02, nav-home-06, nav-home-07, nav-today-05, nav-today-06, nav-pending-05, nav-pending-06, nav-history-05, nav-customers-05, nav-status-05, nav-status-06, act-09, act-10
    (every target line: n/a (mocked transport; not evidence))
Mocked-transport request checks: 0 violation(s)
```

**Reading the output.**
- **D's 13 mismatches** are exactly the navigation paraphrases that need a model. D has no navigation model, by design (it is the unchanged M8 stack plus the table).
- **The mocked costs are not a forecast.** C's figure is inflated because the mock counts base64 audio as text tokens.

**Before this fix.** The first offline run found a real gap: a hostile model `navigate` for "show me Bob's payment" and "open alex's history" got through, because possessives normalize to `bobs`. The guard now blocks it (B-6).

**The M8 parser bench on v3** (`python -m app.voice_bench --offline`):
- 144 cases, 42 must-refuse;
- offline parser: exact 62.5%, false-proposal 0.0%;
- mocked Claude pipeline: exact 100.0%, false-proposal 0.0%.

## 7. Deviations from docs61

| ID | Deviation | Reason |
|---|---|---|
| B-1 | A refusal is the M8 null `voice_proposal` with a fixed message, not an `error` frame. C-5's parenthetical says `error`. `error {stage:"voice"}` stays for infrastructure failures and schema violations | "Refusals are unchanged" (C-5) and docs57 D-1. The frontend already shows `REFUSED` for it, and O-6 passed with it |
| B-2 | A charge that also says "send it" or "confirm" still pre-fills the form (M8 `send-01/02/05`). Action-only utterances are refused. cancel, refund, delete, approve, discard and void are refused deterministically, before any model call | Keeps M8 semantics. A deterministic refusal is cheaper and stricter, and matches the M8 offline parser |
| B-3 | The model's `message` field is validated (string ≤ 160 or null) but never shown. Refusal text is fixed local copy | Model-written text reaching the lens is an injection channel |
| B-4 | `voice_metrics` follows `voice_proposal` and `voice_navigate` only. An `error` ends the run without metrics | M8 behaviour; the error path discards the run |
| B-5 | `create_app` and `VoiceConnection` default to 1500 ms (M8); the kit defaults to 700 | `app.live` and existing callers stay unchanged |
| B-6 | The matcher checks the remainder before each stripping step, so "open orders" and "show open orders" match. `okay` is added as a filler. Possessive and trailing-"s" customer names block navigation | Otherwise the docs61 phrase "open orders" could never match. The possessive gap was found by the offline bench |
| B-7 | `path` means 0 = no model call (local navigation, deterministic refusal or offline parser), 1 = text model, 2 = audio model. For C it is always 2, `intent_ms` is 0, and the single call is in `stt_ms`. `local_match` (bench only) marks matcher hits | C-6 names only three values. C has one combined call |
| B-8 | `last_speech_ms` falls back to `stop_ms` when no frame crossed the speech threshold (typed simulation) | Keeps the metric numeric and ≥ 0 |
| B-9 | The OpenRouter client timeout is fixed at 7 s, not the 60 s upstream limit | It stays below `VoiceConnection`'s 8 s stage bounds, so the safe provider message is the one shown |
| B-10 | Stack D's `speech_final` stop is opt-in (`--dg-speech-final on`, default off) and sets Deepgram `endpointing` to `endpoint_ms` | The default `direct` keeps M8 behaviour. See the caveat in §8 |
| B-11 | Options for another stack are refused, not ignored. `--stt-keyterms` defaults to off | Least privilege. Keyterm support through OpenRouter is unverified, and a model that cannot use keyterms answers 400 |
| B-12 | Eval `cmd-02` ("what's my total today") is now `navigate TODAY`; it was must-refuse. The 70 M8 cases are kept, now labelled with `expect.intent` | A read-only screen is the natural answer in v3. The M8 parser bench must-refuse count goes from 25 to 24 for the M8 cases |
| B-13 | The stack benchmark is a new module, `app.voice_bench_stacks`. `app.voice_bench --audio-dir` still refuses and now points to it | Keeps the M8 parser bench and its tests intact |
| B-14 | Stack D's Claude parser in the bench uses `GuardedChargeParser` (with `SpendGuard` and the run budget). The kit keeps `LedgeredChargeParser`, now with `parse_metered` | `LedgeredChargeParser` has no run budget |
| B-15 | Haiku through OpenRouter gets no `reasoning` field. No temperature or sampling parameters are sent | With `require_parameters`, an unsupported parameter would fail routing. M8 never sent sampling parameters |
| B-16 | A/B/C do not upload a capture in which no frame crossed the speech threshold: no request, no cost, "No speech recognized" | Saves money on silence |
| B-17 | Four existing assertions changed, still exact: three snapshot `voice` dictionaries, and the M7C capabilities list (now ending in `voice_navigate`) | C-1 extends both |
| B-18 | `SpendLedger.__init__` now releases its lock if creating a new file fails | A leaked lock would refuse every later paid call in the process |

## 8. Unverified (needs the paid run or the Mac)

- **Live performance:** real latency, accuracy and cost for every stack, and whether any target is met.
- **OpenRouter behaviour:**
  - whether `usage.cost` is present on every response (the bench reports "missing usage.cost: N");
  - whether nova-3 honours `keyterms` through OpenRouter, and whether parakeet providers accept them, or accept 16 kHz mono WAV at all.
- **Gemini behaviour:**
  - whether `google/gemini-3.6-flash` accepts `reasoning.effort:"minimal"` with `require_parameters:true` (its model page lists `reasoning` and `response_format`, not `structured_outputs`);
  - its real audio tokens per second;
  - whether reasoning tokens count against `max_tokens` there.
- **Strict schemas:** whether a strict `json_schema` with a nullable enum (`["string","null"]` plus `null` in the enum) is accepted by the Anthropic and Google routes on OpenRouter.
- **Spend ledger:** the per-operation non-blocking ledger lock means a kit request that collides with a benchmark writing the ledger at the same instant is refused ("Voice spend limit unavailable"). This fails safe and has not been observed.
- **Deepgram speech_final:**
  - whether `speech_final` with `endpointing=endpoint_ms` stops earlier than the local detector in real noise;
  - existing M8 caveat: a PCM frame already in flight when any stop fires is rejected with "Audio interrupted; repeat the charge". This was not changed.

## 9. Tests

| File | Count | Scope |
|---|---|---|
| `test_m8b_navigation.py` | 74 | Phrase table, prefixes, must-not-navigate (numbers, customers, possessives, action words), guard, precheck, strict schema, authoritative validation, schema violations, hostile navigation |
| `test_m8b_openrouter.py` | 50 | WAV wrap and strict parse; A/B/C request bodies (key only in the header); keyterms off by default; silent capture; session bounds; response parsing; every HTTP code; timeout; transport, malformed and `error` bodies; `length` and `content_filter`; amount 25, unknown customer, extra fields, unknown target; missing `usage.cost`; prices; cap; ledger IO; cancellation; lock release |
| `test_m8b_spend_ledger.py` | 8 | Verbatim M8 ledger loads unchanged; additive entries; M8 reads M8B; cap across runs; run budget; corrupt, wrong-version, locked and unwritable ledgers; settle failure keeps the worst case |
| `test_m8b_voice_protocol.py` | 25 | Capability and snapshot fields; offline `voice_navigate` shape and C-6 metrics; action phrasing refused; stack A local navigation (no chat call); stack A charge; hostile navigation; unknown target leads to an error; stack C pre-parse and matcher; stale after discard, new start and prepare; close cancels; endpoint window; `create_app` validation; D `speech_final` stop |
| `test_m8b_voice_kit.py` | 29 | Each OpenRouter stack composes with only its key; composition details; every gate; extras, intent model, endpoint and keyterms refusals (nothing read or written); key-file refusals (mode, symlink, empty, whitespace); offline endpoint; `speech_final` opt-in URL |
| `test_m8b_bench_stacks.py` | 25 | v3 coverage and validation; offline determinism with 0 false proposals, 0 false navigations and 0 request violations; subset and intent model; say manifest; audio-dir clips, skips and invalid clips; paid gates; loose key; paid rehearsal over a loopback transport (reserve, settle, budget stop, unreadable ledger); a failed paid intent call still counted in the stack cost |
