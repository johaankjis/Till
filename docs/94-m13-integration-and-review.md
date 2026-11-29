# 94. M13 integration and review: release candidate `11d7ef4` (application `3ef246c`)

**Reviewed release candidate:** `11d7ef47306fa83942f30da659a7ed4517a17841` on `m13/integration` (Argon **APPROVED, 0 findings**, §7). Its application code (`backend`, `g2-app`, `release`, `deploy/m6c`) is byte-identical to `3ef246c` (Argon **APPROVED, 0 findings**, §5); only the ZimaOS package `deploy/m13` changed. Later commits change documentation only.

## 1. Workers (models verified with `orchestrator_capabilities` before launch; no substitution, no Fable)

| Worker | Provider / model | Branch | Commits |
|---|---|---|---|
| Backend | claudeAgent / `claude-opus-5-5` | `m13/backend` | `d780c48`, `7b28c29`, `3ba63b7`, `e144a2f`, `920bb06`, `1e5990a` |
| Frontend | opencode / `openrouter/z-ai/glm-5.3` | `m13/frontend` | `2d614df`, `490c3da`, `e7028a9` |
| Reviewer | antigravity / `gemini-4-argon` | read-only worktree at `3ef246c` | none |

Integration: `66c51e5` (contract) → `0fe93e7` (nginx handoff) → `432e913` (merge backend) → `3ef246c` (merge frontend).

## 2. Ownership audit (every commit's file list)

- **Backend:** `backend/app/watcher.py` (M); new `backend/tests/test_m13_{pacing,migration_rehearsal,gateway_routes}.py`, `backend/tools/m7d_migration_rehearsal.py`, `deploy/m13/**`; `deploy/m6c/nginx.conf`, one line, under the recorded sequential handoff (FILE_OWNERSHIP, `0fe93e7`).
- **Frontend:** `g2-app/app.json` (M); new `g2-app/tests/m13-release.test.ts`, `release/evenhub/*.md`. No `src/` change was needed.
- **No existing test edited. No protected file edited.** Manager wrote no worker code.

## 3. Blockers closed

| # | Result |
|---|---|
| B-1 pacing | **Real defect.** Slots were handed out in advance, so a caller that woke late started closer than 1.5 s to the next caller's on-time start. `ProviderPacer.begin()` now commits the real start under the lock and makes a late caller wait again; reads still run outside the lock. Under 12 CPU burners: M12 test 200 runs **5 failures → 0**; benchmark minimum start gap 1.336 s → 1.5008 s (150 runs); stress minimum 1.50019 s. Capacity unchanged (5 merchants, slow provider: 26.55–26.70 s against 30 s). The M12 assertion is unmodified. |
| B-2 package | `deploy/m13/` (stages 1–6, `key`, `rollback [--accept-loss]`, `rollback-web`, `status`), published for the RC at `/home/node/artifacts/till-m13-deploy/` |
| B-3 rehearsal | A v5 file written by **M7D's own code** (`git archive 9ba6bda`; correction, paid, after-paid, partial + top-up, late, delayed confirmation, cancelled, receipts) migrates to v7: identical ledger digest, all 78 rows in 25 tables identical, readiness `audited eligible present`, `backup-check` exit 3 (migration tables only), M7D refuses v7, restored v5 reopens in M7D with the same digest (21/21 PASS, in the suite) |
| B-4 manifest | `app.json`: Till 1.0.0, no microphone, `network` permission with a placeholder whitelist (pinned by test until B-5) |
| B-6 gates | `m13-release.test.ts`: no mock, registration or developer controls and a closed voice gate on a remote HTTPS origin, with or without `?preview=1`; animations default OFF |
| B-11 gateway (found by backend) | The M7D gateway did not proxy the merchant console (`/merchant/*`, `/session/logout`): 404 through the public origin. Fixed in `nginx.conf`; `test_m13_gateway_routes.py` (27 checks; 5 fail on the old file). `/merchants/register`, `/demo/*`, `/docs`, `/openapi.json` stay unpublished. |

