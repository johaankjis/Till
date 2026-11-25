# 41. Milestone 6D results: audited initial provisioning boundary

**Implemented and verified offline. Nothing was provisioned, registered, deployed or transferred.** The user approved decisions (a)–(d) of [docs39](39-m6d-initial-provisioning-boundary-proposal.md) at proposal commit `9a3453b6e3cba1d3447e91becfdbc65c8879b4af`. The handoff is [docs40](40-milestone-6d-handoff.md). Local branch: `milestone-6d/initial-provisioning-boundary`. Nothing was pushed or merged into main.

## Provenance

| Item | Value |
|---|---|
| Interim manager | Claude Code `claude-opus-5-5` (Codex unavailable) |
| Worker | One isolated Claude Code (`claudeAgent`) `claude-opus-5-5`, with no sub-delegation, no Fable and no substitution. <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A96bf3ed4-9823-4a18-a6d6-f702e982d009%3Adelegate-task%3A2c92b3e6-d0fd-4f57-9904-776dfe340607> |
| Worker worktree / branch | `/home/node/.t3/worktrees/Till/t3-484fade1`, `t3/484fade1` (T3-assigned name) |
| Clean handoff base | `10bc8ee351616420d044e332dd44a02515a3f750` (approval + handoff on top of the proposal commit) |
| Worker source commit | `58f0b27c0551ded962e31065f91928f3fb6725c0` |
| **Runtime integration** | **`2154fe57ad6f2cae2655a87eb6a316e3e5898edf`** (cherry-pick of the worker commit, with identical content) |

The worker changed `backend/app/` and backend tests only. New files: `schema_v3_boundary.sql`, `boundary.py`, `tests/boundary_support.py` and `tests/test_m6d_provisioning_boundary.py`. Modified: `db.py`, `orders.py`, `journal.py`, `provision.py`, `live.py`, `cli.py`, `main.py`, plus five adapted test files. Frontend, probes, dependency locks and Dockerfiles are unchanged. The manager changed docs, the runbook and the operator helper only. No credentials, operator databases, live/paid APIs or wallet operations were used.

## Implemented contract

- **Schema v3 (additive):**
  - Immutable `provisioning_boundary` (`captured_head`, `empty_account` or `simulation_empty`), `pre_boundary_evidence`, `legacy_unattested_boundary` and `boundary_schema_origin`. All reject UPDATE and DELETE.
  - SQLite triggers:
    - A checkpoint INSERT requires the matching, fully populated boundary.
    - A boundary INSERT requires a pristine database (the whole file for live kinds, the seller only for `simulation_empty`).
    - Evidence must be appended in chain order before the seal.
    - Payments, journal evidence and dispositions at LT ≤ head, or with any pre-boundary hash or LT, are rejected.
    - New identities require canonical LTs.
  - The M6B no-reset, no-delete and advance-requires-batch triggers are unchanged.
- **Complete pre-Till history.** The chain must reach the zero predecessor within the watcher bounds (20 rows/page, 100 pages, 45 s). Identity, account, finality and non-emulated status are verified. There is no truncation path.
- **Positive credits preserved, never sales.** Observed facts are disclosed per row. Positive credit is counted and summed exactly as decimal strings. No assessment, profile validator, disposition, payment or allocation is ever created for a pre-boundary row.
- **Two-phase CLI.**
  - `provision-plan` is read-only and creates no file.
  - `provision --confirm-boundary <head_lt>:<plan_digest>` (`empty:<digest>` for an empty account) recaptures and fails closed on any head or evidence change (`plan_mismatch`).
  - It builds in an `O_EXCL` temp file under an `flock`, runs one `BEGIN IMMEDIATE` transaction, `integrity_check`, WAL truncate and clean close, then a read-only re-verification of every digest.
  - It re-reads the head independently (`head_moved`), then fsyncs, uses `os.link` (which never overwrites) and fsyncs the directory.
  - Any failure removes the temp file, the lock and its own published link.
