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

## 5. Argon review of `59e28bd`: APPROVED WITH FINDINGS

**Verdict:** 0 blocker, 0 high, 0 medium, 3 low and 1 info.

**Argon's runs** matched the manager's exactly:
- backend 1827 passed, 87 subtests;
- frontend 28 files, 433 passed, including the real-backend three-merchant test;
- typecheck and build clean;
- the offline bench identical.

**Areas it confirmed clean:**
- credential-only identity, with body identity fields refused (HTTP) or ignored (`/ws`);
- the merchant key and session never interchangeable;
- re-authentication before every command and every pushed snapshot (suspend and logout close live sockets with 4401);
- every engine query seller-filtered;
- foreign codes classified `unknown_code` and never allocated;
- the v6 migration digest guard and old-binary refusal;
- wallet key-material refusal on both sides;
- the full frontend reset.

Each finding was checked against the code before acting:

| Finding | Severity | Verified | Fix |
|---|---|---|---|
| F-1: `is_pure_correction` accepted a vocabulary word standing where a name is spoken: "charge G five grams" and "G, five grams" (`g` is a unit word), and "charge just five grams" (`just` is both a correction word and a non-name). The result was an amount-only proposal merged onto the shown @alex. | low (Prepare, Discard-first and Send still apply) | yes | Positional rules in `is_pure_correction`: `g` counts as a unit only directly after a number, and the word after `charge` (past `um`/`uh`/`oh`) must be a number or `it`/`that`/`the`/`a`/`to`. |
| F-2: a pending amount from an earlier charge clarification was attached to an UNKNOWN_CUSTOMER clarification on a **read-only question** ("five grams" then "Has Sammy paid?" → picking @sam_lee pre-filled 5 GRAM). This predates M9 (docs/70). | low | yes | The `except _Unresolved` path no longer attaches `pending_amount` when `intent == "query"`. Bare-name answers to "Who should pay?" still keep it. |
| F-3: malformed, non-object or oversized bodies on merchant routes were reported as `unsupported_field` | low | yes | New stable code `invalid_request` (manager contract amendment in both contract files, plus frontend copy). Unknown fields are still `unsupported_field`. |
| F-4: the `merchant_schema_origin` DDL has no explicit `migrated_v5` ↔ 5 check | info | yes | No change: the other five checks over the two six-value domains already force it by elimination, and `db.py` verifies the record. Changing the DDL would alter the reviewed v6 object definitions for no gain. |

**New tests:** `backend/tests/test_m9_review_fixes.py` adds 30 tests:
- F-1: seven name-position phrases in two contexts never inherit @alex, and ten corrections still merge, including `5 g` and `charge it five grams`;
- F-2: Argon's exact two-turn sequence, and the bare-name amount kept;
- F-3: invalid JSON, a JSON array and an oversized body on both routes give `invalid_request`; an identity field is still `unsupported_field`.

## 6. Regressions after the fixes

| Check | Result |
|---|---|
| Backend | **1857 passed**, 87 subtests |
| Frontend, all real-backend suites | 28 files, **433 passed**; typecheck clean; build OK |
| Offline bench | Identical to §4 and docs/70 |

## 7. Argon focused re-check of `26ff4a8`: APPROVED

**Verdict:** 0 findings of any severity.
- F-1, F-2 and F-3 are **resolved**. F-4 is **closed with no change**.
- The diff `59e28bd..26ff4a8` touches only the 7 stated files.

**Argon's probes:**
- every original probe reproduced against `26ff4a8`;
- an exhaustive sweep of all 36 correction words and unit words in `charge <w> five grams`, `charge um <w> five grams`, `charge to <w> five grams` and `G, five grams`;
- all 12 listed corrections still merge;
- a bare-name answer to "Who should pay 3 GRAM?" still keeps the amount;
- the 12 error codes are identical, in the same order, in both contract files.

**Argon's runs** matched the manager's:
- backend 1857 passed, 87 subtests;
- frontend 433 passed;
- typecheck and build clean;
- the offline bench identical.

**The reviewed and approved application commit is `26ff4a8`.** The kit is built from the commit that adds this section (documentation only).

## 8. Kit rehearsal (scratch HOME, fake simulator, loopback-only network block)

The rehearsal HOME was the M8C rehearsal home, holding a real v5 kit database and aliases. Every step below passed:
- `s setup` upgraded the M8C clone and kept the locked dependencies.
- `s voice`, `s backend` and `s merchants` on v5 **refused**, pointing to `s migrate`.
- `s migrate` made a verified backup (integrity, version, ledger digest), migrated with the merchant ledger digest `(identical)`, and the re-run printed "already v6".
- `s migrate-rollback` restored v5 and moved the v6 state aside, and `s migrate` worked again.
- `s fixtures` gave merchant 2 with the rosters `alex, lina_k, maria_santos`, and wrote the key file `merchant2.key` with mode 0600.
- These commands worked: `s merchants`, `s pair 2`, `s join 2|1 2001 sam_k` (a shared customer), `s suspend 2` / `s activate 2`, `s merchant-key 1` (0600), and their usage errors.
- **Live `TILL_CAPTURE=stats s voice`:**
  - both merchants paired, each with its own `merchant` summary;
  - merchant 2's key was refused on `/seller/today` (401), and a session was refused on `/merchant/me` (401);
  - `/merchant/me` worked with the key;
  - registration gave 201 with a one-time key, and a seed phrase was refused (`seed_phrase_refused`, not echoed);
  - Ask Till "Who are my customers?" answered with 7 customers for merchant 1 and 4 for merchant 2, each its own roster;
  - the server log had no tracebacks.
