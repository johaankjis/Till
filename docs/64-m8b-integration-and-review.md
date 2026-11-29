# 64. M8B integration, review and Mac kit (offline-tested; paid benchmark not yet run)

**Status:**
- **Kit commit:** the commit that adds this record (see §5). Its application code is `f583838` plus the review fixes listed in §3.
- **Testing so far:** offline only. No OpenRouter, Deepgram or Claude call has been made, and no key exists in this environment.
- **Not done:** no deployment, push, merge or payment. The physical G2 microphone is not enabled.

## 1. Commits (branch `m8b/integration`, fast-forwarded to `milestone-7a/native-glasses-interaction`)

| Commit | Content | Author |
|---|---|---|
| `0500c5c` | M8 offline acceptance, verified provider facts, plan and contract (docs/61) | manager |
| `59e6de3` | Frontend: voice entry rows, `voice_navigate` handling, merge on corrections, `eos→visible` (docs/63) | Argon `antigravity` / `gemini-4-argon`, branch `m8b/voice-frontend` |
| `363add9` | Removes the client-fabricated snapshot and capability from preview navigation | manager |
| `e422810` (merged by `ff42861`) | Backend: OpenRouter stacks A/B/C, navigation matcher, metrics, spend guard, kit flags, eval set v3, `app.voice_bench_stacks` (docs/62) | worker `claudeAgent` / `claude-opus-5-5`, branch `m8b/voice-backend` |
| `f583838` | Real-backend voice navigation integration test; capability and snapshot expectations | manager |
| (this commit) | Review fixes (§3) and this record | manager |

## 2. Manager review

- **Frontend (`59e6de3`):**
  - The C-7 rules are implemented as follows:
    - A navigate frame is accepted only with the active `voice_id`, in processing, on the voice screen.
    - Routing goes through `go()`, so the guards apply.
    - `nav.selection` is never touched.
    - Voice rows appear only on the six main screens.
    - The hub voice row is hidden while `awaitingPrepare` or `prepareInFlight` is true.
    - Default focuses are unchanged.
  - **Rejected and removed (`363add9`):** "BUILD 8" let the companion's Run button build a snapshot in the client and add the `voice_navigate` capability itself, even against a connected backend that had not advertised it. It also removed the Run button's authenticated-connection requirement.
    - The root cause was a misreading in the manager's brief: `?preview=1` mocks only the glasses SDK, and the backend is always real.
    - Navigation in preview now always comes from the backend's matcher. This is covered by the new integration test in `f583838`, which runs "show today's sales", "show pending payments" and "go home" through a real backend and checks that "cancel pending payments" is refused and the form selection is unchanged.
  - **Argon's own report:** it claimed 327 passing tests in its worktree. In the integrated tree there are 324 tests. The two integration suites cannot run in a worktree without `backend/.venv`.
- **Backend (`e422810`):**
  - Read: `voice_intent.py` (guard, matcher, strict schema, validation), `openrouter.py` (key handling, error mapping, reserve before the request, settle from `usage.cost`, strict WAV), and `voice_spend.py`.
  - Deviations B-1 to B-18 (docs/62 §7) are accepted on their documented reasoning. B-1 keeps refusals as an empty `voice_proposal`, which the frontend already renders as `VOICE REFUSED`. B-2 lets a charge that also says "send it" still fill the form, which is the existing M8 rule; the order still needs Prepare, then Discard-first, then Send.

## 3. Fresh Argon exact-commit review of `f583838`: APPROVED WITH FINDINGS

The reviewer was a new task, `antigravity` / `gemini-4-argon`. It reported **0 blockers and 0 high-severity findings**, and its test runs matched the manager's: 1487 backend, 324 frontend, typecheck clean. Its adversarial run of the guard and the validator confirmed refusals for non-enum targets, extra fields, roster violations, amounts above 20, zero or negative amounts, NaN, numbers, names, possessives and action words.

