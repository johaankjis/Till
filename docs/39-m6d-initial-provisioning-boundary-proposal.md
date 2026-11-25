# 39. Milestone 6D proposal: audited initial provisioning boundary

**Status: APPROVED for Milestone 6D implementation by the user on November 25, 2026: decisions (a), (b), (c) and (d) of §6, referencing proposal commit `9a3453b6e3cba1d3447e91becfdbc65c8879b4af`. Approval does not authorize provisioning, live reads, webhook registration, deployment or transfers.** Originally prepared directly by the interim Claude Code manager (`claude-opus-5-5`) while Codex was unavailable. No workers were delegated and Fable was not used during preparation. The ZimaOS gateway, Cloudflare tunnel, private credential files and the unprovisioned live database path were not touched.

Base: `d2abe2e340f80894eaedf70656cc581fce2b4e2f` (clean). Lineage: M6B runtime integration `ebce9c5` → M6C deployment preparation `c8c5d1b` → F1 genuine-record review `d2abe2e`. At that SHA the backend regression result is **705 passed, 87 subtests** (one existing Starlette/httpx deprecation warning).

## 1. Decision in brief

**Yes. The approved architecture permits a one-time initial checkpoint at the verified chain head**, as long as no Till database, order or checkpoint exists for that receiver:

- [Payment flow](05-payment-flow.md) §Watcher and recovery: "Initial provisioning captures and persists the current account head before enabling charges; historical pre-provisioning transfers are outside the ledger."
- [Live setup](21-live-demo-setup.md) and [M6C](37-milestone-6c-deployment-preparation.md) both describe a one-time head capture that never credits earlier transfers.
- The [F1 contract](34-f1-recovery-contract-proposal.md) §7 already sets the rule that the journal guarantee starts *after* a declared boundary and is not retroactive. It forbids fabricating historical dispositions.

**The current implementation does not meet the M6D requirements, however.** `app.live provision` reads one head row (`limit=1`), keeps no evidence and records no disclosure. On a fresh v2 database, `legacy_audit_boundary` is written when the schema is created, *before* the checkpoint exists. As a result it records an empty checkpoint list, and the boundary that actually matters has no immutable audit record. Today, provisioning would quietly exclude the three unsupported records without retaining or disclosing them. This proposal closes that gap. It must not be read as permission to run today's command.

**Policy conflict that needs explicit approval.** [Docs30](30-milestone-6-execution-plan.md) §P0.3/§C says "Resolve unsupported rows honestly before provisioning … Stop on unsupported history." The M6D requirements and docs05 make pre-boundary history *excluded*, not *classified*. This proposal resolves the conflict this way: pre-boundary rows never block provisioning **only because** they are retained in full, disclosed, explicitly acknowledged and permanently barred from any disposition or payment. Unsupported records *after* the boundary still block under M6B. Approving this proposal amends that docs30 wording.

## 2. What the current boundary would exclude

Recapture is required at provisioning time. The following comes from the read-only window captured on 2026-11-25 ([manifest](references/f1-testnet-records-2026-11-25/manifest.json)): four rows, a continuous chain to the zero predecessor, and head `112006266000003`.

| LT | Observed fact | Pre-boundary treatment |
|---|---|---|
| 112001405000004 | Aborted; incoming credit 2,000,000,000 nano | `pre_till_excluded`, positive credit disclosed |
| 112001505000003 | Aborted and bounced; incoming credit 1,000,000 nano | `pre_till_excluded`, positive credit disclosed |
| 112003666000001 | WalletV5R1 external activation; no incoming value; 0.1 TON sent out | `pre_till_excluded`. **Not** marked `verified_non_credit`, because that profile is not enabled |
| 112006266000003 (head) | Positive 100,000,000 nano from the customer wallet, plain comment | `pre_till_excluded`, positive credit disclosed. Never a payment, and never allocated to any order |

Disclosed observed incoming credit is 2,101,000,000 nano across 3 rows. This is **informational only**: it is not a ledger entry, a non-credit verdict or a balance claim.

## 3. Proposed contract

### 3.1 Invariants

