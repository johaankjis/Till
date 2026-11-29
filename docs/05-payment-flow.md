# 5. Payment contract

## Units and network

Use the product label GRAM provisionally; verify current TON/Gram naming. The MVP unit contract is 1 GRAM = 1,000,000,000 nano. All calculations use integers; all JSON nano fields are decimal strings. Only testnet is supported. Refuse startup with mainnet configuration; compare canonical receiving accounts against the immutable configured seller address. An address flag alone does not establish network safety.

## Permanent order codes and lens references

Full code: `TILL-` plus 12 cryptographically random characters from `23456789ABCDEFGHJKMNPQRSTUVWXYZ`. Example: `TILL-7F3K9Q2M6R8X`. A global database primary key rejects collisions; regenerate and retry. Retain every order, including terminal orders, and never reuse codes. Do not reset a receiving account's database during the MVP: that would destroy its code registry and recovery boundary. A separate disposable deployment uses a fresh random code namespace and a different test receiver; never import/reissue previous codes.

Storage, comments, payment QR payloads, payment URLs, API identifiers and Telegram requests always carry the full code. The glasses display `…2M6R8X`, the final six characters prefixed by an ellipsis. This reference is display-only and may collide: navigation and commands always retain the full code. If references for distinct full codes collide within the snapshot's navigation list, extend their suffixes until distinct, up to the full code if necessary; wrap to a second line if required. Repeated views of the same full code share a reference. Never resolve a payment or command from a shortened reference. The separate onboarding sticker QR carries a seller bot-start link, not an invoice.

## Customer handoff

Only customers with seller membership and a current unambiguous username can receive MVP charges. The bot request links to `/pay/{full_code}`. The public page displays seller, full code, requested amount, accepted amount, remaining amount and status. It offers payment buttons only for `pending` or `underpaid` orders before expiry. Recompute remaining nano on every visit; the wallet link carries that remainder and the original full code. A stale link cannot prevent an onchain payment, so the watcher must still classify extras and late transfers.

Candidate links to verify on a real testnet phone:

```text
https://app.tonkeeper.com/transfer/<SELLER_ADDRESS>?amount=500000000&text=TILL-7F3K9Q2M6R8X
ton://transfer/<SELLER_ADDRESS>?amount=500000000&text=TILL-7F3K9Q2M6R8X
```

Example request: `Pay 0.5 GRAM to Sam's Coffee · TILL-7F3K9Q2M6R8X`. Confirm Telegram button restrictions, URL encoding and testnet wallet handoff before relying on these links. No TON Pay dependency in MVP.

## Matching and lifecycle

| Condition at backend processing time | Result |
|---|---|
| Valid active order and cumulative accepted sum below request | Allocate transfer; `underpaid`; request remainder using same code |
| Sum reaches/exceeds request | Allocate transfer; `paid`; record first `paid_at`; show excess separately |
| Deadline reached, including an underpaid order | `expired`; new transfer recorded as unallocated `late`, except the M6D-R2 delayed confirmation below |
| Order `expired`, verified chain time in [created_at, expires_at), processed ≤ expires_at + 24 h (M6D-R2) | Allocate as a delayed confirmation; `paid` once the allocated sum reaches the request, otherwise stays `expired` with the allocation retained ([docs42](42-milestone-6d-r2-history-head-verification.md) §5) |
| Seller cancelled order | New transfer recorded as unallocated `late` |
| Order already paid | New transfer recorded as unallocated `after_paid` |
| No valid single code / unknown code | Unallocated `invalid_comment` / `unknown_code` |
| Transfer chain time predates order creation | Unallocated `predates_order` |
| Previously recorded transaction identity | No-op |

Deadline is creation + 600 seconds; top-ups do not extend it. Cancellation targets an explicit full code and is allowed for pending/underpaid orders. Cancellation and expiry retain partial allocations. No refunds, reopening or manual voice allocation.

**Timeliness (amended by M6D-R2, [docs42](42-milestone-6d-r2-history-head-verification.md) §5):** processing time still expires orders and decides eligibility for cancelled and paid orders. For an `expired` order, a payment on the verified history path whose engine-re-encoded chain time is at or after `created_at` and before `expires_at` is allocated when it is first processed no later than `expires_at` + 86400 s. It is recorded as an immutable delayed confirmation, and the customer message says it was confirmed late because of a delayed network confirmation. A chain time at or after expiry, or processing after the grace, stays `late`. Cancelled orders are never reopened, and no order returns to an active state. Indexing delays longer than the grace, or backend outages, can still require attention outside Till.