Manager correction routed to the frontend: the privacy draft promised per-record deletion (impossible: append-only triggers) and omitted Telegram/Toncenter as processors; fixed in `e7028a9`.

## 4. Verification at `3ef246c` (manager)

| Check | Result |
|---|---|
| Backend full suite | **2018 passed**, 87 subtests |
| Frontend full suite, real backend (`TILL_RUN_INTEGRATION=1`) | **716 passed**, 1 opt-in skipped; that one (`TILL_RUN_M3_INTEGRATION=1` voice integration) run separately: **passed** → 717/717 |
| Typecheck, production build | PASS |
| Deployment rehearsal of the **published** RC package (restricted PATH, stand-ins, real migration/check/restore code, M7D-written v5 DB) | A/B stages 1–6 PASS, `M13 DEPLOYMENT VERIFIED`; key stage flag-gated and single-use; C/D rollback after migration and after a stage 3 stop PASS; E rollback refuses on post-backup data, `--accept-loss` PASS; F 10 refusals correct; six-merchant WARNING |
| Merchant isolation, checkpoints, attribution | `test_m9_multi_merchant`, `test_m11_routing`, `test_m11_migration`, `test_m12_watcher_readiness` (all pass) |
| Payment reconciliation | `test_m12_late_payments`, M6–M11 suites (all pass) |
| Mock/testnet separation | `test_m11_review_f1`, `m11-backend-mode`, `m11-developer-controls`, `m12-parity-gates`, `m13-release` (all pass) |
| Five-merchant limit | Confirmed by the post-fix benchmark; `status`/stages warn above five |

## 5. Argon review of `3ef246c`

**APPROVED, 0 findings.** Ran the M13 + M12 watcher tests (47 passed) and `m13-release` (12 passed). Manager spot-check: the quoted `REQUIRED_TOOLS` and `begin()` code match the source.

## 6. Open items

- **B-5** stable HTTPS origin (operator) and **B-10** packaged-app WebView origin / `wss://` whitelist (beta install): block the Even Hub package only, not the testnet launch through the hosted companion (docs/93 §2).
- **Not proven by rehearsal:** real Docker builds and `nginx -t`, uid 10001 ownership, ZimaOS bash, real tunnel/webhook/Toncenter.
- **Cosmetic, nonblocking:** the pacer docstring keeps a slot reserved before another read's completion spaced only start-to-start; Ask Till mid-word name split.

## 7. Package defect found in pre-run review, and re-review of `11d7ef4`

Before the operator ran anything, the manager checked the stage gates against the real code. The stage 1/4/6 `webhook_gate` asserted the keys `url` and `last_error_message`. The real `app.live webhook-info` output (M7D `live.py:119`, RC `live.py:146`) has only `status`, `url_matches_config`, `pending_update_count`, `has_delivery_error` and `scope`. Stage 1 would therefore **always stop** on the host, and the delivery-error check could never fire (the same vacuous check existed in the M7D package). The rehearsal had hidden this with a fabricated reply.

**Fix (backend, `a3c7a81`, `cf71290`; merged `11d7ef4`):** the gate requires `status == "checked"`, `url_matches_config is True` (bound to `<origin>/telegram/webhook` by the prerequisite check `PUBLIC_BASE_URL == origin`) and `has_delivery_error is False`. The rehearsal shim now runs each image's own `app.live.main` with only the Telegram transport replaced, and starts `serve` with the real code up to `create_app`. A stand-in audit table is in the backend report. New refusals: F11 wrong webhook URL, F12 delivery error, F13 URL changed between stages 3 and 4, F14 secret mode 0644.

**Manager rehearsal of the republished package for `11d7ef4`:** all scenarios A–F14 pass as expected; the real keys are printed; `M13 DEPLOYMENT VERIFIED`. Backend suite at `cf71290`: 2018 passed.

**Argon re-review of `git diff 3ef246c 11d7ef4 -- deploy/m13`:** **APPROVED, 0 findings**. It verified the gate against both images' `webhook_admin` and the transitive URL binding, confirmed no secret is printed and failures stop with a `STOP:` line, and confirmed the negative cases.

