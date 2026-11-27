# 65. M8B first paid benchmark: investigation and fixes (offline; no new paid calls)

## 1. Reported result (user, Mac, kit `260292b`)

| Item | Result |
|---|---|
| Clips available | 6 of the 10 selected (`--limit 10` selects `plain-01`..`plain-10`) |
| A (OpenRouter nova-3 + Haiku 5.5) | 0% intent accuracy, 6 errors |
| B (OpenRouter Parakeet + Haiku 5.5) | 0% intent accuracy, 6 errors |
| C (Gemini 3.6 Flash, audio) | 83.3% intent, 1 error (`plain-03`); p50 1600.8 ms, p90 1888.3 ms |
| Ledger | US$0.025819 recorded across 30 paid requests (cumulative US$5 cap unchanged) |

## 2. Findings

### 2.1 Stacks A and B: Haiku 5.5 reasons by default (root cause; fixed)

- **Evidence that transcription worked:** 30 requests means stacks A and B each sent all 6 transcription requests *and* all 6 intent requests. The intent request is sent only after a transcription succeeds. The failing step was the Haiku intent request, the one step A and B share and C does not use.
- **What OpenRouter says about Haiku:** the public catalog (`GET /api/v1/models`, saved on 2026-11-27, no key used) lists `anthropic/claude-haiku-5.5` with `reasoning: {mandatory: false, default_effort: "medium", supported_efforts: [..., "low", "none"]}`. So the model reasons unless it is told not to. Anthropic's model notes agree: Haiku 5.5 uses adaptive thinking, on by default.
- **What our request sent:** M8B sent no `reasoning` field for Haiku (`REASONING[HAIKU] = None`) and `max_tokens: 256`.
- **Why that fails:** OpenRouter's reasoning documentation says:
  - reasoning tokens count against `max_tokens`;
  - for Anthropic models the output limit must be strictly higher than the reasoning budget;
  - when reasoning exhausts the limit, the response has `finish_reason: "length"` and empty content, and is still billed.
  Either way, every Haiku intent request failed.
- **Reproduced offline:** the offline mock now behaves like OpenRouter's Haiku. If a request does not turn reasoning off, the mock spends the whole `max_tokens` on reasoning and returns `length` with empty content. Re-sending the pre-fix request through it gives exactly the reported pattern: intent 0%, every case `ERROR at intent: Voice provider ran out of output budget [finish_length]`, `reasoning_tokens=256`.
  - The earlier offline benchmark could not catch this, because its mock always answered successfully.
  - This is a gap in the M8B design (docs/61 §1.2 recorded "structured outputs" for Haiku but not its reasoning default) and a test that encoded the bug (`assert ("reasoning" in body) == (model != HAIKU)`).
- **Fix:**
  - Haiku requests now send `reasoning: {"effort": "none"}` (a supported value).
  - Gemini keeps `minimal`, its lowest allowed level, since reasoning is mandatory for Gemini.
  - The worst-case reservation drops the reasoning margin only for `none`.
  - The test now asserts the exact reasoning value for each model.
- **Not yet confirmed on the live API:** whether OpenRouter returned 200/`length` or a 400 for these requests. Your existing result file already distinguishes them: `s bench-errors` shows "ran out of output budget" for the first case and "rejected the request" for the second.

### 2.2 Four missing clips (most likely an interrupted `s bench-audio`; made robust)

- **What the benchmark does:** `--limit 10` selects the first 10 eval cases, and the benchmark skips any case whose `<case_id>.wav` file does not exist.
- **Most likely cause:**
  - The manifest and the IDs are complete (144 lines).
  - The previous `s bench-audio` printed **nothing** while it made 144 clips (2 to 3 minutes) and **aborted on the first failure** (under `set -e`).
  - Either an interruption or a single failure leaves exactly the first N clips, and "6 of 10" matches that pattern.
  - A second possible cause, now excluded: `say` and the helper read from the loop's standard input. Clip generation now reads the manifest from its own file descriptor, and `say` and Python read `/dev/null`.
- **Changes:**
  - `s bench-audio` prints `[k/144] <id> made|kept|FAILED`.
  - It continues past a failure, lists the failed IDs, keeps existing clips (safe to re-run), and removes temporary files on exit.
  - It ends with `PASS all 144 clips present`, or a STOP that names the problem.
  - A **paid** benchmark run now refuses before reading any key or touching the ledger when a selected case has no clip. It prints `MISSING CLIPS (n of m selected): <ids>`, unless `--allow-missing-clips` is passed. The JSON records `missing_clip_ids`.

### 2.3 Gemini `plain-03` ("Bill johaan_jis 3 grams"): not determinable offline

- **Why it was an error rather than a wrong answer:** kind `error` means a `VoiceError` was raised. A wrong customer or amount would be scored as a mismatch or a refusal instead.
- **The paths that raise for stack C:**
  - the strict shape check of the model's object, for example a screen target set on a charge or a wrong field type;
  - `finish_reason` `length` or a content filter;
  - an HTTP error;
  - a timeout. This is unlikely, since the measured p90 was 1.9 s against a 7 s limit.
