# 34. F1 recovery contract proposal: audited non-credit history

**Status: APPROVED for Milestone 6B implementation by the user on November 23, 2026, referencing proposal commit `8df6f8d51574d985134e897e0c3632ad4c842250`. No new production transaction profile is approved.**

Prepared directly by Codex on November 23, 2026, against M6A integration `68390f7e696fb96646f855d598a30b3488b156d2`. The user explicitly accepted this contract for M6B; the proposal text below records the approved design. No workers, Fable calls, credentials, live requests or wallet operations were used.

## 1. Decision and practical scope

Approve an append-only receiving-account history journal that can durably classify a **verified, known non-payment record** without inventing a payment ledger entry. Advancing a checkpoint requires complete, continuous history and one immutable disposition for every newly traversed record. Payment entries, non-credit dispositions, order transitions and the checkpoint commit together.

This is a conservative recovery mechanism, not general support for arbitrary TON transaction types. A permanently unsupported record remains blocking until its semantics are understood and a separately approved, versioned profile can prove its eligibility. An operator's assertion, an empty comment, the lack of an order code, or the desire to resume a demonstration cannot authorize advancement.

Recommended first implementation: the journal, atomic commit and recovery validation, with only the existing zero-value families considered as profile candidates. **This proposal grants no new provider shape or transaction family verified status.** External-message handling stays disabled for a new non-credit profile until its no-credit semantics are established beyond nullable fields. Outgoing, failed, bounced, destroyed-account and token-related records are not proposed eligible families.

## 2. Existing behavior and the gap

At the reviewed integration:

- `payments.py:_normalize_record` accepts a narrow positive incoming native-coin profile. It already returns `skip` for external inbound messages inferred from a null source with null/zero value, and for explicit zero-value internal messages, after shared preliminary checks. These paths return before positive-payment credit/compute/action/payload validation. This is a description of current code, not proof that every such provider representation is harmless.
- `watcher.py:Watcher._collect` verifies identity, receiver and predecessor continuity to the durable checkpoint. `_poll` rejects an unsupported row before applying the complete batch. Existing skips count in a summary but have no durable reason/evidence record.
- `orders.py:OrderEngine.process_batch` commits positive ledger observations, allocations, order transitions and checkpoint advancement atomically. The engine currently receives neither all raw history rows nor an audited proof for omitted rows.
- `schema.sql` makes payment rows immutable and guards transaction hash and logical-time uniqueness. Those invariants remain mandatory. `db.py` currently has schema version1; a journal would require an explicit migration.

The proposed boundary therefore extends the engine history-commit interface and database schema. It must not be implemented as merely adding more `skip` branches in the adapter. See [payment contract](05-payment-flow.md), [architecture](02-architecture.md), [M6A results](33-milestone-6a-results.md) and the source files named above.

## 3. Non-negotiable invariants

1. **Immutable money history:** never UPDATE or DELETE an existing payment, allocation classification, evidence artifact or committed disposition. No synthetic zero-amount payment, refund, reopening, balance adjustment or retroactive credit is introduced.
2. **Complete coverage:** every new record between the expected stored checkpoint and captured head has exactly one committed disposition: `payment_recorded` or `verified_non_credit`. No unchecked holes, time-window shortcuts or head resets.
3. **Known native incoming value:** a non-credit profile proves incoming payment value is exactly zero under supported semantics. Unknown, absent or contradictory value is never coerced to zero. A zero net wallet-balance change does not establish zero incoming payment value.
4. **Exactly-once effects:** a receiving-account transaction identity can create at most one disposition and at most one immutable payment entry. Hash/LT collisions or inconsistent content fail the entire batch. Replays cannot increase order receipts or sales twice.
5. **Continuity first:** missing identities, unverified predecessors, duplicate/conflicting history, wrong network/account or a missing provisioned checkpoint block, regardless of a row's apparent amount.
6. **No financial policy change:** positive payments retain current exact nano arithmetic, matching, partial/top-up/overpayment behavior, late and after-paid classifications, processing-time expiry and cancellation semantics. A valid positive transfer with no usable code remains a positive unallocated ledger entry; it is never non-credit.
7. **Failure leaves the financial boundary intact:** any validation, evidence-storage, commit, integrity or storage failure prevents advancement and new charges. Evidence collection alone does not make watcher health healthy.
8. **Same boundary on restart:** read the persisted checkpoint and catch up from there. No command or configuration option can force an identity past the boundary.