1. **One time, pristine only.** A boundary can be created only while creating a new database, for one seller/receiver, in the same transaction as the seller row and the first checkpoint. It is refused if the path or any SQLite sidecar exists, or if any checkpoint, order, payment, disposition or batch exists. No command, flag, config or endpoint can create, replace, reset or advance a boundary on an existing database.
2. **Excluded, never classified.** Pre-boundary rows get no `history_assessments`, `history_dispositions`, `payments` or allocations, now or later. Positive pre-boundary credit is disclosed as positive. It is never labelled non-credit, netted against outgoing value, or inferred from balances.
3. **Complete, genuine evidence.** Every pre-boundary row from the head back to the account's zero predecessor is retained as an immutable `till-cjson.v1` canonical row with SHA-256 and private source metadata. Any bound, gap or continuity failure **refuses** provisioning. v1 does not truncate, sample or use a partial "recent window".
4. **Verified head.** The head must be the newest row of the complete, continuity-verified window, must match the canonical receiver and network, and must equal an independent head re-read taken immediately before commit. If the head moves, provisioning aborts and asks for a fresh plan. It never silently re-targets.
5. **Explicit disclosure and acknowledgement.** The operator approves an exact `(head LT, head hash, pre-boundary manifest digest)` produced by a read-only plan. The commit refuses any recapture that differs.
6. **Full reconciliation after the boundary.** Every later transaction goes through `commit_verified_history_batch` with existing M6B rules. The boundary never excuses a later blocker.
7. **Atomic and durable.** The final database path appears only after a fully committed, integrity-checked and re-verified database exists. Every failure leaves no file at the final path.

### 3.2 Durable records (schema v3, additive)

| Record | Content and guards |
|---|---|
| `provisioning_boundary` (singleton per seller) | Seller ID, network, canonical receiver, `kind` (`captured_head`, `empty_account` or `simulation_empty`), head hash/LT (null/null only for empty kinds), predecessor-zero confirmation, row count, ordered identity manifest and digest, disclosure summary (counts per observed category, observed positive-credit row count and exact nano sum as decimal strings), provider endpoint identity (no credentials), capture and commit times, acknowledged plan digest, source/schema version, `boundary_digest`. UPDATE and DELETE are rejected |
| `pre_boundary_evidence` | Boundary reference, position, tx hash/LT/predecessor, full canonical row bytes, byte length, SHA-256, representation version. Immutable. UNIQUE on `(receiver, tx_hash)` and `(receiver, tx_lt)`. Kept separate from `history_evidence` so that no pre-boundary row can ever be assessed or disposed |

SQLite triggers:

- `watcher_checkpoints` INSERT requires a matching `provisioning_boundary` for that seller, with equal hash/LT (`IS` semantics for empty).
- `provisioning_boundary` INSERT requires that no checkpoint, payment, order, batch or disposition exists.
- Evidence count and digest must match the boundary's manifest at commit. This is verified by the engine and re-verified on reopen.
- `payments`, `history_evidence` and `history_dispositions` INSERT for that receiver is rejected when `tx_lt ≤ boundary head LT`, or when the hash matches any pre-boundary identity. LT comparison is length-then-lexicographic over canonical decimal strings, never a float or int64 cast.
- The existing `checkpoints_no_reset`, `checkpoints_no_delete` and `checkpoints_advance_requires_history_batch` triggers remain.

Migration v2→v3 is additive, offline and atomic, following the M6B procedure. A v2 database that already has a checkpoint (mock or Mac databases) gets **no fabricated boundary**. It is recorded as `legacy_unattested_boundary` with its existing checkpoint and ledger digest, and is disclosed as such. Older binaries refuse v3. New-database creation must record the M6B `legacy_audit_boundary` consistently with its existing `to_schema_version = 2` CHECK; the implementation must handle this explicitly and must not edit immutable v2 DDL semantics silently.

### 3.3 Operator protocol (two phases, both separately authorized)

1. **`app.live provision-plan --config … --authorize-live-services`** (read-only). Refuses if the database path or sidecars exist. Performs bounded paged fetches to the zero predecessor using existing page, size and time limits, runs `inspect_history_window`, re-reads the head, and prints: head LT/hash, row count, per-category disclosure, observed positive-credit sum, and `plan_digest`. It writes nothing except an optional private plan file outside the repository. No database is created.
2. **`app.live provision --config … --authorize-live-services --confirm-boundary <head_lt>:<plan_digest>`**.
   1. Create an exclusive lock file and a temporary database (`O_EXCL`) in the target directory.
   2. Recapture the complete window and refuse unless its digest equals the acknowledged digest.
   3. In one `BEGIN IMMEDIATE` transaction, insert the seller, pre-boundary evidence, boundary and checkpoint. Commit.
   4. Run `PRAGMA integrity_check`, a WAL checkpoint (TRUNCATE) and a clean close. Reopen read-only and recompute every digest. Run an independent head re-read that must still equal the boundary head.
   5. fsync the file, `link()` it to the final path (this fails if the path exists, so nothing is ever overwritten), fsync the directory, and remove the temporary name.

   On any failure the final path never exists, the temporary file is removed, and the operator re-runs the plan.
