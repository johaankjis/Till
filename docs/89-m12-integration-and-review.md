# 89. M12 integration, ownership compliance, rehearsals and review

**Branch:** `m12/integration`, local only. Nothing has been pushed, merged into `main` or deployed. M7D `9ba6bda` is unchanged.

| Item | Commit |
|---|---|
| Base | `9c263bf` (M11 kit, application `7726711`) |
| Contract | `79c0954` (docs/87, docs/88, `FILE_OWNERSHIP.md`) |
| Reviewed application | **`561aae3`** (Argon APPROVED; §6) |

## 1. Workers (provider and model verified at launch; no substitution; no Fable)

| Role | Provider / model | Thread | Worktree | Branch | Commits |
|---|---|---|---|---|---|
| Backend | claudeAgent / `claude-opus-5-5` | <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3Aef4cde3a-6d50-4d50-8482-5aeea66fb21a%3Adelegate-task%3A64a01639-3042-4466-b658-c05c14904df9> | `/home/node/.t3/worktrees/Till/t3-88c2e994` | `m12/backend` | `e685ce3` implementation; `92f8fa0` mock-chain lock and the manager-approved M11 test change |
| Frontend | opencode / `openrouter/z-ai/glm-5.3` | <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3Aef4cde3a-6d50-4d50-8482-5aeea66fb21a%3Adelegate-task%3A8c23fba3-894f-41ac-93f0-c3f96e6f4775> | `/home/node/.t3/worktrees/Till/t3-d8bd2ff4` | `m12/frontend` | `4696157` implementation; `8f124d1` 640–1023 px app-bar overflow fix (found by the manager) |
| Reviewer | antigravity / `gemini-4-argon` | <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3Aef4cde3a-6d50-4d50-8482-5aeea66fb21a%3Adelegate-task%3A9d62516b-c5e2-4613-b516-cdbb2139e334> | clean worktree | read-only | none |

## 2. Integration (backend before frontend; all merges clean)

| Commit | What |
|---|---|
| `8a4ce19` | Merge `m12/backend` (`e685ce3` + `92f8fa0`) |
| `c2e26ae` | Merge `m12/frontend` (`4696157`) |
| `561aae3` | Merge `m12/frontend` fix `8f124d1`. **Reviewed.** |

## 3. File-ownership compliance

| Commit | Files | Within grant | Pre-existing tests |
|---|---|---|---|
| `e685ce3` | `backend/app/{cli,db,live,main,orders,provision,readiness,watcher}.py`; new `provisioning_audit.py`, `schema_v7_provisioning_audit.sql`, `backend/tools/watcher_bench.py`, `test_m12_{late_payments,migration,provisioning_audit,watcher_readiness}.py` | yes | 39 **mechanical** pin edits in 7 files (docs/88 §3.A) |
| `92f8fa0` | `backend/app/mock_state.py`; new `test_m12_mock_concurrency.py`; `test_m11_migration.py` | yes | **Manager decision:** `test_m11_migration.py:211-217` asserted that the old v6 binary opens a migrated file. docs/88 §3.A requires old binaries to **refuse** v7, so it now asserts that `24e3462` refuses it with "unsupported schema version 7" and leaves it untouched. This is a stronger assertion of the new contract, not a weakening. |
| `4696157` | `g2-app/index.html`, `g2-app/src/{main,merchant-lens,merchant-model,merchant-nav,types,ws-client}.ts`, `src/ui/dashboard-model.ts`; new `src/expiry-notice.ts`, `tests/m12-{ask-till-pages,exceptions,expiry-notice,parity-gates}.test.ts` | yes | none |
| `8f124d1` | `g2-app/index.html`; new `tests/m12-app-bar-layout.test.ts` | yes | none |

The manager audited every changed line in pre-existing tests (`git diff 79c0954 e685ce3`). They are only:
- schema version numbers (6 → 7, "future" 7 → 8);
- the "Schema vN ready" and "unsupported schema version N" strings;
- one combined assertion that still checks both versions;
- the migratable-versions tuple.

No assertion was removed. The reviewer confirmed the same.

The manager edited only `docs/`, `FILE_OWNERSHIP.md` and the external kit. Temporary cross-check tests were created only to read real wire frames and were deleted uncommitted.

## 4. Verification and rehearsals

| Check | Result |
|---|---|
| Backend `pytest` (offline) | **1981 passed**, 87 subtests |
| Frontend `vitest` with the real local backend suites | **686 passed** |
| Typecheck and production build | pass |
| Watcher benchmark (§4.1) | Reproduced the worker's results |
| Migration rehearsal (§4.2) | pass |
| `exceptions` wire cross-check | Real backend `order_detail` frames (late ×2 on an expired order, excess 4→5, partial 1 of 3, no payments) decoded by the frontend. Copy: "Late payment after expiry … The order stays expired", "Overpaid: Requested 4 GRAM; applied 5 GRAM; 1 GRAM extra", "Partial payment: Applied 1 GRAM of the requested 3 GRAM". The refund note appears on late and excess. No `exceptions` → the M11 detail. `today` = 1 paid order, 4 GRAM (the requested amount only). |
| M11 contract cross-check on the M12 backend | Testnet (2 provisioned merchants) → TESTNET, with registration and mock actions refused; mock → SIMULATION; a mode switch → unverified; `/demo/*` and registration return 404 in testnet |
| Browser (headless Chromium, M12 mock backend) | Lens `ORDER EXPIRED` / `1 GRAM \| @bob` / `Payment not received`, then auto-return to Home, no repeat after a later snapshot. Late-payment detail panel correct (Requested / Applied 0 / Extra, two late payments with `tx_ref`, "The order stays expired.", "Handle any refund outside Till."). No clipped nav label and no horizontal overflow at 390/640/700/768/900/1023/1024/1100/1280/1440, prod and `?preview=1`, after `8f124d1`. No console errors. |