## 4. Eligibility and evidence needed to approve a profile

Every profile has an immutable ID and version, a narrowly specified provider/schema version, a deterministic validator, source references, representative fixtures with provenance, negative fixtures, and an approval record identifying the reviewed profile/fixture/code digests. A version is enabled only by an explicit reviewed release; there is no editable runtime whitelist or per-transaction override.

The profile must prove all applicable account, network, identity, predecessor, finalized/non-emulated, ordinary-transaction and no-bounce/no-abort/no-destruction facts. It must understand the financially relevant phases and payload type it accepts. A supported absence of a phase must be documented explicitly; missing fields are not inferred to be successful. Extra presentation metadata can be retained without changing a verdict, but unfamiliar financially relevant semantics block.

| Candidate or record | Proposed treatment | Minimum additional proof |
|---|---|---|
| Ordinary internal inbound, explicit exact zero native value | Candidate `zero_native_internal.v1`; not yet enabled by this proposal | Complete known phase/message profile; receiver and sender valid; no extra currencies, bounce or positive credit; credit exactly zero or a schema-verified absence proving no credit; supported payload semantics |
| Ordinary external inbound with no native credit | Candidate `external_in_no_credit.v1`; deferred pending evidence | Positively established external message kind plus verified no-credit phase semantics and known zero value; null `source`/`value` alone is insufficient. No provider field name is invented here; its evidence mapping must be approved |
| Positive incoming native value, including unmatched/late/after-paid/overpayment | Existing payment path | Accepted positive-payment profile; ordinary immutable payment ledger handling |
| Aborted, bounced, failed/skipped phases, outgoing-only classification, account destruction, token notification or unknown payload/extra currency | Block | No safe non-credit profile proposed; requires separate semantic investigation and approval |
| Null/ambiguous internal value, credit/value disagreement, malformed amounts, unknown relevant semantics or broken continuity | Block | Cannot be waived by an operator or relabelled non-credit |

A missing external value can qualify only if a separately approved schema mapping positively establishes a zero-value external message by independent supported evidence. If that proof is unavailable, value remains unknown and the record blocks. Zero-message candidates do not authorize ignoring an unsupported payload merely because a numeric field says zero.

**Verification standard:** source/schema evidence and a representative genuine read-only fixture must substantiate each live profile, with deterministic adversarial and replay tests. Mock fixtures alone establish implementation behavior, not live semantic safety. The existing generic-comment fixture is evidence for its own positive-payment shape only. No new live profile can be called verified in this preparation task; obtaining external evidence requires separate authorization. Hashes prove retained-artifact identity, not blockchain inclusion or provider honesty; this retains the existing configured-testnet provider trust boundary.

## 5. Proposed durable records

The following are logical records, not a final SQL migration or public API. Implementation must provide equivalent foreign-key, uniqueness and immutability enforcement in SQLite, with `FULL` durability and no floating-point money.

