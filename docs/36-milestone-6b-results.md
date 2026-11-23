# 36. Milestone 6B: audited history recovery infrastructure

## Integration and provenance

The user approved [the F1 contract](34-f1-recovery-contract-proposal.md) at proposal commit `8df6f8d51574d985134e897e0c3632ad4c842250` and authorized M6B implementation. Local branch: `milestone-6b/audited-history-recovery`. Final integration SHA is the commit containing this report, supplied in the manager handback; the commit cannot embed its own hash. No push, main merge or deployment.

Exactly one isolated implementation worker was used. Requested and T3-metadata-verified actual provider/model: **Claude Code (`claudeAgent`) / `claude-opus-5-5`**. Codex managed review, small acceptance corrections, integration and final checks. No additional workers or Fable.

Worker: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A4ced256b-fd5c-4ae7-9c68-eead753764c1%3Adelegate-task%3Abfca3f39-746e-4dfb-9588-7ca785acd235>

Worktree `/home/node/.t3/worktrees/Till/t3-14ae2a61`; branch initially reported as `t3/14ae2a61`, subsequently named `t3/milestone-6b-journal-atomic-commit` in T3 metadata. Clean exact starting handoff `193f199adf8ccf1bdc901f09e8648a9f9f475b2f` includes the approved proposal ancestor. Worker source `722c35bf6153a80024b6758aa697a03c430307c4` was cherry-picked as `e93889f` before manager corrections.

Worker changed21 backend source/test files, including new `history.py`, `journal.py`, `schema_v2_journal.sql`, `history_support.py` and the M6B regression suite. Frontend, dependencies, locks, preserved probes and base `schema.sql` are unchanged. No credentials, operator databases, external service calls, paid APIs, wallet operations, installs or public exposure were used. All executed integration tests were local/mock.

## Implemented contract

- **Append-only audit:** immutable profile approvals, evidence, assessments, failed-window observations, batch manifests and per-record dispositions; SQL UPDATE/DELETE guards. Each record links evidence, reason, profile version and relevant validation support. Repeated identical evidence/failures deduplicate rather than growing on every poll. Conflicting variants remain retained.
- **Deterministic evidence:** strict JSON rejects duplicate keys and non-finite constants; exact integer/string and decimal-token representation is preserved. `till-cjson.v1` canonical row bytes and SHA-256 are retained privately with source metadata. The row bound is1,048,576 bytes; aggregate batch bound16,777,216 bytes. Bounds cannot be bypassed by splitting the financial batch or truncating its required evidence. Bounded failed-window manifests may describe omitted/oversized evidence but cannot authorize advancement.
- **Atomic full-history boundary:** `OrderEngine.commit_verified_history_batch` validates the complete oldest-first account history itself, assesses retained canonical bytes and compares the expected stored checkpoint. Evidence, eligible assessments, batch/dispositions, payment ledger entries, allocations/order changes and checkpoint advance commit in one SQLite transaction. Schema guards enforce payment/non-credit identity consistency and require a fully populated batch for checkpoint updates.
- **No payment-only advancement:** `process_batch` remains available for its positive-payment recording/allocation role, but refuses a checkpoint argument. The watcher never falls back to it. Hash/LT collisions and contradictory known financial facts raise non-transient `HistoryIntegrityError`, reaching M6A supervision and latching unhealthy status.
- **Blocked recovery:** unsupported/unknown-value records and continuity failures leave the financial boundary unchanged. Supported complete evidence can later recover from the same checkpoint if it does not contradict retained known financial facts. Stop/restart/replay cannot double credit. A committed record cannot be silently reclassified; a separate correction contract is needed for contradictions involving committed history.
- **Existing financial policy:** exact nano arithmetic, partial payments, top-ups, extras, unallocated positive transfers, cancellation and processing-time expiry remain unchanged. Delayed recovery does not reopen expired orders. Telegram updates follow committed state; external delivery is not claimed exactly-once.

The manager added continuation checks through engine preparation and transactional reconciliation, including immediately before returning for commit. Six stop/deadline cases cover assessment, disposition insertion and checkpoint-update boundaries; cancellation rolls back the entire financial transaction. One further test distinguishes evidence fetch time from processing/commit time. The engine preserves the supplied canonical fetch timestamp instead of substituting processing time.

These are cooperative checks; they do not pre-empt a single in-progress SQLite statement/OS call. Existing M6A shutdown and transport caveats still apply. A failed audit write blocks advancement; a process may leave SQLite open if the poll thread cannot be joined safely.

## Migration and startup

New databases start at **schema v2**, consisting of the unchanged v1 financial schema plus the journal. Existing v1 files are refused by normal startup until an explicit offline migration is performed. The migration is data-preserving and additive; it does not permit an older binary to write v2.

Operator procedure (not executed on any operator database during this task):

1. Stop all Till processes using the database. Preserve the database and any required SQLite WAL state.
2. Take a consistent whole-database backup through SQLite's backup facility, or a verified clean offline procedure. Test restoring it into an isolated copy; verify integrity and the existing orders/payments/checkpoint before proceeding.
3. From `backend/`, run against the existing path:

   ```sh
   .venv/bin/python -m app.cli migrate --database /absolute/path/existing-till.db --backup-verified
   ```

   The flag acknowledges the operator's shutdown/verified backup. It does not create or validate the backup, contact services or authorize a live rehearsal. The command refuses a missing database and refuses to proceed without the flag.
