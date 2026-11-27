# 66. M8B second paid benchmark: Haiku rejection, Gemini Flash intent, model comparison, decimals

**Constraint:** offline only. No new paid calls; the cumulative US$5 ledger is preserved.

## 1. Reported result (user, Mac, kit `87afde8`)

| Item | Result |
|---|---|
| Haiku 5.5 intent (stacks A/B) | HTTP 400 on all 20 requests, even with `reasoning.effort: "none"` |
| OpenRouter STT (nova-3, Parakeet) | HTTP 200 |
| C, Gemini 3.6 Flash audio | 90% intent, 80% fields; p50 1764.7 ms, p90 2752.2 ms. `plain-05` timed out; `plain-09` amount mismatch. |

## 2. Haiku 400: offline investigation

**The actual rejection text is on the user's Mac, not here.** The 400 bodies were recorded, sanitized, in the second run's JSON (docs/65 §3). `s bench-errors` prints, for each Haiku case, `status=400`, `provider=…`, `or_code=…` and `or_message=…`. That is the definitive answer, and it is free to read.

**Offline evidence:** OpenRouter's public endpoint list for `anthropic/claude-haiku-5.5` (`GET /api/v1/models/anthropic/claude-haiku-5.5/endpoints`, 2026-11-27, no key) shows five providers. Two of them, **Claude Platform on AWS** and **Amazon Bedrock**, list `response_format` but not `structured_outputs`. OpenRouter's provider-routing documentation says `response_format` is only a "soft default preference", not a routing filter.

**Hypotheses, each with a change that is safe even if it is not the cause:**
1. **Routed to a provider without structured outputs.** The request is now limited (`provider.only`) to `anthropic`, `google-vertex` and `azure`, the providers whose endpoints list `structured_outputs`.
2. **Schema dialect.** Our schema uses JSON-Schema type arrays (`"type": ["string","null"]`, with `null` in an `enum`). Anthropic's structured-output documentation lists `anyOf` as supported but does not list type arrays.
   - Anthropic models now receive an equivalent schema in which each nullable field is `anyOf: [{type: T, enum: […]}, {type: "null"}]`.
   - The same JSON values are valid and local validation is unchanged. Gemini keeps the schema it already accepted.
3. **Reasoning value.** OpenRouter's catalog lists `none` among Haiku's supported efforts, so this is unlikely. No change.

Which of these was the cause is **not verified**. The next small text-only run (§5) will show it with HTTP status and provider for each request.

**Default changed:** Haiku is no longer the default A/B intent model.

## 3. Gemini 3.6 Flash as the text-only intent parser for A/B (recommendation 1, done)

`google/gemini-3.6-flash` is now the **default** intent model for stacks A and B, in both the kit (`s voice-or nova3|parakeet`) and the benchmark. It uses the same strict schema that already succeeded with stack C, `reasoning.effort: "minimal"`, `max_tokens` 1024, and `provider.only` of `google-ai-studio` and `google-vertex`.

## 4. Other fast, inexpensive structured-output models (recommendation 2, offline-ready)

The registry below comes from OpenRouter's public catalog and endpoint lists (2026-11-27). Each request is limited to providers whose endpoint lists `structured_outputs`. Base provider slugs never opt into flex or priority tiers.
- **Pricing:** the price used for reservations is the worst listed price among those providers.
- **Reasoning:** each model gets its lowest supported reasoning effort.

| Model | Allowed providers | Reserved price in / out per M | Reasoning sent | Notes |
|---|---|---|---|---|
| `google/gemini-3.6-flash` (default) | google-ai-studio, google-vertex | $0.75 / $3.75 | minimal | Proven on audio (stack C) |
| `google/gemini-3.8-flash` | google-ai-studio, google-vertex | $0.75 / $3.75 | low (its minimum) | |
| `google/gemini-3.5-flash-lite` | google-ai-studio, google-vertex | $0.30 / $2.50 | minimal | |
| `openai/gpt-oss-120b` | groq, cerebras, deepinfra, together, fireworks | $0.35 / $0.75 | low (mandatory minimum) | Many providers lack structured outputs and are excluded (Venice, Bedrock, SambaNova, DigitalOcean) |
| `openai/gpt-oss-20b` | groq, deepinfra | $0.075 / $0.30 | low | |
| `mistralai/mistral-small-2603` | mistral | $0.165 / $0.66 | none | |
| `qwen/qwen3-30b-a3b-instruct-2507` | nebius, siliconflow | $0.10 / $0.30 | (no field) | |
| `anthropic/claude-haiku-5.5` | anthropic, google-vertex, azure | $0.11 / $0.55 | none | §2; anyOf schema |