- **Startup** verifies exact objects, provenance, evidence SHA-256, the chain, manifest, disclosure, plan digest and boundary digest.
- **Migration.** v1→v3 and v2→v3 run only through `app.cli migrate --backup-verified`, in one transaction. Existing checkpoints get a `legacy_unattested_boundary` disclosure; no boundary is fabricated. Older binaries refuse v3. The immutable v2 `legacy_audit_boundary` keeps `to_schema_version = 2` and continues to describe the journal layer. The v3 layer has its own `boundary_schema_origin`.
- **Mock mode.** `app.cli provision` and `provision_mock` keep the same operator experience on a fresh database and record `simulation_empty`. Existing v2 mock databases (for example on the Mac) need the documented offline `app.cli migrate --database … --backup-verified` before starting with this release.
- **Diagnostics.** Authenticated `/seller/readiness` shows the boundary summary. Raw evidence is never on public pages, `/health` or in logs.

### Plan digest and LT comparison

- **Plan digest:** SHA-256 over the `till-cjson.v1` encoding of `till-provision-plan.v1`. It covers the plan/encoding versions, network, receiver, kind, head, predecessor-zero flag, the ordered rows (identity, predecessor, raw SHA-256, byte length) and the disclosure. It excludes capture time and provider. The exact encoding is in the `app/boundary.py` docstring.
- **LT comparison:** `a ≤ b ⇔ len(a) < len(b) ∨ (len(a) = len(b) ∧ a ≤ b)`, over canonical decimal text, with no float or int64 cast.

### Genuine-fixture result

The four committed 2026-11-25 records, replayed through a fake client, give:

- head LT `112006266000003`
- plan digest `df7bdd79982634cc237caa515c0545c7d278c2809f8e7af623eb15278075a9c5`, pinned in a test
- 4 rows retained byte-exact
- 3 positive-credit rows totalling `2101000000` nano
- zero assessments, dispositions and payments

This is the expected live plan **only if** the wallet has had no further activity and the provider still serves identical rows.

### Contract interpretations accepted by the manager

- **Insert order.** Inside the single transaction the boundary row precedes its evidence, because of the foreign key. It is still one atomic commit.
- **Pristine scope.** It is per-seller for `simulation_empty` only. That kind excludes nothing and keeps multi-seller mock and test setups working. Live kinds require a whole-file pristine database.
- **Finality.** Finalized, non-emulated rows are required. This is stricter than the contract text, and it fails closed.
- **Capture limits.** Pre-Till history is capped at 2,000 rows by the existing watcher bounds. Larger history refuses provisioning; it does not truncate.
- **Engine API.** `initialize_checkpoint` now only creates `simulation_empty`. Non-empty boundaries require `provision_boundary` with a full capture.

## Verification at runtime integration `2154fe5`

Rerun by the manager in the main checkout:

| Command | Result |
|---|---|
| `backend/.venv/bin/python -m pytest backend/tests -q --tb=short` | **821 passed, 87 subtests** (705 before + 116 new); 1 existing Starlette/httpx deprecation warning |
| `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test` | **86 passed, 10 files**. See the flake note below |
| `npm --prefix g2-app run typecheck` | Passed |
| `npm --prefix g2-app run pack` | Passed; 69,036 bytes (unchanged) |
| `npm --prefix probes/stt test` | 27 passed |
| `python3 -m unittest` in `probes/ton` | 6 passed |

**Frontend flake (existing, not a regression).** The localhost E2E test's teardown can exceed its 5 s `server shutdown` wait after all 86 assertions pass. Over 8 full runs at `2154fe5` this happened twice. A side-by-side comparison of that single test file failed 1/15 at the pre-M6D base `10bc8ee` and 0/15 at `2154fe5`. All assertions passed in every run. No test was changed.

The new suite covers the docs39 §4 matrix:

- genuine replay;
- misclassification attempts through the engine API and raw SQL;
- post-boundary payment and blocking with restart;
- never-reset and never-advance cases;
- a failure and a real SIGKILL injected at each of 19 provisioning steps;
- concurrent provisioners (threads and 4 processes);
- capture integrity: gap, account, duplicate, predecessor, finality, bounds, head movement and acknowledgement mismatch;
- v1/v2→v3 migration, including interruption;
- startup tamper detection.

**Deliberate test adaptations**, each asserting the new contract:

- **`test_orders_ledger`:** non-empty `initialize_checkpoint` is refused.
- **`test_m4_operator`:** `capture_checkpoint` is replaced by `capture_boundary`, and a bare `Checkpoint` is refused.
- **`test_m4_application` and `test_m6a_runtime_reliability`:** empty testnet provisioning now uses an audited `empty_account` capture.
- **`test_m6b_audited_history`:** migration targets v3, the future version is 4, and the v1 migration asserts no fabricated boundary plus matching unattested rows.

## Deployment artifacts

- [Runbook](../deploy/m6c/README.md): adds §0 (in-place upgrade of an existing M6C preparation) and the two-phase §6 provisioning, and moves backend image tags to `till6c-backend:2154fe5`. `till6c-web:ebce9c5` stays, because `g2-app`, the locks, both Dockerfiles and `nginx.conf` are byte-identical.
- [Operator helper](../deploy/m6c/operator-functions.sh): uses `till6c-backend:2154fe5`.
- [Docs30](30-milestone-6-execution-plan.md) carries the approved decision (b) amendment. [Docs05](05-payment-flow.md), [docs21](21-live-demo-setup.md) and [docs37](37-milestone-6c-deployment-preparation.md) are updated to match.
- The replacement bundle is `till-m6d-bundle.tar.gz`. It contains the exported runtime tree at `2154fe5`, this commit's `deploy/m6c`, and `RUNTIME_BASE_SHA` / `DEPLOYMENT_PREPARATION_SHA` marker files. Artifact: `/home/node/artifacts/till-m6d/till-m6d-bundle.tar.gz` (195 files, 630,271 bytes). It is outside the repository.

  - SHA-256 `9c360015c50ea0a2de9cbf1e256a7a93401ec37705bf8f72411550193de1f7a9`, with a companion `.sha256` file.
  - Markers: `RUNTIME_BASE_SHA=2154fe57ad6f2cae2655a87eb6a316e3e5898edf`, `DEPLOYMENT_PREPARATION_SHA=fbe0a6614952faa3651b27c89bdc7489074b786c`. The bundle cannot contain the commit that records its own checksum, so this follow-up commit is docs-only.
  - Verified:
    - the checksum;
    - every file's git blob hash matches the `2154fe5` tree plus the `fbe0a66` `deploy/m6c` overlay;
    - all §0 upgrade identity checks pass against the original M6C bundle (`g2-app`, lock, both Dockerfiles, `nginx.conf`, template, credential helper);
    - the image layout (`backend/app` only) imports schema v3;
    - **the full backend suite run from the extracted bundle: 821 passed, 87 subtests**;
    - a byte-identical deterministic rebuild.
  - The previous M6C bundle (`e49926ef…`) is retained, not replaced.

## Limitations and remaining gates

- **Not verified here:**
  - Docker is not available in this container, so the image build is not proven on ZimaOS. The Python base digest and the hash-locked dependency file are unchanged from M6C.
  - Live Toncenter finality/field availability for `provision-plan` has not been checked live.
- **SIGKILL between `os.link` and temp cleanup** leaves the complete, verified database at the final path plus a stale temp name that must be removed by hand. Earlier kills are cleaned up on the next run, under the lock.
- **Locking** uses `flock` and assumes a local filesystem. `state/` is a local bind mount.
- **Integrity scope:** digests and triggers guard application writes, not an administrator editing SQLite files.
- **Separate approvals** are still required for: the §0 upgrade on ZimaOS, the read-only `provision-plan`, the boundary acknowledgement and `provision`, backend/gateway start, webhook registration, customer onboarding and any transfer. The WalletV5R1 activation profile (docs38) is still not implemented, and is not needed for this boundary.