4. Review the printed preserved-payment count and ledger digest. Startup verifies schema objects/metadata and profile provenance before use. Resume using the same mode, immutable receiver and persistent database path through the previously authorized startup procedure; never reprovision a new boundary.

All journal DDL, schema metadata, immutable legacy boundary and `PRAGMA user_version=2` commit in one transaction. Migration failure/process death leaves valid v1 or complete v2. Rechecking schema version under the write lock handles concurrent migration attempts. The legacy boundary records existing checkpoints, ledger digest/count, source/schema versions and migration time. It fabricates no historical evidence or dispositions; complete audit coverage begins after the declared boundary. Existing ledger entries are not rewritten.

Older binaries reject v2. Rollback requires restoring a consistent whole backup, never dropping journal tables or mixing financial files from different points in time. Unknown versions, missing required schema objects, unexpected tables or incompatible schema/profile metadata refuse startup. Immutability/digests guard application writes and retained artifact identity; they do not protect against an administrator deliberately rewriting SQLite files.

## Validation profiles and remaining live evidence

**Production non-credit allowlist: EMPTY.** The only released production profile is the previously supported positive-payment path, `native_incoming_payment.v1`, carried forward with source and existing probe-fixture digest provenance. Profile descriptors are stored immutably; same-version descriptor changes refuse reuse. Regression recomputes reviewed validator-source digests. A source change requires reviewed version/provenance maintenance, rather than an operator override.

`zero_native_internal.v1` is an unreleased candidate. `external_in_no_credit.v1` has no approved semantic field mapping and always blocks. Synthetic `synthetic_test.*` profiles exercise infrastructure only in tests; production startup refuses databases carrying them. No environment setting, public configuration, startup flag, HTTP endpoint or operator command enables a non-credit family, approves a record, skips a record or resets a checkpoint.

Before enabling any new family, separately obtain and approve:

1. Exact provider/schema and primary semantic evidence proving known zero incoming native value, understood message/payload/phase behavior, finality/account identity and complete continuity. Null source/value alone remains insufficient; positive value without an order code stays a real unallocated payment.
2. Genuine bounded read-only fixtures with provenance for that family and adverse variants. Current M1 generic-comment evidence validates its own positive-payment shape only; synthetic fixtures establish implementation behavior, not live semantic safety.
3. A reviewed profile predicate, source/fixture/validator digests, negative/recovery tests and a versioned release entry. Explicit user approval must name the family/version and evidence; it cannot be replaced by a runtime checkbox.
4. Separately authorized testing on the Till-owned active testnet receiver, including real continuity/restart evidence. Receiver/phone/wallet/funding, approved HTTPS/WSS route, provider account/model and consented voice prerequisites from M6 remain pending. No such live action is approved or executed here.

**F1 availability is still partial:** no formerly blocking family has been enabled. Even zero/null candidate records now block in the production watcher/live-check report until approved evidence exists. Pure network failures continue to report runtime errors/backoff without a journal observation; continuity/record failures retain bounded audit evidence. Known financial contradictions remain blocked across restart, even if the provider later reverts. This milestone supplies safe infrastructure, not a universal recovery bypass.

## Regression evidence

| Check at final integration | Result |
|---|---|
| `backend/.venv/bin/python -m pytest backend/tests -q --tb=short` | **705 passed,87 subtests**; one existing Starlette/httpx deprecation warning |
| `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test` | **86 passed**,10 files |
| `npm --prefix g2-app run typecheck` | Passed |
| `npm --prefix g2-app run pack` (includes typecheck/build) | Passed;69,036-byte package, SDK0.0.16, min app2.2.10 |
| `npm --prefix probes/stt test` | **27 passed** offline |
| `python3 -m unittest -v` in `probes/ton` | **6 passed** offline |

The worker reported698 backend tests (136 added over M6A) and all frontend/probe checks passing. Manager review adds7 cases, for705; the full matrix is rerun on the committed integration SHA. New acceptance includes injected failures at each journal/financial write stage, actual subprocess termination mid-commit and mid-migration, restart after commit-before-broadcast, schema/profile rejection, immutability, stale/complete manifests, identity conflicts and unknown-value blocking. It also proves synthetic non-credit-only and mixed batches without enabling a production profile.

Deliberate existing-test adaptations assert the approved contract: former watcher safe-skip expectations now require blocking; normalizer `skip` candidates explicitly fail production assessment; checkpoint tests use real history manifests and reject payment-only advancement; watcher fake ports fail if called through `process_batch`. A random-walk fixture that reused one fabricated hash at different logical times now uses distinct hashes, preserving its malformed-comment test without manufacturing an identity collision. No positive allocation, voice finalization or auth assertion was weakened.

Prior operator-reported Mac simulator state rendering/PAID settlement remains recorded. No new native visual evidence was produced; animation timing remains visually unverified, animations default OFF and physical G2 mic gates remain disabled.