| Record | Required content and constraints |
|---|---|
| `history_profile_approvals` | Profile/version, deterministic-validator version and digest, approved rule text/reason code, fixture/source references and content digests, approval provenance, creation time. Append-only; runtime cannot approve a new profile |
| `history_evidence` | Immutable ID, canonical testnet receiver, provider/endpoint identity excluding credentials, fetch time, account/tx hash/LT/predecessor when parseable, entire per-row provider JSON with explicit representation version, byte length and SHA-256, normalized financially relevant projection and digest, adapter version. Multiple fetched variants may coexist; no overwrite |
| `history_assessments` | Evidence reference, assessment time/version, `blocked` or `eligible` verdict, stable reason code plus bounded explanation, exact supporting field paths/values and profile approval reference when eligible. An assessment alone never advances a checkpoint |
| `history_batches` and ordered membership | Expected previous checkpoint, captured head, exact ordered identity/evidence/disposition membership and manifest digest, committed time. Only successful commits produce an authoritative batch |
| `history_dispositions` | Seller/network/receiver/hash/LT and predecessor, evidence/assessment/batch references, immutable `payment_recorded` or `verified_non_credit` kind, known exact incoming value, stable reason, profile/version. A payment disposition references exactly one matching payment row; non-credit has known zero value and no payment/order allocation. UNIQUE on `(network, receiver, tx_hash)` and separately `(network, receiver, tx_lt)` |

Use decimal strings for logical times and canonical exact integers/strings for money; no JSON number round trip through floating point. Evidence digests use a specified deterministic JSON encoding (sorted keys, UTF-8, fixed separators, no non-finite numbers), with its version recorded. Preserve parsed numeric types and exact input strings; invalid JSON or duplicate keys must be rejected before classification. This is a reproducible representation of the parsed row, **not a claim to retain original HTTP bytes**. If original bytes are also captured in a future implementation, identify and hash them separately.

Raw evidence may contain public comments and addresses. Store the complete bounded per-row payload privately in SQLite; retain only provider identifiers and allowlisted request metadata, never authentication headers, bearer tokens, Telegram material or API keys. Public snapshots, lens, payment pages and logs do not expose raw JSON. Logs use bounded reason codes and evidence IDs. Local evidence inspection is read-only and redacted by default; no new public endpoint is required.

Proposed v1 limits: at most **1,048,576 bytes per complete canonical row** and **16,777,216 aggregate canonical row bytes per captured batch**, measured before compression and before financial mutation. These are additional audit limits; retain the existing response-size, page-count and poll-time limits, with the stricter bound winning. The limits are versioned operational policy, not permission to split a blocked batch or discard evidence. On a limit breach, retain a bounded failure assessment/digest when possible, block advancement and require investigation. Truncation or a hash alone cannot substitute for the complete evidence required to approve a disposition. Do not delete older audit rows to fit a quota; disk/full/corruption blocks safely. Retention is permanent for this MVP, consistent with payment history; no purge feature is proposed.

For empty or gapped responses, retain a bounded fetch-window manifest/error observation supporting the blocked assessment; never synthesize a transaction identity or disposition for a missing row.

Repeated identical polls reuse evidence/assessment artifacts by deterministic content identity, rather than appending a row on every retry. A new fetched variant or assessment/profile version appends new evidence. Immutability is enforced with UPDATE/DELETE rejection, not merely a convention. This guards application writes; it is not cryptographic protection against an administrator rewriting the database or backups.

## 6. Atomic history-commit protocol

Proposed internal engine operation: `commit_verified_history_batch(expected_checkpoint, captured_head, complete_records, evidence_refs)`. The exact typed interface requires an approved implementation handoff. Every watcher checkpoint advancement, including a non-credit-only batch, must use this operation; the existing payment-only batch API cannot remain a watcher escape hatch.