- **Why the input is hard:** the clip is synthetic, and macOS `say` reads `johaan_jis` letter by letter or as "underscore".
- **How to see which path it was:**
  - `s bench-errors` on the existing JSON shows the fixed error text (for example "returned an invalid response" or "ran out of output budget") and what Gemini heard.
  - The new diagnostics (§3) give the exact reason, such as `target_with_intent_charge` or `keys missing=…`, on the next run of that case (about US$0.012 worst case, settled lower).

## 3. Sanitized per-case diagnostics and progress (new)

- **Per-request record:** `OpenRouterClient.diagnostics` keeps one operator-only record per request:
  - kind and model;
  - HTTP status;
  - `finish_reason` / `native_finish_reason`;
  - provider name;
  - prompt, completion and reasoning tokens;
  - content length (never the content);
  - settled cost;
  - for non-200 responses: OpenRouter `error.code`, plus `error.message` and `metadata.raw`, **sanitized**.
- **Sanitizing:** only a fixed set of characters is kept. Anything key-like is replaced with `<redacted>`: `sk-…`, `Bearer`, `Authorization`, `api key`, runs of 24 or more letters/digits/hyphens, and runs of 40 or more with underscores. The text is cut to 160 characters.
- **Never recorded:** the key, request bodies, audio or model output.
- **Seller-facing errors are unchanged:**
  - Validation failures raise `DiagnosedError`. Its text is still the fixed seller-safe message, and the operator-only `reason` sits beside it.
  - Example reasons: `finish_length`, `content_not_json`, `empty_content`, `target_with_intent_charge`, `keys missing=asset extra=0`, `intent_not_enum`, `http_400`, `timeout`, `transport:ConnectError`.
  - Nothing new reaches the glasses or the WebSocket.
- **Benchmark output:**
  - Each case and stack records `stage` (stt, intent, audio_intent or validate), `reason` and `requests` in the JSON.
  - A progress line goes to stderr: `[A 3/10] plain-03: ERROR at intent: … [finish_length]; 812 ms; $0.000301 (run $0.0123) | stt http 200 | intent http 200 finish_reason=length reasoning_tokens=256 …`. Pass `--quiet` to turn it off.
- **Kit: `s bench-errors [file]`:** a read-only summary of a benchmark JSON. It works on the existing file, which already holds each case's fixed error text and transcript; new files add stage, reason and request facts.

## 4. Verification (offline)

| Check | Result |
|---|---|
| Backend | **1506 passed** (1488 plus 18 in `tests/test_m8b_diagnostics.py`; 5 existing tests adjusted: the reasoning assertion, and the paid-path tests that use partial clip folders now pass `--allow-missing-clips`) |
| Offline stack benchmark | Unchanged: A/B/C 100%, D 91.0%, 0.0% false proposals and false navigations, 0 violations |
| Offline reproduction of the reported failure (pre-fix request through the new mock) | A: intent 0%, errors 2 of 2, `finish_length`, `reasoning_tokens=256` |
| Kit rehearsal | `s bench-audio` with a failing clip: progress, continue, `STOP: clips that failed: plain-04`; re-run makes only the missing clip and passes. A paid run with a missing clip: `BLOCKED … MISSING CLIPS (1 of 10 selected): plain-04`, no key read, no ledger touched. `s bench-errors` summarises both old-format and new-format files. |

## 5. Rehearsal incident (manager), disclosed

During the kit rehearsal, a copy step failed silently (`rsync` is not installed here). The rehearsal clone therefore still ran the previous benchmark code, which lacked the missing-clip refusal. One rehearsal step then sent **18 transcription requests to OpenRouter with the dummy key `dummy`**.
- **What OpenRouter returned:** all 18 were rejected with 401 ("Voice provider rejected the key"). An invalid key cannot be billed.
- **What the requests carried:** only the stand-in's one-second sine-tone clip. Name hints were off, so no customer names were sent.
- **Which ledger:** the reservations went to the throwaway rehearsal ledger, not the user's.
- **Prevention:** the rehearsal Python now loads a guard that refuses any non-loopback name lookup. Later rehearsal runs fail locally with `transport:ConnectError`.

## 6. Spend

The user's ledger (`~/.till/voice-bench-ledger.json`) and the US$5 cumulative cap are unchanged; no paid call has been made by the manager.
- **Failed requests stay recorded at their worst case** when no `usage.cost` came back (HTTP errors, transport failures). The ledger can therefore show more than OpenRouter actually billed. The OpenRouter Activity page shows the real charges.
- **Next live step (user):**
  - `s bench-audio` until it reports `PASS all 144 clips present`.
  - Then `s bench-stacks-live 10 A,B,C 0.20`. The worst case is about US$0.12, settled lower.
  - Then `s bench-errors` to read the result.
