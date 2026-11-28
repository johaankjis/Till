# 94. M13 integration and review: release candidate `3ef246c`

**Reviewed release candidate (application):** `3ef246c6232f861ecc263f8401dd464133d76cd0` on `m13/integration`. Argon **APPROVED, 0 findings**. Later commits on `m13/integration` change documentation only.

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