Manager correction: docs/92 step 12's `backup-check` pointed at an unmounted path; it now mounts the stage 3 verified copy read-only.

## 8. Production incident: stage 3 stopped after the migration (2026-11-28)

**Operator report.** Live run of package `11d7ef4`. Stages 1–2 PASS. In stage 3:
- the verified v5 backup was taken;
- `migrate --backup-verified` to v7 passed with both digests identical;
- migrated rows, readiness (seller 1 audited, eligible, checkpoint present) and audit all passed;
- then `json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)` and `STOP: backup-check gate failed; the RC was not started`.

State left on the host: M7D stopped, the database at v7, the source not swapped. Service is down; no data is lost.

**Cause (reproduced).**
- `backup_check` bind-mounted the check copy of the backup **read-only**.
- `compare_backup` opens it with `?mode=ro` and no `immutable`.
- The file is a WAL-mode database (M7D `PRAGMA journal_mode = WAL`). SQLite must create `-shm` beside it even to read it, so it fails on a read-only mount.
- `backup-check` therefore printed `BLOCKED (backup_refused): backup is not a readable SQLite database` to stderr, exited 2 and wrote nothing to stdout.
- The gate parsed the empty stdout before checking the exit code.
- The rehearsal shim did not enforce read-only mounts. The published package's `rollback` uses the same check and would also have failed.

**Fix (backend `af6ca4f`, merged `77371fb`; deploy/m13 only, application unchanged).**
- `backup_check` mounts the dedicated check copy read-write and `cmp`s it against the verified backup before and after. `backup/` is never mounted.
- The gate reads the exit code and stderr first and stops with a clear line.
- The shim enforces read-only mounts, which reproduced the production symptom exactly.
- New `resume-3` for the post-migration stop. It refuses unless every precondition holds: backup digest, migration logs, the database equal to the post-migration baseline, M7D stopped, source not swapped, user_version 7. It never re-runs the migration.
- `mkpkg.sh --scripts-from` builds a **recovery package**: `TARGET_SHA` and the bundle stay `11d7ef4` (byte-identical) and the scripts come from `af6ca4f` (`SCRIPTS_SHA`).