## Addendum: provider pacing reliability patch (M6D-R1)

**Approved by the user on November 25, 2026, after a ZimaOS diagnosis.** The first confirmed `provision` run stopped with `BLOCKED (provider_unavailable): history read failed: WatcherNetworkError` and created nothing. Read-only diagnostics on ZimaOS found:

- a single request: pass;
- a burst like provision: requests B1 and B2 pass, B3 returns **HTTP 429**;
- the same three requests spaced 1.5 s apart: all pass;
- head unchanged at `112006266000003`;
- state directory empty.

Cause: `provision` sends three anonymous reads back to back (history page, the capture's head re-read, the pre-publish head re-read), and the anonymous testnet provider rate-limits the third. The old message hid the status because it kept only the exception type.

Implemented directly by the interim manager (Claude Code `claude-opus-5-5`), with no worker and no Fable. **Runtime commit `d196617cadfa7be5e9b7a0238a2fcd4950093461`**, based on `5bf675c`:

- **Spacing.** `boundary.PacedHistoryClient` wraps every provisioning read: `provision-plan`, the capture pages, the capture head re-read and the pre-publish head re-read. One pacer is shared per run. Each read starts at least `ToncenterClient.provisioning_min_interval` (**1.5 s**) after the previous one ends. Offline fixture clients default to 0. Ordinary watcher polling is unchanged.
- **Bounded 429 backoff.** Only HTTP 429 (`WatcherRateLimited`, a `WatcherNetworkError` subclass, so watcher polling treats it as before) is retried, at most **3 times**. The waits are 2, 4 and 8 s, never less than 1.5 s and **never sooner than `Retry-After`** (delta-seconds or HTTP-date). A single wait is capped at 20 s, and cumulative waits per run at 45 s. If `Retry-After` exceeds 20 s, provisioning stops at once with no retry. Exhaustion fails closed with `provider_rate_limited`. The existing 45 s capture time bound still applies; with pacing, that limits capturable pre-Till history to roughly 30 pages, which is ample for this 4-row wallet and still refuses rather than truncates.
- **Sanitized, actionable errors.** `WatcherNetworkError` now carries `category` and `status`, so no message text is parsed. Provisioning refusals map to `provider_rate_limited`, `provider_timeout`, `provider_unavailable` (HTTP 5xx), `provider_unreachable`, `provider_access_refused`, `provider_http_error` and `provider_invalid_response`. Each says what to do and that nothing was provisioned. No provider body, URL, account or credential is included. Non-429 errors are not retried.
- **Unchanged:** plan digest (still `df7bdd79…a9c5` for the genuine window), evidence capture and retention, every validation, `plan_mismatch` and `head_moved`, atomic temp-file/link publication and the schema. Rows pass through the pacer untouched.

### Verification at `d196617`

| Command | Result |
|---|---|
| `backend/.venv/bin/python -m pytest backend/tests -q --tb=short` | **870 passed, 87 subtests** (821 + 49 new in `test_m6d_provider_pacing.py`); 1 existing deprecation warning |
| `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test` | 86 passed, 10 files (two consecutive runs) |
| `npm --prefix g2-app run typecheck` / `pack` | Passed; 69,036 bytes |
| `npm --prefix probes/stt test`; `python3 -m unittest` in `probes/ton` | 27 passed; 6 passed |

The new tests cover:

- `Retry-After` parsing;
- the real `ToncenterClient` over a fake HTTPS connection (429 with and without `Retry-After`, 5xx, 404, 401/403, timeout, transport, body never surfaced);
- spacing of every provisioning read with an unchanged plan digest;
- the exact ZimaOS B3 case (retried, with a database **identical** to an unthrottled run: boundary, evidence, checkpoint, no payments/orders/dispositions);
- `Retry-After` respected, 2/4/8 s backoff, retry exhaustion, the `Retry-After` and total-wait bounds (all leaving an empty directory);
- a head change during backoff giving `plan_mismatch`, a head move after a 429 giving `head_moved`, and a continuity gap still refused after a retry;
- non-429 errors failing closed without retry;
- the CLI's `BLOCKED (provider_rate_limited)` message.

A mutation check confirmed the tests catch the removal of spacing (5 failures) or of retries (10 failures).

The runbook §0 is now a generic backend-only in-place upgrade from `ebce9c5` or `2154fe5` to `d196617`. It uses Python comparisons because ZimaOS has no `diff`. The backend tag is `till6c-backend:d196617`; the web image stays `till6c-web:ebce9c5`.

### Replacement bundle (M6D-R1)

- Artifact: `/home/node/artifacts/till-m6d-r1/till-m6d-r1-bundle.tar.gz` (197 files, 643,339 bytes), outside the repository, with a companion `.sha256`. The earlier `till-m6d` and `till-m6c` bundles are retained.
- SHA-256 `0da691116eef1a9de3a18dfde410bfbf405248cc25aca2eb0308e30ee8a2085c`.
- Markers: `RUNTIME_BASE_SHA=d196617cadfa7be5e9b7a0238a2fcd4950093461`, `DEPLOYMENT_PREPARATION_SHA=7ba33e06f6d81fe9c2b2b6924939bf6080bcaf9b`. This follow-up commit is docs-only.
- Verified:
  - the checksum;
  - every file's git blob hash matches `d196617` plus the `7ba33e0` `deploy/m6c` overlay;
  - the runbook's exact §0 Python comparison passes against the extracted `2154fe5` bundle now on ZimaOS, and stops on a tampered `g2-app` file;
  - the §0 image one-liner passes with the image layout (`backend/app` only);
  - **the full backend suite from the extracted bundle: 870 passed, 87 subtests**;
  - a byte-identical deterministic rebuild.
- Docker is still unavailable in this container, so the image build must be confirmed on ZimaOS.

## Addendum: history-head verification and chain-time reconciliation (M6D-R2)

**Approved by the user on November 25, 2026 (scope A, B and C), after the read-only investigation of the missed second live payment `TILL-T6VY9DN42UHQ`.** The architecture amendment is [docs42](42-milestone-6d-r2-history-head-verification.md). Implemented by one Claude Code (`claude-opus-5-5`) implementation worker, with no sub-agents and no Fable. Nothing was deployed, migrated on ZimaOS, provisioned or transferred, and no Toncenter or Telegram request was made: every test runs offline, under a socket guard that refuses non-loopback connections.

| Item | Value |
|---|---|
| Base | `7684b2743505efd85fccefec00059d32e8e5bb37` (`milestone-6d/initial-provisioning-boundary`) |
| Branch | `milestone-6d/r2-history-head-verification` (local; not pushed or merged) |
| Runtime commits | `993a2bbbb721927bae8a7c9203e555b15e5b706c` (watcher, engine, schema v4, Telegram, tests, genuine fixtures); `50618ca4c2668b21b302495444c77004c20f44b0` (migrate prints current counts) |
| **Runtime SHA / image tag** | **`50618ca4c2668b21b302495444c77004c20f44b0`**, `till6c-backend:50618ca` (`till6c-web:ebce9c5` unchanged) |

### What changed

- **A. Account-head verification.**
  - `ToncenterClient.fetch_account_state` (`accountStates`, strictly validated) on the shared bounded transport.
  - Every live poll compares S (account head) with H (listing head), following the docs42 §3 state table.
  - Every watcher read is spaced 1.5 s apart, and HTTP 429 is retried at most twice (never sooner than `Retry-After`, ≤10 s per wait, ≤15 s per poll).
  - New transient, non-healthy status `provider_lagging` (readiness; wire snapshot shows `error`).
  - `head_conflict` latches.
- **B. Anchored forward scan.**
  - `fetch_page_ascending` with inclusive bounds: the anchor must be the stored checkpoint record; overlap rows are verified and dropped; the scan ends exactly at S.
  - The cross-check against the listing, the bounds and the reason codes are in docs42 §4.
  - The verified rows go to the **unchanged** `commit_verified_history_batch`, with the source provider `…forward-scan`.
- **C. Chain-time reconciliation grace (24 h).**
  - On the verified history path, an expired order whose payment's engine-re-encoded chain time is in [created_at, expires_at), processed ≤ expires_at + 86400 s, is allocated through an immutable `delayed_confirmations` row.
  - It becomes `paid` at the full amount, or stays `expired` with the allocation retained.
  - Cancelled and paid orders are unchanged.
  - Telegram edits the same message to the calm "confirmed late … paid on chain at … UTC, before the order expired" text.
- **Schema v4.** Additive:
  - a new immutable table and origin record;
  - two v1 guards replaced by narrower `*_v4` variants (docs42 §6 justifies why this is required);
  - v1, v2 and v3 files migrate only offline with `app.cli migrate --backup-verified`;
  - older binaries refuse v4.

  The v2 and v3 DDL and triggers are unchanged.
- **No changes to:** frontend, probes, dependency locks or Dockerfiles.

### Genuine fixtures

All 11 bodies plus `README.md` and `SHA256SUMS` were copied byte-for-byte to [`backend/tests/fixtures/m6d_r2_toncenter/`](../backend/tests/fixtures/m6d_r2_toncenter/README.md). `sha256sum -c SHA256SUMS` returned OK for all 11 files both before and after the copy, and a test re-verifies every listed digest.

### Deliberate test adaptations (each asserts the new contract)

- `test_m4_reliability`:
  - the processing-time-only downtime test becomes two tests: allocation within the grace, and `late` after the grace;
  - the ledger cross-check admits a matching delayed confirmation.
- `test_m6b_audited_history` and `test_m6d_provisioning_boundary`: migrations target v4, the future version is 5, and the CLI prints `Schema v4 ready`.
- The live-runtime helpers in `test_m4_application`, `test_m6a_runtime_reliability` and `test_m6d_provisioning_boundary` also serve `fetch_account_state` and `fetch_page_ascending` from their offline fixture chains, with zero spacing.
- `boundary_support.FixtureClient` gained both offline methods.

No mock-mode test changed: `MockChainClient` reports its own head consistently.

### Verification at `50618ca`

| Command | Result |
|---|---|
| `backend/.venv/bin/python -m pytest backend/tests -q --tb=short` | **950 passed, 87 subtests** (870 before + 1 adapted test split into 2 + 79 new in `test_m6d_r2_history_head.py`); 1 existing Starlette/httpx deprecation warning |
| `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test` | 86 passed, 10 files, in all 5 runs. One of the 5 (the 2nd) ended with the existing teardown flake `Timed out: server shutdown` after all 86 assertions passed; the 3 reruns were clean. No test was changed |
| `npm --prefix g2-app run typecheck` / `pack` | Passed; 69,036 bytes (unchanged) |
| `npm --prefix probes/stt test`; `python3 -m unittest` in `probes/ton` | 27 passed; 6 passed |

The new suite covers:

- the genuine fixtures (checksums; the stale listing vs the newer account head);
- account-state parsing (strict types, one matching account, both-null);
- **the TILL-T6VY9DN42UHQ incident replay** through the real client:
  - the old silent miss;
  - forward-scan recovery → paid, `paid_at` 21:05:00Z, a delayed-confirmation row, checkpoint `112136878000001`, the EXPIRED → correction edit, a healthy no-op against the still-stale listing, and restart;
- the grace boundary (exactly at the deadline → paid; one second later → late);
- a scan lacking the row → `provider_lagging` with no commit and the evidence observation recorded;
- the exclusive-start provider → `checkpoint_not_found`;
- `head_conflict` (latched), `account_state_stale` (transient) and `checkpoint_ahead_of_head`;
- the never-used/null boundary;
- multi-page scans (45 rows, inclusive overlap);
- broken links mid-page and across pages, overshoot, a skipped head, an empty page, no progress, anchor mismatches, duplicates, the page bound and the deadline;
- 429 handling: on the account state (Retry-After honoured) and on the forward scan (2 s then 4 s); exhaustion (sanitized, transient, no commit); a `Retry-After` over the bound; spacing within and across polls; a stop request during pacing;
- expired, cancelled, paid, `predates_order`, underpaid-partial-then-settle, an on-time partial with a late remainder, the unchanged `process_batch` rule, and the replay counted once;
- schema guards and immutability, the v3 → v4 migration (and the CLI), and tamper refusal;
- the Telegram wording;
- runtime/readiness surfacing;
- mock consistency.

**Mutation check.** The suite catches:

| Mutation | New tests failing |
|---|---|
| Head verification removed | 36 |
| Grace removed | 8 |
| Spacing removed | 5 |
| 429 retries removed | 3 |

**Migration of a real v3 file.** The new CLI was also run offline on a v3 database created by the `d196617` code: mock-provisioned, with one paid order. It migrated to v4 (`reconciliation layer migrated_v3`), preserving the payment, the order and the checkpoint. The runbook's backup check (`immutable=1` read, integrity, user_version 3) passes on it.

### TILL-T6VY9DN42UHQ

Created 20:03:10Z, expired 20:13:10Z, paid on chain 20:04:16Z.

- **Deadline.** If the deployed R2 watcher commits LT `112136878000001` with processing time **≤ 2026-11-26T20:13:10Z**, the order becomes `paid` and the customer message is corrected. Processing later records the payment as `late` (docs42 §8).
- **Precondition.** The `d196617` watcher must not commit it first. That would happen if Toncenter's listing caught up while that watcher still runs, and its `late` row is immutable.

### Deployment artifacts (R2)

- [Runbook](../deploy/m6c/README.md):
  - **§0R** is the gated, backend-only upgrade of the running provisioned deployment from `d196617` to `till6c-backend:50618ca`. It is labelled **do not run until approved**. Steps: build, offline image check, stop the backend only, verified whole-database backup, source swap, offline `app.cli migrate --backup-verified` (v3 → v4), start with the new tag, read-only observation, and a rollback.
  - §0 (unprovisioned), §1, §2 and §7 now target `50618ca`.
- [Operator helper](../deploy/m6c/operator-functions.sh): `till_python` uses `till6c-backend:50618ca` (the R1 pattern).
- **Replacement bundle (M6D-R2):** `/home/node/artifacts/till-m6d-r2/till-m6d-r2-bundle.tar.gz` (212 files, 682,458 bytes), outside the repository, with a companion `.sha256`. The earlier `till-m6d-r1`, `till-m6d` and `till-m6c` bundles are retained.
  - SHA-256 `33dddd8cdc29a413b384176384c7e4a6151582a2419e66938198480c43062151`.
  - Markers: `RUNTIME_BASE_SHA=50618ca4c2668b21b302495444c77004c20f44b0`, `DEPLOYMENT_PREPARATION_SHA=63852fed9eeb0923b7dd72ccbd5b2ec28f586661`. This follow-up commit is docs-only, because a bundle cannot contain the commit that records its own checksum.
  - Verified:
    - the checksum;
    - every file's git blob hash matches `50618ca` plus the `63852fe` `deploy/m6c` overlay, and both markers are exact;
    - the bundled fixture `SHA256SUMS` passes (11/11);
    - the runbook's §0R identity check passes against the extracted R1 bundle (`g2-app`, lock, both Dockerfiles, `nginx.conf`, template, credential helper);
    - the image layout (`backend/app` only) imports schema v4 with the 24 h grace and account-head verification;
    - **the full backend suite from the extracted bundle: 950 passed, 87 subtests**;
    - a byte-identical deterministic rebuild.
  - Docker is still unavailable in this container, so the image build, the offline migration of the real ZimaOS database and the live watcher behaviour must be confirmed on ZimaOS, after approval.
