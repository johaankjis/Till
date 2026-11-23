# 2. Architecture contract

Approved Milestone 0 design. Milestone 2 now implements the hardcoded thin path described in [results](16-milestone-2-results.md): one FastAPI process, standard-library SQLite and one locally provisioned mock demo seller. Multi-seller administration is outside the MVP, and every private operation remains seller-scoped. The full-MVP diagram below includes future STT/parser nodes; Milestone 2 replaces them with a hardcoded draft. M3 adds explicit offline STT/parser orchestration and constructor-injected vendor adapters while preserving that fallback; live provider/device verification remains gated.

M4 adds validated public configuration, safe readiness diagnostics and an explicit testnet-demo entrypoint with separate immutable receiver/database/checkpoint, real HTTP transports and authenticated private Telegram onboarding. These paths have mock/localhost validation; live acceptance remains an operator gate in the [setup checklist](21-live-demo-setup.md). Default payment/speech simulation is preserved.

## Components and sequence

```mermaid
flowchart LR
    G["G2 app: TypeScript / Vite"] <-->|"Authenticated WebSocket: audio, commands, snapshots"| B["FastAPI + SQLite"]
    B --> S["Deepgram STT; optional Whisper fallback"]
    S --> P["Claude charge parser"]
    P --> B
    B --> T["Telegram bot"]
    T --> C["Customer: Telegram + testnet wallet"]
    C --> H["Public /pay/{full_code}"]
    H --> C
    C --> N["TON testnet"]
    B -->|"Read-only watcher"| N
```

1. Seller pairs, authenticates and receives a full snapshot.
2. Audio becomes a transcript and a validated decimal-string charge for a known customer.
3. Backend issues a draft ID. Seller confirms it; one database transaction creates at most one order for that draft.
4. Bot delivers a public payment-page link carrying the full order code. The customer signs the transfer in their own wallet.
5. Watcher validates a receiving-account transaction and atomically records it, allocates it and updates the order.
6. Backend broadcasts a full snapshot. Telegram notification failures never roll back a payment; retry edits using the persisted request message ID.

## SQLite schema contract

This is the approved minimal schema contract. [Base schema](../backend/app/schema.sql) version1 implements it with additional integrity checks, indexes and immutability triggers. M6B layers the [schema-v2 history journal](../backend/app/schema_v2_journal.sql) onto that unchanged base, using an explicit additive migration for existing databases; see [M6B migration and results](36-milestone-6b-results.md). The SQL below remains the original financial schema contract. Foreign keys are enabled. UTC timestamps are stored to whole-second precision. Individual nano values use signed 64-bit integers; aggregate received/sales totals use exact Python integers and JSON decimal strings so overpayment does not overflow SQLite SUM.

