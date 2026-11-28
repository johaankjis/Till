# 85. M11 integration, ownership compliance, migration rehearsal and review

**Branch:** `m11/integration`, local only. Nothing has been pushed, merged into `main` or deployed. The M7D live deployment (`9ba6bda`) is unchanged.

| Item | Commit |
|---|---|
| Contract and ownership | `24e3462` (docs/84, `FILE_OWNERSHIP.md`, docs/83 M10 closeout) |
| Reviewed application | **`7726711`** (Argon APPROVED; §7) |

**Manager history:** the M11 contract was written by the Codex manager (`gpt-6.2-astra`). After repeated provider HTTP 400 errors, management resumed with Claude Opus 5.5 (`claude-opus-5-5`), as Johaan instructed. Work was **continued, not restarted**:
- the worker branches and their audit repairs were preserved;
- nothing was applied twice.

## 1. Workers (provider and model verified at launch)

| Role | Provider / model | Thread | Worktree | Branch | Commits |
|---|---|---|---|---|---|
| Backend | claudeAgent / `claude-opus-5-5` | <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A16cb8570-8a52-416c-9b9e-d5d1ed19c5cc%3Adelegate-task%3A593ff552-0f95-4c93-befe-3de54b249708> | `/home/node/.t3/worktrees/Till/t3-1877a250` | `m11/backend` | `3cbf7cc` implementation; `c71f76a` repairs from the first manager audit; `73bf29f` review F-1 |
| Frontend | opencode / `openrouter/z-ai/glm-5.3` | <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A16cb8570-8a52-416c-9b9e-d5d1ed19c5cc%3Adelegate-task%3A02182430-ebe5-4528-a2e9-2c060c9fbfc5> | `/home/node/.t3/worktrees/Till/t3-a05947a0` | `m11/frontend` | `55be3ed` implementation; `722c740` review F-2 |
| Reviewer | antigravity / `gemini-4-argon` | see §6 | separate clean worktrees | read-only | none |

No model was substituted. Fable was not used.

## 2. Integration sequence (backend before frontend, per docs/84)

| Commit | What |
|---|---|
| `26c1238` | Merge `m11/backend` (`3cbf7cc` + `c71f76a`) |
| `8683dcd` | Merge `m11/frontend` (`55be3ed`). **First Argon review.** |
| `758ae15` | Merge `m11/backend` fix `73bf29f` (F-1) |
| `7726711` | Merge `m11/frontend` fix `722c740` (F-2). **Argon re-review** (§6). |

All merges were clean. No conflict needed resolving, because the owners' paths are disjoint.

## 3. File-ownership compliance report

Each worker commit's changed-file list was checked against `FILE_OWNERSHIP.md` with `git diff-tree --no-commit-id -r --name-status <sha>`, before integration.

| Commit | Owner | Files | Within grant | Pre-existing test edited |
|---|---|---|---|---|
| `3cbf7cc` | backend | `backend/app/{live,main,merchants,orders,provision}.py`; new `backend/tests/test_m11_{migration,provisioning,routing,support}.py` | yes | no |
| `c71f76a` | backend | `backend/app/{cli,live,main,orders,provision}.py`; new `test_m11_audit_repairs.py`; own `test_m11_migration.py` | yes | no |
| `73bf29f` | backend | `backend/app/{main,live}.py`; new `test_m11_review_f1.py` | yes | no |
| `55be3ed` | frontend | `g2-app/index.html`, `g2-app/src/{main,merchant-lens,merchant-model}.ts`; new `src/backend-mode.ts`, `src/ui/developer-controls.ts`, `tests/m11-{answer-pages,backend-mode,developer-controls,settlement-selection}.test.ts` | yes | no |
| `722c740` | frontend | `g2-app/src/{backend-mode,main}.ts`; own `tests/m11-backend-mode.test.ts` | yes | no |

- No worker edited another owner's paths, packages, dependencies, deployment files or pre-existing tests.
- The manager edited only `docs/`, `FILE_OWNERSHIP.md` and the external kit. Temporary manager cross-check tests were created only to read real wire frames, then deleted uncommitted (§5).

## 4. Migration rehearsal report

**M11 adds no schema layer:** it stays on v6.

The one v3 guard that blocked a second audited boundary, the trigger `provisioning_boundary_pristine`, is dropped and recreated byte for byte **inside** the single provisioning transaction:
- the canonical trigger is verified first;
- all schema objects are compared before commit;
- any failure rolls the whole transaction back, trigger included.

Argon reviewed and accepted this path.

| Rehearsal | Method | Result |
|---|---|---|
| M10 kit database → M11 code | A populated M10 mock database (3 merchants, 6 orders, 4 payments, 9 memberships), copied twice with the backup API and opened by the **M10** code (`f54c734`) and the **M11** code side by side | Identical: same ledger digest (`9318250c…`), and every table identical (`sellers`, `orders`, `payments`, `payment_allocations`, `seller_customers`, `watcher_checkpoints`, `merchant_profiles`, `merchant_credentials`, `provisioning_boundary`); schema v6; integrity `ok`. **No migration is needed for M10 kit databases.** |
| Pre-M9 v5 testnet file → v6 → second merchant | Backend `test_m11_migration.py`: the pre-M9 binary (`a013d4e`) writes a populated v5 testnet file; the existing `migrate` takes it to v6 | Identical ledger digest; adding merchant B leaves every earlier row unchanged |
| Base v6 binary reads a multi-wallet file | Backend test with `git archive 24e3462` | Opens and verifies, so a rollback to the matching binary needs no downgrade |
| Backup and restore | `backup-check` (exit 0 equivalent, 3 would discard post-backup history, 2 refused) over every table and column with consistent snapshots; restore while stopped | Exact reproduction of the backup; post-backup history is reported, never silently discarded |
| Production (M7D, v5) | **Not performed** | Plan in docs/86 §2 and §5; needs approval |