1. **Fetch outside shared locks.** Capture head, collect the complete bounded window back to the stored boundary and retain complete per-row evidence. (M6D-R2: the captured head is verified against the provider's account state, and a lagging listing is replaced by an anchored forward scan to that head; see [docs42](42-milestone-6d-r2-history-head-verification.md) §3–§4. The commit operation itself is unchanged.) Preserve testnet-only and simulation separation. Check stop/deadline boundaries without partial processing.
2. **Assess without financial mutation.** Validate identity, ordering, cross-page links and all profile predicates. Retain blocked evidence/assessment in a separate append-only audit transaction if the window fails. A failed poll can therefore leave diagnostic evidence, but no authoritative dispositions, new payments or checkpoint change. If audit persistence fails, remain blocked.
3. **Begin one engine transaction.** Re-read and compare the expected checkpoint to prevent stale-window commits. Verify that evidence/assessment hashes and approved profiles still match, and validate the complete ordered manifest including the boundary. Do not trust a caller-supplied `safe=True` or omit unsupported rows.
4. **Apply oldest first.** Insert/reconcile each immutable disposition. For payment records use the existing ledger and allocation rules, with processing-time expiry unchanged. For verified non-credit records insert only the audit disposition. Verify kind/value/payment-reference consistency and both identity guards across the journal and payment ledger.
5. **Commit the whole boundary.** Insert the authoritative batch/manifest and update the checkpoint to exactly its captured head in the same SQLite transaction as all new dispositions, payments and order changes. Failure rolls back all these financial/authoritative effects. Staged evidence may remain as an uncommitted observation, clearly distinguishable from a committed disposition.
6. **Publish after commit.** Only committed state is eligible for snapshots and Telegram updates. Notification failure cannot roll back or replay financial effects; external delivery is not claimed exactly-once.

A wholly identical replay is a no-op. If the expected checkpoint changed, abort the stale batch and recollect; do not reset it or credit an arbitrary subset. The first successful commit's classification is authoritative. Duplicate hash/different LT, duplicate LT/different hash, different known amount, conflicting account/predecessor, altered allocation-relevant comment/time or payment-versus-non-credit conflict blocks and latches an integrity concern. Do not reinterpret an already committed identity under a new profile.

For uncommitted blocked evidence, a later complete compatible record may supply missing proof and allow replay from the same checkpoint, with all prior evidence retained. Known contradictory financial facts cannot be resolved by selecting whichever provider variant permits advancement. A previously committed non-credit record later reported with positive value is an integrity incident requiring a separate append-only correction contract; no automatic edit, credit or checkpoint rewind is approved here. Detect conflicts whenever an identity is refetched, including the checkpoint anchor when available; this is not a promise to detect provider revisions to historical rows that have not been refetched.

## 7. Migration and operational recovery

An additive, versioned schema migration is required. Perform it offline with an operator-owned backup and tested restore procedure; preserve all existing payment rows, order state, receiver and checkpoint byte-for-byte at their logical values. Add the journal and its guards atomically; interruption leaves a valid old schema or a valid new schema. Schema/provenance mismatch refuses startup. Older binaries must refuse the upgraded schema; rollback means restoring a consistent whole backup, not dropping the audit tables or mixing old/new financial files.

Record an immutable `legacy_audit_boundary` with the existing checkpoint, schema/source version, migration time and a reproducible digest of existing ledger identities/content. Existing positive rows retain their original identity guards. Do not manufacture raw evidence or non-credit dispositions for historically skipped records. The complete journal guarantee starts **after that declared boundary**; it is not retroactive proof of full historical audit coverage. Backfilling historical evidence or questioning the trusted legacy boundary requires separate review, without rewriting old payments or resetting the checkpoint.

During a blocked recovery, the operator may inspect bounded reasons and evidence IDs, restore unavailable provider access through separately authorized setup, or supply evidence for a future profile proposal. The operator cannot click “ignore”, edit an amount, select a new head, clear storage or mark an unsupported row safe. A new approved profile is shipped as a versioned release; restart resumes from the same stored boundary and revalidates the entire pending batch. Persisted blocked assessments never become an implicit authorization.

The existing M6A backoff, freshness checks and supervision continue. Unknown value/semantics/continuity keeps watcher `error` and disables charges. A successful journal commit can restore health only after the complete recovery window is verified. Late processing stays late; recovery cannot retroactively reopen orders that expired during the blockage. Valid payments behind an unresolved record remain uncommitted under the existing whole-batch contract.

## 8. Required recovery and regression acceptance

Implementation approval must include all of these tests, using deterministic local fixtures and a real durable SQLite engine. Live semantic validation is a separate gated activity.

| Test group | Required assertions |
|---|---|
| Eligibility | Approved positive and zero profiles; every required field removed or malformed; null source/value; explicit zero; mismatched credit; extra currencies; unknown payload/phase; non-final/emulated/bounced/aborted/destroyed/token/outgoing records. Unknowns block and never create a non-credit disposition |
| Provenance | Unapproved/missing/mismatched profile/fixture/validator digest rejected; no runtime whitelist or per-record approval shortcut; mocks cannot enable a live profile |
| Mixed batches | Positive payment → verified non-credit → partial/top-up/overpayment, in real account order; every traversed identity covered; only actual payments change receipts/sales; unmatched positive funds remain in the ledger |
| Exactly once | Duplicate poll, duplicate batch, reconnect, close/reopen, repeated failed catch-up, and crash-after-commit-before-broadcast produce one disposition/payment and one allocation effect; hash/LT collision and conflicting duplicate content block |
| Atomic failure | Inject failure after each evidence, disposition, payment, order, batch and checkpoint write; after rollback/reopen, either the old complete financial boundary or the new complete boundary exists, never a mixture. Staged evidence is not counted as committed history |
| Blocked recovery | Unsupported → restart → compatible supported evidence replays the same checkpoint exactly once, preserving prior blocked evidence; permanently unsupported stays blocked across restart; contradictory known value does not become a zero disposition |
| Continuity | Missing checkpoint, absent predecessor, interior/cross-page gap, wrong receiver/network, changing captured window, anchor conflict, duplicate identity and page bounds all block; a safe-looking zero row never bypasses them |
| Migration | Empty/provisioned/partially paid/terminal legacy databases preserve payments, orders and checkpoint; no fabricated historical evidence; fail mid-migration and reopen safely; old binary rejects new schema; consistent backup/restore |
| Immutability | SQL UPDATE/DELETE rejected for evidence, approvals, dispositions, batches and payments; cross-table payment/non-credit collision and invalid kind/reference/value combinations rejected |
| Conflicting evidence | Harmless metadata variants retained separately without double credit; financially relevant conflicts latch and never overwrite committed facts; no automatic correction of a prior non-credit disposition |
| Bounds and privacy | Exact full evidence digest/encoding, integer/string preservation, duplicate JSON keys rejected, oversized/disk-full/corrupt evidence blocks, repeated same failure deduplicates storage, no credential metadata/public raw-evidence leakage |
| Lifecycle and concurrency | Simultaneous/stale batch commits compare checkpoints; no network I/O under engine/shared locks; stop/deadline during final page/assessment/before commit leaves boundary unchanged; no SQLite close under an active poll thread |
| Existing behavior | Complete backend/frontend/probe regression, typecheck/build/pack. Preserve confirmation, partial/top-ups/overpayments, late/cancel/after-paid, auth, Telegram pending state, strict STT finalization, native exit and offline simulation |

Tests currently expecting `skip` solely from null source/value fields must either supply the newly approved positive proof or assert blocking under this explicitly tightened contract. Document that intentional expectation change; do not weaken continuity, payment-allocation or finalization assertions. Positive-payment regression behavior remains unchanged.

Required evidence before acceptance: final integration SHA and clean tree; profile predicate/fixture/source matrix; exact migration and immutable-schema checks; crash-injection results; full regression results; explicit statement of which provider semantics are genuine-fixture verified versus mocked. Do not report F1 fully solved while an unsupported family still lacks a safe disposition; report which previously blocking records the approved profiles actually cover.

## 9. Approval boundary and suggested next action

Approval of this contract would authorize preparing a concrete implementation handoff for the journal, additive migration and typed engine/watcher interfaces. It would **not** authorize live calls, credential access, wallet transfers, exposure, deployment, a new profile without evidence, or reinterpretation of payment policy. Worker assignments and actual implementation remain a subsequent explicit instruction.

Recommended decision: accept the audit/atomicity contract with the narrow eligibility rules above, then approve an initial genuinely verified profile matrix and the concrete migration/interface handoff before authorizing implementation. If no newly blocking family can be proven safe, keep it blocked and use the reliable offline demonstration rather than weakening the contract.