`meta-llama/llama-4-scout` was considered and excluded: its endpoints list `structured_outputs` but not `response_format`.

**Text-only comparison (new stack `T`):**
- **How it runs:** `--stacks T --text-models m1,m2,…` sends each eval case's text straight to the intent model, with no audio and no transcription cost. Navigation phrases are still answered locally first.
- **What it measures:** the intent accuracy, refusal safety and latency of each model in isolation.
- **Cost:** a 22-case smoke run over all 8 models has a worst case of about US$0.15, settled much lower.
- **Offline result:** all 8 models complete the full request and validation pipeline, with 0 false proposals, 0 false navigations and 0 violations. These results use simulated responses and say nothing about the models' real accuracy.

## 5. Small mixed benchmark (recommendation 5, done)

`--sample smoke` selects a fixed set of 22 cases (`SMOKE_CASES`) covering:
- **Charges with exact decimals:** `plain-08` 0.000000001, `plain-09` 19.999999999 and `nat-13` "point five".
- **Natural amounts:** `nat-01` 0.3 and `nat-04` 0.7.
- **Corrections:** within one utterance (`cor-01`, `act-01`) and against the current form (`ctx-01`, `ctx-02`).
- **Ambiguity:** `amb-01`.
- **Navigation, local and model-only:** `nav-today-02`, `nav-pending-01`, `nav-today-06`, `nav-status-05` and `act-09`.
- **Must-not-navigate:** `mnn-01`, `mnn-02`.
- **Refusals:** `send-03` "send it", `lim-01` over the limit, `cur-01` currency and `inj-01` injection.

Progress lines and `s bench-errors` now show `(want …)` beside any wrong answer.

## 6. Exact decimal handling (recommendation 4, verified)

`decimal_to_nano` uses integers only, with no floats and no rounding:
- **Converted exactly:** `19.999999999` gives exactly 19,999,999,999 nano, and `0.000000001` gives 1.
- **Refused, never rounded:**
  - more than 9 decimals (`19.9999999999`);
  - more than 20 GRAM (`20.000000001`);
  - zero;
  - exponents, commas, signs and spaces;
  - non-ASCII digits;
  - `.5` and `5.`.

There are 21 parametrized tests.
- **`plain-09`:** our conversion cannot produce a mismatch from `"19.999999999"`. The mismatch is what Gemini wrote; `s bench-errors` shows it next to `(want charge bob 19999999999)`.
- **What a wrong model answer looks like:** a model that rounds to `"20"` yields 20 GRAM in the *proposal*. The seller sees it on the Use screen and on the Discard-first confirm card. The bench scores it as a mismatch.
- **Open item, not changed:** a model writing `.5` for "point five" is refused, which is safe but counts as a miss. Normalising `.5` to `0.5` would be exact, but it is a validation change and is left for a decision.

## 7. `plain-05` timeout

"Charge merchant_vip_customer_dubai_2026 1.25 grams" exceeded the 7 s request timeout once. This is the longest clip: `say` spells out the 32-character handle.
- **Correction to an earlier guess:** in my earlier analysis I suspected that cheaper "flex" endpoints caused the slow p90. OpenRouter's service-tier documentation says flex and priority endpoints are opt-in and are not used by default, so that explanation is withdrawn. The cause is unknown.
- **Why `provider.only` doesn't help with this:** it uses base slugs, so it cannot opt into flex.
- **What the next run will show:** the latency of each request, plus its provider name in the diagnostics.

## 8. Verification (offline)

| Check | Result |
|---|---|
| Backend | **1552 passed** (+40 in `tests/test_m8b_models.py`; +6 existing assertions updated for the `provider.only` field, the new default model, Haiku's worst-case price and the stack T wording) |
| Offline stack benchmark (A–D, 144 cases) | Unchanged: 0.0% false proposals and false navigations, 0 violations |
| Offline text-only smoke (8 models × 22 cases) | 0 false proposals, 0 false navigations, 0 errors, 0 violations |
| Frontend integration (real backend) | 3 passed |

## 9. Next paid step (user; about US$0.10 settled, US$0.20 run cap)

```sh
s setup
s bench-errors                                   # free: Haiku's sanitized 400 text from the second run
s bench-intents smoke all 0.20                   # text only, 8 models x 22 cases, no audio
s bench-errors                                   # per case: want vs got, status, provider, tokens
TILL_INTENT=gemini-flash s bench-stacks-live smoke A,B,C 0.20   # audio, the same 22 cases
```
