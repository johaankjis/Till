# 40. Milestone 6D implementation handoff

The user approved decisions (a)–(d) of [docs39](39-m6d-initial-provisioning-boundary-proposal.md) on November 25, 2026, at proposal commit `9a3453b6e3cba1d3447e91becfdbc65c8879b4af`, and authorized implementation. **Docs39 §3–§5 are authoritative.** Read docs39 in full, then [docs34](34-f1-recovery-contract-proposal.md), [docs36](36-milestone-6b-results.md), [docs38](38-f1-genuine-ton-record-review.md) and the current `backend/app/{db.py,schema.sql,schema_v2_journal.sql,orders.py,journal.py,history.py,provision.py,live.py,watcher.py,cli.py}` before changing code.

## Roles

- **Interim manager:** Claude Code `claude-opus-5-5`. Owns docs, `deploy/m6c/`, review, integration, the replacement bundle and final verification.
- **One isolated implementation worker:** Claude Code (`claudeAgent`) `claude-opus-5-5`. No sub-delegation, no Fable, no model substitution.
- **Worker scope:** `backend/app/` and backend tests (new `backend/tests/test_m6d_*.py`, plus necessary adaptations of existing tests that must explicitly assert the new contract). The worker must not change frontend, probes, dependency manifests/locks, docs or `deploy/`.

## Additional user requirements (binding)

1. Require complete, consistent pre-Till history: a continuous chain from the head to the zero predecessor, within existing page/size/time bounds. No truncation path.
2. Preserve positive historical credits as disclosed positive pre-Till evidence. They must never become payments, allocations, sales or `verified_non_credit`.
3. Fail closed if the approved head or the evidence changes between plan and commit, or between commit and the final pre-link head re-read.
4. Never permit resetting, replacing or advancing an existing checkpoint through provisioning; enforce this in SQLite triggers, not only in Python.
5. Preserve existing mock-mode behavior. `app.cli provision` on a fresh mock database still works with the same operator UX and records a `simulation_empty` boundary. Existing v2 mock databases upgrade only through the explicit, documented offline `migrate` command (same safeguards as M6B). Mock routes, sidecars and the UI flow are unchanged.

## Implementation notes

- Schema v3 is additive: a new DDL file, `PRAGMA user_version = 3`, exact object/provenance verification at startup, atomic v1→v3 and v2→v3 migration, and older binaries refusing v3. A migrated v2 database with an existing checkpoint gets an immutable `legacy_unattested_boundary` disclosure, not a fabricated `provisioning_boundary`. Handle the M6B `legacy_audit_boundary` `to_schema_version = 2` CHECK explicitly without altering the immutable v2 semantics; document the choice.
- LT comparisons in triggers use canonical decimal strings, compared by length then lexicographically. Never compare through floats.
- Deterministic plan digest: `till-cjson.v1` over a specified structure (receiver, network, head, ordered identities, per-row canonical SHA-256, disclosure). Document its exact encoding in a module docstring.
- Live CLI: add `provision-plan` (read-only, creates no file) and require `--confirm-boundary <head_lt>:<plan_digest>` on `provision`. Keep `--authorize-live-services`. Apply the temp-file → `integrity_check` → WAL TRUNCATE/clean close → read-only reverify → head re-read → fsync → `os.link` (no overwrite) → directory fsync → unlink-temp sequence. Use an exclusive lock file in the target directory. Remove the temporary file and lock on failure. The final path must never hold a partial database.
- Classification for disclosure may reuse existing parsing only to report observed facts (incoming value/credit, aborted/bounced, external markers). It must not call profile validators or create assessments.
- Authenticated diagnostics expose the boundary summary (kind, head LT, row count, positive-credit count/sum, digest). No raw evidence goes to public pages or logs.
- The commit tests in docs39 §4 must use the four genuine fixtures under `docs/references/f1-testnet-records-2026-11-25/` through a fake client. There are no network calls in tests.

## Constraints

No credentials, operator databases, live/paid API calls, wallet activity, installs, dependency changes, push, main merge, provisioning, webhook registration or deployment. Use the existing `backend/.venv` and `g2-app/node_modules` read-only.

## Return

Commit locally in the worktree. Report: actual provider/model, worktree/branch, base SHA, source commit SHA, files changed, schema/migration design, LT comparison and digest encoding choices, test commands with exact results, deliberate test adaptations, any contract detail not met, and residual limitations.
