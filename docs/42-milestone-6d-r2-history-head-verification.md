# 42. Milestone 6D-R2: history-head verification and chain-time reconciliation

**Status: approved scope A, B and C, implemented and verified offline. Nothing was deployed, migrated, provisioned or transferred, and no Toncenter or Telegram call was made.** This document amends the architecture contract: the [payment contract](05-payment-flow.md), the [engine contract](15-milestone-2-contracts.md) and the [audited history contract](34-f1-recovery-contract-proposal.md). Results, test counts and the bundle are in the [M6D results R2 addendum](41-milestone-6d-results.md#addendum-history-head-verification-and-chain-time-reconciliation-m6d-r2).

## 1. Incident

**The payment.** The second live testnet payment paid order `TILL-T6VY9DN42UHQ` (500,000,000 nano, comment `TILL-T6VY9DN42UHQ`).

| Fact | Value |
|---|---|
| Seller account | `0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1` |
| Transaction | hash `VL9Y50CjoaygpGT3mV+6pPgJWIQZW+AD37eg9hcrPn0=`, LT `112136878000001` |
| Chain time | `1795637056` = 2026-11-25T20:04:16Z |
| Kind | Ordinary, not aborted, positive native credit with a text comment |
| Predecessor | Exactly the stored checkpoint: LT `112006266000003`, hash `iyiJDd+Pk7BXuk6yom8hnaiJgi4rwxCXBjcOXNSJ7qY=` |
| Order | Created 20:03:10Z. Expired by processing time at 20:13:10Z |

**What happened.** For more than an hour, Toncenter v3 served the watcher's exact query `transactions?account=A&limit=20&sort=desc` without the new transaction. The watcher saw head == checkpoint and no new rows, so it reported **healthy** and silently missed the payment. Had the provider caught up later, the old `_classify` would have marked it `late`, because lateness depended only on the order's processing-time status. The customer had paid on chain 9 minutes before expiry.

## 2. Genuine evidence

The anonymous, read-only response bodies are committed byte-for-byte under [`backend/tests/fixtures/m6d_r2_toncenter/`](../backend/tests/fixtures/m6d_r2_toncenter/README.md), with `SHA256SUMS`. Response headers were not retained because they carried Cloudflare cookies.

| Query | Includes the new transaction? | Fixture |
|---|---|---|
| `transactions?account=A&limit=20&sort=desc` (the watcher query) | **No** | `seller_desc_head_stale.json` |
| Same, with `end_lt=112136878000001` | **No** (byte-identical) | `seller_desc_endlt_new_head_stale.json` |
| `sort=asc` without `start_lt` | **No** | `seller_asc_nostart_stale.json` |
| `sort=asc&start_lt=<checkpoint LT>` | Yes: `[checkpoint, new]`. **`start_lt` is inclusive** | `seller_asc_from_checkpoint.json` |
| `sort=asc&start_lt=<checkpoint LT>&end_lt=<new LT>&limit=1` | `[checkpoint]` | `seller_asc_from_checkpoint_limit1.json` |
| `sort=asc&start_lt=<checkpoint LT + 1>` | Yes: `[new]` | `seller_asc_after_checkpoint.json` |
| `accountStates?address=A&include_boc=false` | Yes: `last_transaction_lt`/`_hash` = the new transaction | `seller_account_state.json` |
| `transactionsByMessage` | Yes | `transactions_by_in_msg.json` |
| HTTP 429 body | | `rate_limited_429_body.json` |

The tests replay these bodies through the **real** `ToncenterClient` over a fake HTTPS connection, with no network.

## 3. Account-head verification (scope A)

Every poll whose client offers the account state reads it **after** the descending listing. The live Runtime always requires it (`verify_account_head=True`); the mock chain offers it too. The order matters: a transaction that lands between the two reads makes the account head S newer than the listing head H, which the forward scan handles correctly. Reading the account state first would turn it into a spurious `account_state_stale`.

**Client.** `ToncenterClient.fetch_account_state(account)` sends `GET /api/v3/accountStates?address=<raw>&include_boc=false` to the fixed testnet host. It shares the transport of `fetch_page`: redirects refused, bounded per-operation and total timeouts, size bound, strict JSON, and the same R1 error categories (`http`, `timeout`, `transport`, `invalid_response`, `access_refused`, `rate_limited`). `parse_account_state` requires:

- exactly one account, matching the canonical address;
- `last_transaction_lt` and `last_transaction_hash` both present;
- either both null (a never-used account) or both set;
- the LT as a canonical decimal string within uint64 and not `0`;
- the hash as a base64 256-bit value.

Anything else is a sanitized `invalid_response`.

**Pacing (shared with the listing and the forward scan).** Each read starts at least `ToncenterClient.watcher_min_interval` (1.5 s, the R1 provisioning interval) after the previous read ended, including the last read of the previous poll. HTTP 429 is retried at most **2** times. The waits are 2 s and 4 s, never shorter than the 1.5 s spacing and never sooner than `Retry-After`. A single wait is capped at 10 s and the waits of one poll at 15 s in total. A `Retry-After` above 10 s fails at once, as does any wait that would cross the 45 s poll deadline. Sleeping is interruptible by a stop request. Exhaustion is a sanitized, transient `WatcherRateLimited` (status `error`, retried by supervision, never latched). The provider body, URL, account and credentials never appear in the error.

**State table.** C is the stored checkpoint, H the listing head (descending page[0]) and S the verified account head. "Equal LT" is exact integer equality.

| Situation | Action | Status / reason code |
|---|---|---|
| S == H (hash and LT) | Commit the listing window exactly as before (M6B) | `healthy` |
| S.lt == H.lt, hash differs | Record an observation, then fail closed. Latched by supervision like other integrity conflicts | `error` / `head_conflict` (non-transient) |
| S.lt == C.lt, hash differs | Same | `error` / `head_conflict` |
| S.lt > H.lt (listing behind) | Anchored forward scan from C to exactly S (§4), including H < C (the listing is behind the checkpoint) and an empty listing | `healthy` after the commit |
| S.lt < H.lt | Transient provider inconsistency. Observation recorded, no commit, retried next poll | `provider_lagging` / `account_state_stale` |
| S older than C, or S null while C is set | Fail closed. If the listing raised the same failure, its original message is kept | `error` / `checkpoint_ahead_of_head` |
| S null, C null/null, empty listing | Existing semantics: verified empty account | `healthy` |
| S null, but the listing has rows | Stale account state | `provider_lagging` / `account_state_stale` |

**Healthy only on a verified head.** With verification on, `healthy` is reported only when the committed (or no-op) head equals S. A defensive check after the commit enforces this.

**New status `provider_lagging`.** It is transient, non-healthy and never latched. It is set by `account_state_stale` and by a forward scan that ends before reaching S (empty page, or a page with no progress).

- **Readiness.** `Runtime.watcher_detail_status` and authenticated `/seller/readiness` report it, with the blocking requirement `watcher_provider_lagging`. `watcher_diagnostics()` reports `blocked = "provider_lagging"` and `reason_code`.
- **WebSocket.** The snapshot keeps the three wire statuses the companion validates (`healthy`, `catching_up`, `error`), so a lagging provider appears there as `error` and charges stay disabled. **No frontend change.**

## 4. Bounded forward history scan (scope B)

When S.lt > H.lt, the watcher calls the new client method `fetch_page_ascending(account, start_lt, end_lt, limit)` (`sort=asc`, both bounds inclusive). The mock chain implements it consistently.

1. **First page:** `start_lt = C.lt`, `end_lt = S.lt`, `limit = max(2, page_size)` (20 in production). Each page repeats one row, so it needs at least 2 rows.
2. **Anchor.** Row 0 of the first page must be exactly the stored checkpoint record (hash and LT). The same LT with another hash is `anchor_conflict`; anything else is `checkpoint_not_found`. For a null/null checkpoint, `start_lt = 0` and the first row must link to the zero predecessor. The refetched record is the window's `anchor`.
3. **Continuity.** Every row passes `_verify_row`: account, well-formed identity and predecessor. Each kept row's `prev_trans_hash`/`prev_trans_lt` must equal the previous row's identity, with strictly increasing LT. A repeated identity, including the anchor reappearing, is `duplicate_identity`.
4. **Next page:** `start_lt` = the last kept row's LT. Its first row must equal that row; it is verified and dropped (`continuity_gap` otherwise).
5. **Termination:** exactly when a row's identity equals S. Every other ending is a failure:

   | Ending | Reason code | Status |
   |---|---|---|
   | A row past S.lt, or rows after S in the same page (overshoot) | `continuity_gap` | `error` |
   | A row at S.lt with another hash | `head_conflict` | `error`, latched |
   | An empty page, or a page with no new row, before S | `continuity_gap` | `provider_lagging` |
   | More than `max_pages` (100) forward pages | `page_bound` | `error` |
   | The 45 s poll deadline passes | — (deadline) | `error` |

6. **Cross-check.** Every listing row newer than C must be the forward-scan row at the same LT. A missing row is `continuity_gap`; another hash is `head_conflict`.
7. **Hand-off** to the **unchanged** `commit_verified_history_batch`, with a `HistoryWindow` of:
   - `expected = C`;
   - `head = S`;
   - `rows` = the verified rows, oldest first;
   - `anchor` = the refetched checkpoint record;
   - `source.provider` = `<provider>.forward-scan` (for example `toncenter-testnet-v3.forward-scan`), the bare endpoint, the page count and the simulation flag. This records in the batch manifest that the forward scan was used.

   The engine re-encodes and re-assesses everything, exactly as for the listing path.
8. **S == C with a listing behind C** (the normal state right after a forward-scan commit while Toncenter's listing is still stale): the scan ends right at the anchor and returns no rows. That is a verified no-op, so the seller is not blocked until Toncenter repairs its listing.
9. **Evidence on failure.** Every row fetched in a failed window (listing and forward pages) is retained through `record_history_observation`. It is append-only and deduplicated, and the source records the forward scan. Pre-boundary rows remain excluded from journal evidence. No secret is stored.

**Preserved:**

- the append-only journal;
- engine re-encoding and profile re-assessment;
- the single atomic checkpoint-advancing path (`commit_verified_history_batch`), with no reset or advance outside it;
- the M6B and M6D (v3) triggers, unchanged;
- no payment-only fallback;
- fail closed on any inconsistency.

The genuine fixtures prove the provider shapes the scan relies on. Live behaviour after deployment remains to be observed.

## 5. Chain-time timeliness with a 24-hour reconciliation grace (scope C)

`RECONCILIATION_GRACE_SECONDS = 86400` (`app.orders`, mirrored by `app.db` and the schema v4 CHECKs). Rule version `till-chain-time-grace.v1`.

**Where it applies.** Only on the verified history path: `commit_verified_history_batch` → `_record(..., chain_time_verified=True)`. There the chain time is the `now` of the engine's own re-encoded canonical row, never an adapter-supplied `observed_at`. Processing-time expiry still runs first in the same transaction. The legacy payment-only `process_batch` keeps the conservative processing-time rule.

`_classify(order)`, in order:

| Order / transfer | Result |
|---|---|
| No valid code, unknown code or another seller | `invalid_comment` / `unknown_code` (unchanged) |
| chain_time < created_at | `predates_order` (unchanged) |
| `paid` | `after_paid` (unchanged; never double-counted) |
| `cancelled` | `late` (unchanged; **never reopened or settled**) |
| `expired`, chain-time verified, created_at ≤ chain_time < expires_at **and** processing time ≤ expires_at + 86400 s | **allocated as a delayed confirmation** |
| `expired`, otherwise (chain time at or after expiry, or processed after the grace, or unverified chain time) | `late` (unchanged) |
| `pending` / `underpaid` | allocated (unchanged) |

Strict matching is unchanged:

- the exact full code;
- the same seller and receiving account (also checked by the ledger triggers);
- testnet only;
- the exactly-once identity guards (`UNIQUE (network, receiver, tx_hash)` and `(…, tx_lt)` on payments and on the new table).

A duplicate or replayed transaction is a no-op.

### State transitions

- **`expired` → `paid`** when the exact allocated sum (`received_before` + this payment) reaches the amount. `paid_at` is the processing time, so it is after `expires_at`, and the daily total counts the sale on the processing day (Asia/Dubai), like any other `paid_at`. `telegram_sync_pending = 1`.
- **`expired` stays `expired`** when the sum stays below the amount (outcome `partial`). The allocation is recorded and visible as received funds and the existing `partial_closed` problem, and the message is re-rendered (`telegram_sync_pending = 1`).

  **Why no `underpaid`:** `underpaid` is an *active* state. It reopens payment buttons and the payment page, and invites more transfers after the customer was told the order expired. That would turn a bounded reconciliation into reopening, which the contract forbids. No new state is invented; a later transfer that was also sent before expiry and is processed within the grace can still complete the order to `paid`.
- `cancelled` and `paid` never change. Nothing ever returns to `pending` or `underpaid`.

### Auditable record: schema v4

Each delayed allocation first inserts an immutable `delayed_confirmations` row in the same transaction, **before** the payment row. It records:

- the order and transaction identity;
- the amount and chain time;
- the order's `created_at`/`expires_at`;
- `processed_at` (= the payment's `observed_at`);
- `received_before_nano`;
- the outcome `paid` or `partial`;
- the rule version and grace.

`OrderEngine.delayed_confirmations(seller_id)` lists them read-only. It is also derivable as `paid_at > expires_at` with the payment's `chain_time`.

## 6. Schema v4 (additive, migration-safe)

**Why a schema change is genuinely required.** Two v1 guards make the approved rule impossible: `payments_allocation_eligible` (allocation only to `pending`/`underpaid`) and `orders_terminal_never_reopen` (no transition out of `expired`). SQLite cannot edit a trigger, and all BEFORE triggers fire, so no additive trigger can relax them.

[`schema_v4_reconciliation.sql`](../backend/app/schema_v4_reconciliation.sql):

- **New immutable tables:** `delayed_confirmations` and the singleton `reconciliation_schema_origin`. UPDATE and DELETE are rejected. An insert guard requires an `expired` order of this seller/receiver with the exact terms, an identity not yet in the ledger, the processing time within `expires_at` + grace, and an outcome consistent with `received_before`. CHECKs enforce created_at ≤ chain_time < expires_at ≤ processed_at.
- **Narrower replacements of the two v1 guards** (dropped by name and recreated as `*_v4`):
  - `payments_allocation_eligible_v4` is identical for active orders. An allocation to an `expired` order is admitted only with a matching `delayed_confirmations` row (order, tx hash/LT, amount, chain time, processing time) inside the grace.
  - `orders_terminal_never_reopen_v4` is identical, except for the single `expired` → `paid` transition. It needs a `paid`-outcome delayed confirmation whose payment is the order's latest allocated payment and whose processing time equals the new `paid_at`. `orders_paid_requires_ledger` still applies.
- **Unchanged:** the v2 journal and v3 boundary DDL and triggers. No existing row is rewritten.

**Startup and migration.**

- Startup verifies the exact v1+v2+v3+v4 object set (the dropped v1 names must be absent), the provenance rows and the origin digest.
- Fresh files are created as v4.
- v1, v2 and v3 files migrate only through `python -m app.cli migrate --database … --backup-verified`, in one `BEGIN IMMEDIATE` transaction. An interruption leaves the previous valid schema.
- Older binaries refuse `user_version = 4`. Rollback means restoring the pre-migration backup.
- A v3 file migrated by this release records `reconciliation_schema_origin.origin = migrated_v3`.

## 7. Notifications, glasses and snapshot

`pending_notifications` adds `delayed_confirmation` (chain time, processing time, outcome) for orders that have one. `BotAdapter` edits the **same** order message through the existing `telegram_sync_pending` outbox. It is never a separate message and never a new network path.

- **Paid, confirmed late:**

  ```text
  PAID · 0.5 GRAM to <seller>
  Confirmed late: the network confirmation was delayed. Paid on chain at 2026-11-25 20:04:16 UTC, before the order expired.
  TILL-… · @customer
  ```

- **Expired with a delayed partial allocation:** the existing EXPIRED text with "Received … GRAM (kept for review)", plus: "A payment sent on chain at … UTC, before the order expired, was confirmed late because the network confirmation was delayed."

**Ordering.** The processing-time expiry has already set the message to EXPIRED (sync pending, acknowledged). The delayed allocation sets sync pending again, so the correction always follows the EXPIRED edit.

**Two limits of this flow:**

- Telegram edits do not create a new push notification.
- Till has no seller Telegram chat. The seller sees the result on the lens and companion through the normal snapshot.

The order becomes `paid` through the normal snapshot/event path: `recent_terminal_orders` and the newly observed PAID transition. No frontend code changed.

## 8. TILL-T6VY9DN42UHQ

There is no special-casing in code. The general rule covers it:

- created 20:03:10Z, expires_at 20:13:10Z;
- chain time 20:04:16Z, so created_at ≤ chain_time < expires_at;
- amount 500,000,000 ≥ the amount.

**Deadline.** The deployed R2 watcher's forward scan must commit the transaction with processing time **≤ 2026-11-26T20:13:10Z** (expires_at + 24 h; the engine truncates to whole seconds). Then it is allocated, the order becomes `paid` and the delayed-confirmation edit is queued. Processing after that instant records it as `late`, and it stays unallocated.

**Precondition.** The transaction must not be committed first by the currently deployed `d196617` watcher. If Toncenter's listing catches up while that watcher runs, it records the payment as `late`. That ledger row is immutable, and R2 never reclassifies it.

The regression test replays this exact incident from the genuine fixtures:

- **Setup:** checkpoint `112006266000003`; the order created 20:03:10Z; EXPIRED delivered at 20:13:10Z.
- **R2 poll at 21:05:00Z:** status healthy, forward scan used; the order is paid with `paid_at` 21:05:00Z; one `delayed_confirmations` row; the checkpoint is `112136878000001`; the correction edit is queued and delivered.
- **Next poll**, against the still-stale listing: a healthy no-op.
- **Grace variants:** exactly at the deadline → paid; one second later → late.

## 9. Reason codes

| Code | Meaning | Status | Latched |
|---|---|---|---|
| `head_conflict` | Two provider views report different records at one LT (account vs listing, account vs checkpoint, forward vs listing, or forward vs account) | `error` | **Yes** |
| `account_state_stale` | Account state older than the listing (or null while the listing has rows) | `provider_lagging` | No |
| `checkpoint_ahead_of_head` | Verified account head older than the stored checkpoint (or null) | `error` | No |
| `checkpoint_not_found` | The forward scan does not begin at the stored checkpoint record | `error` | No |
| `anchor_conflict` | Another record at the checkpoint LT | `error` | No |
| `continuity_gap` | Broken link, missing overlap, overshoot past S, or a listing row missing from the scan | `error` | No |
| `continuity_gap` (lagging) | Empty or no-progress forward page before S | `provider_lagging` | No |
| `duplicate_identity` | Repeated identity in the scan | `error` | No |
| `page_bound` | Forward-scan page bound exhausted | `error` | No |
| `account_mismatch` / `malformed_identity` | Per-row verification, as before | `error` | No |

"No" means the failure is treated as transient: supervision keeps retrying from the unchanged checkpoint, and nothing is skipped or reset. Engine-side M6B codes are unchanged.

## 10. What is preserved

- **Journal and ledger.** The M6B journal, evidence, assessments, profiles and the atomic commit are unchanged. The production non-credit allowlist stays empty. The payment ledger is immutable, with exactly-once identity guards.
- **Boundary.** The M6D v3 boundary, pre-boundary exclusion and its triggers are unchanged. The boundary never moves.
- **Lifecycle.** Processing-time expiry still runs first. Partial, top-up and overpayment arithmetic is unchanged. Cancelled orders are never reopened. Paid orders give `after_paid`.
- **Mock mode.** `MockChainClient` reports its own head consistently. All existing mock tests pass unchanged. The live-runtime test helpers now also serve the account state from their fixture chains.
- **Unchanged components:** frontend, probes, dependency locks and Dockerfiles.
