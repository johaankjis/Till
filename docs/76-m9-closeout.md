# 76. M9 closeout (provisionally accepted for simulation)

**Status:** M9 is **provisionally accepted for simulation** (user decision, 2026-11-28).

| Item | Value |
|---|---|
| Branch | `m9/integration` |
| Reviewed application commit | `26ff4a8` (Argon exact-commit review of `59e28bd`, fixes, re-check APPROVED; docs/75) |
| Kit commit | `4617496d9a824294d7797e6237c5f7c5a71d9a37` (documentation only on top of `26ff4a8`) |
| Payment mode | Mock chain only; no testnet or real transfers |

## 1. Mac manual validation reported by the user

| Area | Result reported |
|---|---|
| Kit integrity and `s setup` | Passed |
| Schema v5 → v6 migration (`s migrate`) | Passed |
| Data preserved by the migration | 8 existing payments, 6 orders and 1 watcher checkpoint |
| Merchant ledger digest | Unchanged before and after the migration |
| Two merchants | Sam's Coffee and Noor Bakery, each paired independently |
| Customer counts | Sam's Coffee 6, Noor Bakery 3 |
| Shared customer | Alex's payment histories stayed separate per merchant |
| Mock settlement | Noor Bakery created and settled mock order `TILL-S7KWV6HRYZR9` for 3 GRAM |
| Today's sales after that | Sam's Coffee 0 GRAM, Noor Bakery 3 GRAM |
| Sessions | Independent logout and re-pairing passed |
| Isolation | No cross-merchant data leakage observed |

## 2. Not verified

- **The extended M9 checklist** (M9.md N-1..N-24 beyond the items above) **remains unverified on the Mac.** Not every checklist item is claimed to have passed. In particular, these were not reported:
  - the seed-phrase and private-key refusals (N-3, N-4);
  - registration through the companion (N-5, N-6);
  - suspend and activate (N-19, N-20);
  - the credential-separation `curl` checks (N-21, N-22);
  - the S-1 unknown-name phrases (N-15, N-16) on the Mac;
  - the M8C regression rerun (N-23) and `s bench-stacks` (N-24).

  All of these do pass in the automated suites (docs/75 §4), but that is not Mac evidence.
- No physical G2 validation and no real-microphone validation (unchanged from docs/71).
- Testnet stays single-merchant (docs/72 §7). Multi-merchant behaviour is simulation evidence only.

## 3. Open risks carried into M10

- One merchant's faulted watcher blocks charges for every merchant (docs/75).
- Rate limits are per process and held in memory.
- One known flaky test from an earlier milestone.

M10 must not change M9 backend or payment semantics (docs/77 §2).