### 4.1 Watcher benchmark (synthetic, scaled; 1.5 s pacing; 5 s poll interval; 30 s staleness limit)

| Merchants | Healthy worst staleness | Slow provider: healthy merchants' worst staleness, M12 / M11 serial | Failing provider: others' worst staleness |
|---|---|---|---|
| 1 | 6.9 s | n/a | n/a |
| 3 | 13.9 s | **18.5 s** / 53.4 s | 12.1 s |
| 5 | 20.8 s | **26.8 s** / 60.4 s | 19.1 s |
| 10 | **38.3 s (stale)** | 44.2 s / 77.8 s | 36.2 s |

The minimum spacing between provider requests was ≥ 1.5 s in every multi-merchant run. **Capacity limit:** at most 5 merchants per process at a 5 s poll interval (docs/90 §2).

### 4.2 Migration and rollback rehearsal (synthetic copies)

| Path | Result |
|---|---|
| A populated M11-era kit v6 database (3 merchants, orders, payments, verified backup-API copy) under the M12 binary | Refused until migrated: "requires the offline audited migration to v7" |
| `migrate --backup-verified` v6 → v7 | `Provisioning audit layer (v7) … (identical)`. Ledger digest `2a7a0c07…` before and after. |
| M11 binary (`73bf29f` / `7726711` backend) on the v7 file | `SchemaError unsupported schema version 7` |
| Restore the verified v6 backup, open with the M11 binary | Opens; v6; same digest |
| Backend suites | v6 → v7 with exact, excess, partial, late and after-paid data written by the real M11 binary; v5 → v6 → v7 and v5 → v7 with identical digests; interrupted and killed migration leaves v6; `backup-check` across v1–v7; hash-chain tampering stops startup |

### 4.3 Observation 3 (three late records)

**Cause:** each `POST /demo/transactions` (developer LATE button or manual form) fabricates a **new** mock transfer, with a new logical time and hash. The button stays enabled after a click, so three clicks give three distinct late rows. This is **not** a backend duplication.

Repeated deliveries of one transfer always give **one** row:
- re-poll;
- restarts replaying the mock chain;
- the same observation submitted twice;
- a batch repeating it;
- a provider page listing it twice.

## 5. Acceptance (docs/88 §6)

| Requirement | Evidence |
|---|---|
| Explicit expiration notification | Frontend tests, plus the browser check (§4) |
| Correct late-payment details without reopening orders | Backend tests, the wire cross-check and the browser panel |
| Synthetic duplicate and replay checks | `test_m12_late_payments.py`, `test_m12_mock_concurrency.py` |
| Accurate totals after exceptional payments | Backend tests and `today` in the wire cross-check |
| Persistent provisioning audit | `test_m12_provisioning_audit.py` (append-only, hash chain, same transaction, no secrets, verified at start) |
| Watcher scaling measurements | §4.1 |
| Startup readiness validation | `test_m12_watcher_readiness.py`; the stderr readiness table |
| Migration and restore rehearsal | §4.2 |
| No M11 regression | Full suites, the M11 wire cross-check, and the M11 checks inside `s m12-check` |
| Independent review of the exact final application SHA | §6 |

## 6. Independent review (Argon)

**`561aae3`: APPROVED. 0 findings at any severity.**

The reviewer verified all six priority areas with quotes:
- accounting and exceptions;
- the v7 audit (append-only triggers, chain trigger, same-transaction `_audit`, flag names only, startup `_verify_audit`, `backup-check` v1–v7);
- watcher concurrency (shared pacer, one flight per merchant, the cycle budget, the global fault latch, the mock-chain lock);
- the readiness rule and stderr table;
- frontend deferral, copy and gating;
- ownership, including every pre-existing test edit.

The reviewer's runs: backend 1981 passed; frontend 682 passed / 4 skipped; typecheck and build pass.

**Accuracy note:** the quotes spot-checked by the manager match the source. One citation names a non-existent `g2-app/src/ui/preferences.ts`. The animations default lives in `src/storage.ts`, which M12 did not change, so the OFF default stands.

## 7. Remaining deployment blockers

Listed in full in docs/90 §6:
1. Johaan's approval.
2. The supervised production v5 → v7 migration.
3. Live Toncenter multi-receiver latency against the 5-merchant capacity limit.
4. Telegram delivery for additional merchants.
5. The docs/86 §4 controlled live acceptance.
6. Physical G2 unverified; microphone disabled; animations OFF.