3. The ordering in M6C is unchanged otherwise: provision before serve, webhook and pairing. A tunnel restart, re-pair or rebuild **never** re-runs provisioning.

Authenticated diagnostics show "audited from LT X; N pre-Till rows excluded (digest …)". Public pages and logs never show raw evidence.

## 4. Required tests (real durable SQLite, deterministic fixtures)

1. **Genuine replay.** Using the four committed genuine fixtures through a fake client (no network): the plan digest is reproducible; the boundary is at `112006266000003`; all four rows are retained byte-exact; disclosure reports 3 positive-credit rows / 2,101,000,000 nano; and zero assessments, dispositions or payments exist.
2. **No misclassification.** There is no code path or SQL insert that can create a payment, disposition or `history_evidence` for a pre-boundary hash or for LT ≤ head, including the activation row. Attempt each via the engine API and raw SQL.
3. **Post-boundary reconciliation.** Boundary → new positive payment → watcher commits exactly once. Boundary → unsupported new row → blocked, checkpoint unchanged. Restart preserves both outcomes. The first poll with no new rows is healthy and allocates nothing.
4. **Never reset or advance.** Provisioning fails, with the file byte-identical, against: an existing path, any sidecar, an existing checkpoint, a second boundary, a boundary insert after any order/payment/batch, UPDATE/DELETE of boundary/evidence/checkpoint, or a checkpoint INSERT without a boundary.
5. **Atomicity.** Inject a failure or `SIGKILL` after every step: lock, temporary create, each evidence insert, boundary, checkpoint, commit, integrity check, reopen verify, link and directory fsync. Each case leaves no final path or a complete, verified database, never a partial one. Concurrent provisioners cannot both succeed.
6. **Capture integrity.** Interior gap, wrong account or network, a duplicate hash or LT, a broken predecessor link, missing zero predecessor, page/size/time bounds, head movement between plan and commit, acknowledgement mismatch, and an empty account (`empty_account`, null/null) all behave as specified. There is no truncation path.
7. **Migration.** v2 empty, v2 mock-provisioned and v2 with payments migrate to v3 atomically, with no fabricated boundary. Interrupted migration leaves valid v2 or valid v3. Old binaries reject v3, and startup refuses missing or mismatched boundary metadata.
8. **Full regression.** Backend, frontend (`test`, `typecheck`, `pack`) and probe suites. The mock provisioning path now writes `simulation_empty` and behaves identically for the user.

## 5. Recommended implementation plan (after approval only)

1. **Branch.** Create `milestone-6d/initial-provisioning-boundary` from this proposal commit, in an isolated worktree. You stated that Claude implements and Codex (or the interim manager) integrates, so: **one implementation worker, Claude Code `claude-opus-5-5`**, owning `backend/app/{db.py,schema_v3_boundary.sql,provision.py,live.py,orders.py}` and new `backend/tests/test_m6d_*`. The manager owns docs and `deploy/m6c/` runbook updates. No frontend, dependency or probe changes.
2. **Order of work.** Schema v3 DDL and triggers, then migration and startup verification, then the engine `provision_boundary` transaction, then the two-phase CLI with temp-file/link atomicity, then the test matrix in §4.
3. **Manager integration.** Independent review against §3 and the full regression at the integration SHA. Update `deploy/m6c/README.md` §provision to the two-phase commands and re-export the source bundle at the new SHA. Report results in docs40.
4. **Separately gated afterwards (not part of M6D implementation).** The read-only `provision-plan` on ZimaOS, then user review of its disclosure, then `provision --confirm-boundary`, then the remaining M6C stages. The WalletV5R1 activation profile (docs38) is still approved in principle but not implemented. It is **not needed** for this boundary because that row is pre-boundary.

## 6. Approval requested

Please approve or amend:

- (a) **§3 as the M6D contract.**
- (b) **The docs30 amendment** from "stop on unsupported pre-provisioning history" to "retain, disclose and exclude".
- (c) **v1 refuses truncated history**, which needs a complete chain to genesis. That is acceptable for this 4-row wallet.
- (d) **The implementation plan in §5.**

Approval of this document does not authorize provisioning, any live read, webhook registration, deployment or transfers.