## Watcher and recovery

Milestone 2 implements this algorithm in [watcher.py](../backend/app/watcher.py), tested with fabricated/raw fixture history. The application defaults to a durable mock chain and performs no toncenter requests; its short local polling interval is not a recommended live API rate. Real target-wallet settlement behavior remains gated as recorded in [results](16-milestone-2-results.md).

1. Poll the configured testnet receiving account every 2.5 seconds during an active demo session, even with no open orders. The watcher is an in-process service, independent of glasses connectivity.
2. Capture a chain head and page backward to the durable previous checkpoint, verifying account-chain continuity. The latest 20 transactions alone are insufficient. Process the complete captured batch oldest first. Since M6D-R2 the listing head is also verified against the account state (`accountStates`); a listing behind the account head is recovered by an anchored ascending scan from the checkpoint, or reported as `provider_lagging`, never as healthy ([docs42](42-milestone-6d-r2-history-head-verification.md) §3–§4).
3. Validate successful, non-bounced, positive native-coin incoming transfers to the configured canonical account. Chain metadata must prove acceptance; unresolved/unsupported transactions block checkpoint advancement. M6B requires a durable, approved versioned non-credit disposition before any non-payment record may advance; the production non-credit allowlist is empty. Null fields and apparent zero value are insufficient. Do not allocate outgoing messages, failed transactions or token transfers.
4. Normalize decoded comment whitespace/case and extract exactly one complete `TILL-` + 12-character token with boundaries. Multiple code tokens, including repeated identical tokens, are invalid. Extra surrounding prose is allowed.
5. Verify order destination/seller, creation time and current lifecycle eligibility. The code identifies an invoice, not the Telegram identity or wallet owner of the payer.
6. Atomically insert complete evidence/assessments/history dispositions, insert ledger rows, allocate eligible payments, transition orders and advance the checkpoint only for a completely validated batch. M6B revalidates the entire manifest in the engine and compares the expected checkpoint; the payment-only `process_batch` interface cannot advance it. See the [approved history contract](34-f1-recovery-contract-proposal.md) and [implementation results](36-milestone-6b-results.md). Uniqueness is `(network, receiving_account, tx_hash)`. Roll back on interruption; retries must not double-count.
7. Broadcast committed snapshots; retry Telegram status edits independently. Network errors and HTTP 429 use bounded backoff without advancing the checkpoint.

Initial provisioning captures and persists the current account head before enabling charges; historical pre-provisioning transfers are outside the ledger. Since M6D, the complete pre-provisioning history is retained as immutable, disclosed, permanently excluded evidence. Positive historical credits are disclosed as positive and never become payments, sales or non-credit dispositions ([docs39](39-m6d-initial-provisioning-boundary-proposal.md)). For an empty account persist a checkpoint row with both hash and logical time null; absence of a row means provisioning is incomplete. Catch-up from this empty boundary must verify history back to the account's beginning. On restart, catch up from the stored boundary; never replace it with the latest head. If history is unavailable or continuity cannot be established, expose a watcher error and stop new charges until recovery. No time-window shortcut or silent skipping.

The concrete v3 endpoint, pagination and success fields require fixture evidence. The probe uses `/api/v3/transactions?account=<address>&limit=20&sort=desc` anonymously; `X-API-Key` is an optional future authenticated path requiring authorized credentials. Verify logical-time/hash continuity; if v3 cannot establish it, use a verified v2 account-history adapter. Do not invent response fields.

Milestone 1 [inspection evidence](../probes/ton/README.md) verified anonymous v3 access, incoming `message_content.decoded.comment`, and a two-page predecessor hash/LT window. Inclusive `end_lt` can target the prior tail's predecessor. A real generic-comment fixture and synthetic Till-code fixture are distinct. These observations do not yet validate production checkpoint recovery or the configured seller wallet's complete acceptance policy; retain the fail-closed contract above.

## Daily sales and stretch

Daily sales count/sum use requested amounts of orders first paid that Dubai day, as defined in [architecture](02-architecture.md). Extras and unmatched funds remain separate. Open tabs, menu pricing, manual allocation and TON Pay checkout are deferred; amount-only speech cannot create an MVP order.