```sql
CREATE TABLE sellers (
  id INTEGER PRIMARY KEY,
  display_name TEXT NOT NULL,
  network TEXT NOT NULL CHECK (network = 'testnet'),
  wallet_address TEXT NOT NULL UNIQUE, -- canonical receiving account; immutable in MVP
  created_at TEXT NOT NULL
);
CREATE TABLE customers (
  telegram_id INTEGER PRIMARY KEY,
  username TEXT,                      -- current lowercase username, no @; mutable
  chat_id INTEGER NOT NULL,
  first_seen_at TEXT NOT NULL
);
CREATE TABLE seller_customers (
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  customer_id INTEGER NOT NULL REFERENCES customers(telegram_id),
  joined_at TEXT NOT NULL,
  PRIMARY KEY (seller_id, customer_id)
);
CREATE TABLE orders (
  code TEXT PRIMARY KEY,              -- full TILL- + 12 random characters; never reused
  draft_id TEXT NOT NULL UNIQUE,       -- durable confirmation deduplication
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  customer_id INTEGER NOT NULL,
  customer_username TEXT NOT NULL,    -- display snapshot at creation
  amount_nano INTEGER NOT NULL CHECK (amount_nano > 0),
  status TEXT NOT NULL CHECK (status IN ('pending','underpaid','paid','expired','cancelled')),
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  paid_at TEXT,                       -- UTC processing time of first paid transition
  cancelled_at TEXT,
  telegram_chat_id INTEGER,
  telegram_message_id INTEGER,        -- original request, for retryable status edits
  telegram_sync_pending INTEGER NOT NULL DEFAULT 1 CHECK (telegram_sync_pending IN (0,1)),
  telegram_error TEXT,                -- redacted delivery/edit failure for seller snapshot
  FOREIGN KEY (seller_id, customer_id) REFERENCES seller_customers(seller_id, customer_id)
);
CREATE TABLE payments (
  id INTEGER PRIMARY KEY,
  network TEXT NOT NULL CHECK (network = 'testnet'),
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  receiving_account TEXT NOT NULL,
  tx_hash TEXT NOT NULL,
  tx_lt TEXT NOT NULL,                -- chain logical time; compare numerically
  chain_time TEXT NOT NULL,
  observed_at TEXT NOT NULL,
  amount_nano INTEGER NOT NULL CHECK (amount_nano > 0),
  comment TEXT,
  order_code TEXT REFERENCES orders(code), -- non-null only for accepted allocation
  referenced_code TEXT,               -- parsed code, even when unallocated
  classification TEXT NOT NULL CHECK (classification IN
    ('allocated','unknown_code','invalid_comment','predates_order','late','after_paid')),
  UNIQUE (network, receiving_account, tx_hash),
  CHECK ((classification = 'allocated') = (order_code IS NOT NULL))
);
CREATE TABLE watcher_checkpoints (
  seller_id INTEGER PRIMARY KEY REFERENCES sellers(id),
  tx_hash TEXT,                       -- null only for explicit empty-history checkpoint
  tx_lt TEXT,                         -- null only with null hash
  updated_at TEXT NOT NULL,
  CHECK ((tx_hash IS NULL) = (tx_lt IS NULL))
);
CREATE TABLE pairing_codes (
  code_hash TEXT PRIMARY KEY,
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  expires_at TEXT NOT NULL,
  failed_attempts INTEGER NOT NULL DEFAULT 0,
  consumed_at TEXT
);
CREATE TABLE sessions (
  token_hash TEXT PRIMARY KEY,
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  expires_at TEXT NOT NULL,
  revoked_at TEXT
);
```

Payment ledger rows are immutable in the MVP. An order's accepted received amount is the exact sum of its allocated payment rows; no independent `paid_nano` counter or `seen_txs` table. Validate that allocation seller/account matches the order. Persist unmatched transfers with their reason; manual reallocation is deferred. Enforce `classification = 'allocated'` exactly when `order_code` is non-null. Telegram sync is marked pending atomically with order changes, then cleared only after successful delivery/edit; resume pending work after restart.

## State machine

```mermaid
stateDiagram-v2
    [*] --> pending: confirmed draft
    pending --> underpaid: accepted sum below requested
    pending --> paid: accepted sum reaches requested
    underpaid --> underpaid: further partial payment
    underpaid --> paid: accepted sum reaches requested
    pending --> expired: processing time reaches deadline
    underpaid --> expired: processing time reaches deadline
    pending --> cancelled: seller cancels selected code
    underpaid --> cancelled: seller cancels selected code
    paid --> [*]
    expired --> [*]
    cancelled --> [*]
```

At processing time >= `expires_at`, expire before allocating. Serialize allocation, expiry and cancellation in SQLite transactions. Terminal states never reopen; accepted partial funds remain recorded after expiry/cancellation. Overpayment on the settling transfer is accepted and shown separately. Further transfers after settlement are unallocated `after_paid` problems.

Run expiry periodically and before serving order pages/snapshots or allocating/cancelling, including when no payments arrive. Snapshot `terminal_at` is derived from `paid_at`, `cancelled_at`, or `expires_at` according to status. It is not an additional mutable timestamp.

**Conservative late-payment limitation:** eligibility uses backend processing time, not chain time. A transfer discovered after expiry is unallocated and flagged even if it landed onchain before the deadline. Outages and indexer delays can therefore leave a genuinely timely payment requiring attention. There is no automatic reopening, voice allocation or refund in the MVP.

## Daily sales

Use `Asia/Dubai` calendar days with UTC storage. Count orders whose first `paid_at` lies within that day's UTC boundaries; sum their requested `amount_nano`. Partial, expired, cancelled and unmatched payments contribute neither count nor sales total. Overpayment is separate from sales. This is a completed-sales metric, not wallet inflow.

## Runtime boundaries

No private wallet keys, custody or transfers from the backend. Only testnet configuration and the immutable configured receiver are accepted. All service credentials stay on the backend. Exact SDK, chain response and hosting capabilities remain verification tasks in [risks](13-risks-and-open-questions.md).
