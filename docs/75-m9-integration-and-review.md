# 75. M9 integration, review and fixes

## 1. Workers (provider and model verified with `orchestrator_capabilities` before launch)

| Role | Provider / model | Branch / result |
|---|---|---|
| Manager | `claudeAgent` / `claude-opus-5-5` | Contract `a013d4e` (docs/71, docs/72, contract constants); integration; kit |
| Backend: schema v6, identity, API, routing, migration, S-1 | `claudeAgent` / `claude-opus-5-5` (effort high) | `m9/backend` at `9f976d3` (docs/73) |
| Frontend: merchant console, pairing, lens identity, reset | `opencode` / `openrouter/z-ai/glm-5.3` (variant high) | `m9/frontend` at `7f0c189` (docs/74) |
| Independent review | `antigravity` / `gemini-4-argon` | §5 |

## 2. Integration (`m9/integration`)

| Commit | Content |
|---|---|
| `a013d4e` | Contract |
| `0415e03` | Merge of `m9/frontend` (no conflicts) |
| `3d28c3d` | Merge of `m9/backend` (no conflicts) |
| this commit | Manager decisions (§3), the real-backend two-merchant test, the capability assertion, this record |

**New real-backend test:** `g2-app/tests/m9.backend.integration.test.ts`, enabled with `TILL_RUN_INTEGRATION=1`. Three merchants on one real localhost backend:
- merchant 1 paired through the CLI;
- merchant 2 from the `--two-merchants` fixture, paired with its 0600 key file through the console API;
- merchant 3 registered with the frontend's `registerMerchant`.

It checks:
- each merchant's snapshot `merchant` and the `merchants` capability;
- disjoint rosters, with @alex shared between merchants 1 and 2;
- the same customer charged by two merchants;
- cross-merchant `get_order`, `cancel`, foreign `customer_id` and `/demo/transactions` all refused;
- mock payments reconciling per merchant (today totals of 3 and 7 GRAM);
- the mock Telegram log scoped to each merchant;
- Ask Till TODAY_SALES of 3, 7 and 0 GRAM, one per merchant;
- S-1 over the wire with @alex shown ("Carol, five grams", "five grams Carol" and "charge customer carol five grams" never inherit @alex; "charge carol five grams" gives UNKNOWN_CUSTOMER "Carol" with 5 GRAM; "Actually, make that five" still merges);
- merchant 2 asking for bob, who belongs only to merchant 1, gets a clarification;
- denials: a merchant key on `/ws` (close 4401), a session on `/merchant/me`, no credential, and a session after `/session/logout`. Merchant 1's session is unaffected.

**Note on the offline grammar:** the free, offline grammar classifies verb-less phrases ("Carol, five grams") as UNCLEAR. That result is also a clarification with no proposal and no carried-over customer. The amount-keeping S-1 path for a model that leaves names empty is covered deterministically in `backend/tests/test_m9_s1_safety.py`.

**Existing test updated:** the M7C real-backend capability list now includes `merchants`.

## 3. Manager decisions on worker questions

| Item | Decision |
|---|---|
| D-1: coded error body only on the new routes | **Kept.** The old `/seller/*`, `/demo/*` and `/orders/*` routes keep their plain `detail`, and the frontend accepts both shapes (docs/74 §8). |
| D-2: a wrong pairing code counts against every open code, which burns after 5 | **Kept.** This preserves the per-code bound of 5 wrong guesses. Griefing is limited to forcing a merchant to issue a new code. The global limit of 5 attempts per minute is unchanged. |
| D-8: no suspend command | **Added.** `python -m app.cli suspend\|activate --merchant N`, mock database only, uses the existing engine method. Test: `test_cli_suspend_and_activate_deny_then_restore_the_merchant`. The suspended merchant's session and key are refused; merchant 1 is unaffected. |
| U-1..U-3: the lens truncates long merchant names inside existing budgets | **Accepted** for review attention. Pre-M9 rendering is byte-identical. |
| Optional: `SYNTHETIC_RECEIVER_2` in the contract | Not needed. The kit uses the CLI and fixtures. |

## 4. Regressions (integrated tree)

| Check | Result |
|---|---|
| Backend `pytest -q` | **1827 passed**, 87 subtests (M8C: 1691) |
| Frontend, all three real-backend suites enabled (`TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1`) | 28 files, **433 passed**; typecheck clean; build OK |
| Offline bench (`voice_bench_stacks --offline`, eval set v4, 183 cases) | **Identical to docs/70:** A/B/C 100%; D 92.3% (same 14 mismatches); query 14/14; clarify 10/10; old-customer leaks 0; false proposals and false navigations 0.0%; 0 violations. Mocked transports, so latency and cost are not evidence. |

## 5. Independent review

Pending: Argon (`antigravity` / `gemini-4-argon`) reviews the exact commit that adds this record.