## 5. Verification at the integrated commit `7726711`

| Check | Result |
|---|---|
| Backend `pytest` (offline) | **1940 passed**, 87 subtests |
| Frontend `vitest` with the real local backend suites enabled | **613 passed** |
| Typecheck and production build | pass |
| Wire cross-check: frontend verifier on the backend's **real** `/health`, `/seller/readiness` and WS snapshot frames | Testnet (2 provisioned merchants) → `testnet-demo`, with registration and mock actions refused. Mock → `mock`. A mid-session mode switch → `unverified`. |
| Backend mode gates | `/demo/*` and `POST /merchants/register` return 404 in testnet-demo |
| Browser (headless Chromium, mock backend with offline voice) | Welcome shows `SIMULATION (M11-verified)`; Developer badge `SIMULATION (verified)`. The M10 flow is unchanged: confirm card `[Discard]` focused, Send, mock settlement `PAID 2 GRAM`, `RECEIPT SENT TO @bob`. The stale developer order selection is cleared on settlement. No console errors. |

**Acceptance coverage** (synthetic only, from the backend M11 suites):
- two and three independently provisioned receivers;
- wrong-wallet codes (`unknown_code`, never credited);
- duplicates, replay, restart, suspend and activate;
- per-merchant invitations (`m_<slug>`, plus `s_1` compatibility), requests and receipts to the order's own chat;
- separate histories, totals and Ask Till answers;
- unaudited receivers never polled and unable to charge;
- failed provisioning leaving no rows and no key file.

**Known intermittent test:** `test_m8_voice_protocol.py::test_no_voice_frame_sequence_reaches_create_order[mocked-live-2]` (mock-mode voice). The backend worker saw it fail under load once; it passed in every manager run and in 18 reruns. It predates M11.

## 6. Independent review (Argon, `gemini-4-argon`, read-only, clean worktrees)

1. **`8683dcd`: APPROVED WITH FINDINGS** (0 high, 0 medium).
   - **F-1 (low, backend):** seller 1 was exempt from the per-merchant receiver audit in `Runtime._sync_watchers` and the local `app.live` commands; readiness `ready` could disagree with `payments.configured`. Fixed in `73bf29f`: one rule for every testnet seller (refuse `receiver_audit_state == unverified`; audited sellers and a genuine legacy-unattested seller 1 keep working); `pair` and `merchant-key` refused; `ready` recomputed. 6 tests, plus mutation checks.
   - **F-2 (info, frontend):** the unpaired `/health` verification never retried after a failed first fetch. Fixed in `722c740`: a bounded, fail-closed retry (in-flight guard, 5 s minimum interval, never while paired or once verified). 6 tests.
   - **Accuracy note:** that report's quote of `verifyBackendMode` did not match the source. Both findings were independently confirmed by the manager in the code before routing, and the re-review was asked to quote verbatim.
2. **`7726711` re-review: APPROVED, no findings.** F-1 and F-2 resolved (§7).

## 7. Final review

**Commit:** `7726711`, the integrated application commit. Later commits are documentation and kit only.
**Reviewer:** antigravity / `gemini-4-argon`, clean worktree, read-only.
**Verdict: APPROVED, no findings.**

The quotes in this report were checked against the source and match, apart from indentation.

- **F-1 resolved.** One rule (`receiver_audit_state == UNVERIFIED` refuses) is applied in `Runtime._sync_watchers` to every testnet seller, seller 1 included. `primary_seller` keeps seller 1's error visible. `pair` and `merchant-key` are refused, while `revoke`, `suspend` and `activate` stay available. `/seller/readiness` adds a blocking `receiver_unverified` requirement and recomputes `ready` (same shape). The reviewer assessed leaving `check_database_alignment` unchanged as **sound**: it keeps other merchants running and operator safety actions usable, and additional-merchant provisioning is already refused when seller 1 is unverified.
- **F-2 resolved.** The pure `shouldRetryHealthVerification` policy retries only while unpaired and unverified, not while in flight, and at most once per 5 s. No retry path reaches registration. There is no duplicate boot fetch and no render loop.
- **Ownership:** `73bf29f` and `722c740` stay within their grants. Across the milestone only the 10 M11 test files were added or changed by their owners; 0 pre-existing tests were modified.
- **Reviewer's runs:** backend 1940 passed; frontend 609 passed / 4 skipped; typecheck and build pass.

## 8. Remaining blockers and limitations

- **No live verification.** Nothing has run against live Toncenter, the Telegram bot or webhook, real testnet transfers, or the production v5 database. Live acceptance (docs/86 §4) needs Johaan's approval.
- **Polling** across receivers is serial, about 1.5 s per read; more than about 3 merchants may approach the staleness limit. Not measured.
- **Approval record.** The approval binding is enforced at commit but not stored as its own audit row (that would need v7).
- **Printed keys.** A console key printed instead of written to `--key-file` is shown after commit; recover by rotating it.
- **Startup alignment.** `check_database_alignment` does not refuse an unverified seller 1 at startup. It is refused at poll, charge and credential level instead, so other merchants keep working.
- **Integrity faults** still block all merchants (intended fail-safe).
- **Browser TESTNET presentation** is evidenced by tests and the wire cross-check; a live testnet companion session has not been run.
- **Carried over:** the physical G2 microphone is still gated; animations stay OFF (M10 flicker); the M10 extended checklist and 90-second timing remain unverified.