**Rehearsal (manager, clean ports, read-only mounts enforced):**
- R1: the published package reproduces the failure; the recovery package then passes `resume-3` and stages 4–6 (`M13 DEPLOYMENT VERIFIED`).
- R2: rollback from the same state PASS.
- R3a–e: correct refusals (changed database, stage 3 already passed, M7D running, another target, the old package's rollback).
- Backend suite: 2018 passed.

**Argon review of `git diff 11d7ef4 77371fb -- deploy/m13`:** **APPROVED, 0 findings**. Argon's own recovery rehearsal also passed R1–R3e.

**Recovery package:** `/home/node/artifacts/till-m13-recovery/`, `SHA256SUMS` `dee4b0d7de21f9588da46c5c81a199d0e4fec39656174c74505829990f702703`.

## 9. Stage 6 stopped on the preservation proof (2026-11-28)

**Operator report.** Recovery package (scripts `af6ca4f`): `resume-3` and stages 4–5 PASS. Stage 6 passed every functional check (poll, stop/restart, ledger, probe, webhook, edge, console routes), then `preserved_gate` stopped: `700619 till`, `2175966 other` unchanged, `+2792777 other`, `STOP: cloudflared.txt changed`. The RC is running and serving; `stage6.ok` absent.

**Cause.** The gate demanded byte-identical lists of all cloudflared processes and non-Till containers, so any third-party process started during the deployment window failed it permanently. It also stopped at the first differing file, so config digests, secret metadata and the database inode were never compared on the host. The package's promise is narrower: it never touches a non-Till container or cloudflared process.

**Fix (backend `d58c7ea`, `8a3825a`, `87a4f38`; merged `1e5534d`; deploy/m13 only, application identical to `11d7ef4`).** All five files are compared and every difference is listed. Config, secret metadata and inode stay strictly identical. Every stage-1 cloudflared line and non-Till container line must survive unchanged; the Till tunnel must be exactly the stage-1 PID. A new process is a STOP if it has the Till role or its arguments reference `:18680/1/2` or the origin host, otherwise a `NOTE`; arguments are never printed. Earlier `after-*` files are kept as `*.failed-<TS>`. Snapshot format unchanged, so the host's stage-1 files stay valid.

**Rehearsal (`rehearse-preserve.sh`, manager and Argon independently):** P reproduces the live stop with `af6ca4f`, then a rerun of stage 6 with `87a4f38` from that state gives NOTE + `M13 DEPLOYMENT VERIFIED`; N1 replaced Till tunnel STOP; N2 pre-existing tunnel gone STOP; N3 new tunnel targeting :18680 STOP; N4 token argument NOTE, token in no log; N5 config + secret metadata both listed, STOP; N6 new container NOTE; N7 stopped container STOP. Backend suite 2018 passed (worker).

**Argon review of `git diff af6ca4f 87a4f38 -- deploy/m13`:** **APPROVED, 0 findings.**

**Recovery package 2:** `/home/node/artifacts/till-m13-recovery-2/` (`TARGET_SHA` 11d7ef4, `SCRIPTS_SHA` 87a4f38, bundle byte-identical), `SHA256SUMS` `1ffc0b338bb519d093226162fa69ed7e99ed192823a86285426b139f4bb32707`.

## 10. Merchant B blocked: never-used receiving wallet (2026-11-28)

**Operator report.** Merchant A passed end to end (0.1 GRAM, order `TILL-P7QG9EAAD465`). Merchant B was provisioned and paired with a new, empty W5 testnet wallet. B's watcher reports `history_unverified: account state response is invalid: expected exactly one account`.

**Cause (two independent facts, from the code and the project's own testnet captures):**
1. **Response parsing.** `parse_account_state` (`backend/app/watcher.py:215`) assumed that a never-used account appears as one entry with null head fields, and `test_m6d_r2_history_head.py` pins `{"accounts": []}` as invalid. That assumption was never observed live (seller 1's wallet was active). The open-source Toncenter v3 indexer (`toncenter/ton-index-go`, `buildAccountStatesQuery` on `latest_account_states`, no placeholder row; the 404 branch is commented out) returns `{"accounts": []}` for an address it has never seen. So every poll of B fails, as a transient `invalid_response`: B's charges are blocked, nothing latches, and merchant A is unaffected (the shared backoff uses any merchant's healthy poll).
2. **Provisioning accepts a receiver Till cannot use.** `merchant-plan` captures the boundary from the transaction listing only (empty → a valid null/null boundary) and never checks that the wallet is deployed. But `payments._normalize_record` accepts only credits whose compute and action phases ran. The first credit to a never-used address is `orig_status uninit`, `aborted: true`, `compute_ph` skipped `no_state`, no action phase: the real testnet fixture `customer_desc.json` has exactly this shape. After the boundary, that is an unsupported record that blocks the merchant permanently (`test_unsupported_post_boundary_row_blocks_across_restart`; no skip or reset exists).

**Consequence.** Fixing (1) alone would make B "healthy" but unable to accept any payment until the wallet is deployed. Activating B's wallet now (funding it, or deploying it from the wallet app after funding) would itself create that unsupported record and block B permanently. **Nothing may be sent to B's address.**

**Resolution (no code, no deployment):** keep merchant 2 untouched, or, with approval, `suspend` it (audited, reversible, keeps orders, payments, history, boundary and audit) so it is no longer polled. With approval, onboard a second merchant B with an **active** testnet wallet (`walletStates` status `active`) and continue docs/92 step 10 with it. docs/92 step 10 now states the active-wallet rule.

**Post-launch fixes (not in M13, need review and a deployment):** `parse_account_state` treats `{"accounts": []}` as a never-used account (safe under the docs/42 §3 state table: only an empty listing and a null/null checkpoint are accepted); `merchant-plan` refuses a receiver whose wallet state is not `active`, explaining why.