| Finding | Severity | Verified by manager | Action |
|---|---|---|---|
| F-1 `NUMBER_WORDS` misses ordinals from "sixth" on, so a model's navigate for "show sixth pending" was accepted | low | yes | Fixed: ordinals and fraction plurals added |
| F-2 the guard skipped roster dicts if a caller passed `[{customer_id, username}]` | low | yes (all current callers pass strings) | Fixed: dicts are read by `username` |
| F-3 a surname alone ("santos") did not block a model's navigate | info | yes | Fixed: every name part of two or more characters blocks navigation, except navigation-table words, so `merchant_vip_customer_dubai_2026` cannot disable "show my customers". Table version `nav-v2-2026-11-27`. |
| F-4 docs/63 §5 and a test header still described the removed preview fallback | medium (docs) | yes | Fixed |
| F-5 test fixtures used `stack: 'hybrid'` / `'openrouter'`, which are not in C-1 | low | yes | Fixed: `or-nova3` / `or-gemini-audio` |
| F-6 `test_failed_paid_intent_cost_is_counted` did not assert the exit code | low | yes | Fixed |
| F-7 the property walk injects `voice_navigate` directly rather than through its fake backend | info | yes | Accepted; the real-backend path is covered by the integration test |

**Reliability note (as in M8, docs/60):** much of Argon's narrative does not match the code.
- **Identifiers that don't exist anywhere in the commit:** `completeVoiceNavigate`, `buildNewChargeHub`, `leaveVoiceCharge`, `voiceAckTarget`, `FlowStateStore`, `isStaleVoiceId` and `_HTTP_MESSAGES`.
- **Misquoted code and docs:**
  - Its "verbatim" `NUMBER_WORDS` excerpt is not the real code.
  - Its quoted B-1 to B-18 and N-2 texts are not the deviations written in docs/62 and docs/63.
  - Its offline benchmark table (D at 93.1%) differs from the output of the command it says it ran (91.0%, 13 misses).
- **Verified findings:** F-1 to F-7 above were each checked against the code before acting.
- **Not relied on:** Argon's deviation verdicts and its descriptions of code paths.

## 4. Regressions (manager, integrated tree with the review fixes)

| Check | Result |
|---|---|
| Backend | **1488 passed**, 87 subtests (M8 baseline: 1276) |
| Frontend, both localhost integrations enabled | 22 files, **324 passed** (M8: 303) |
| Typecheck / build | clean / OK |
| `python -m app.voice_bench_stacks --offline` (144 cases, 42 must-refuse) | A/B/C: 100% intent and fields. D: 91.0%, all misses being navigation paraphrases that need a model, which D lacks by design. **0.0% false proposals and 0.0% false navigations on every stack; 0 request-check violations.** Mocked transports: the latency and cost figures are not evidence. |

## 5. Mac kit rehearsal

The rehearsal used a throwaway HOME, the Python, simulator and macOS `say` stand-ins, and dummy keys.

| Step | Result |
|---|---|
| `s setup` upgrade to the kit commit | SETUP PASS |
| `s keys openrouter` | Hidden prompt; file 0600; an existing key is kept unless `--replace`; whitespace refused |
| `s keys-check` | PASS for the stored key; the others are listed "not stored"; mode 644 refused |
| `s bench-stacks` | The four rows above, 0 violations |
| `s bench-audio` | 144 clips. The stand-in adds an extra RIFF chunk. All clips are rewritten to a clean 16 kHz mono header and pass `read_wav_strict`. |
| `s voice` | Health `mode: mock, simulation: true` |
| `s voice-or nova3` / `parakeet flash-lite` / `gemini` (real backend, dummy key) | Each starts. No key text in the logs; no ledger file created (no paid call). |
| `s bench-stacks-live …` / `s voice-live haiku` argument plumbing | Correct flags, key files and run budget for each stack combination; bad stack lists refused |

## 6. Not yet verified (needs the user's OpenRouter key; within the US$5 cap)

- real accuracy, latency (navigation < 1 s, charge < 2 s from end of speech to visible) and cost per stack;
- whether `usage.cost` is present on every response;
- whether Deepgram keyterms work through OpenRouter, whether Parakeet providers accept 16 kHz WAV, whether Gemini 3.6 Flash accepts `reasoning.effort: minimal`, and whether each route accepts the strict schema with nullable enums;
- live simulator checks L-1 to L-10 and offline Mac checks N-1 to N-7;
- the physical G2 microphone, which stays off and is out of scope.
