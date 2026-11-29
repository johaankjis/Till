-- Till Milestone 2 SQLite schema (schema version 1).
-- Approved contract: docs/02-architecture.md "SQLite schema contract".
-- Owner: engine worker (backend/app/db.py, orders.py, schema.sql).
--
-- Additions beyond the approved column list are integrity constraints only:
--   * canonical UTC timestamp format 'YYYY-MM-DDTHH:MM:SSZ' (lexicographically ordered);
--   * typeof()=integer checks so REAL/TEXT never masquerade as nano amounts or IDs;
--   * permanent order-code alphabet/shape check;
--   * immutable payment ledger, order-code registry, seller receiver and checkpoint
--     boundary enforced by triggers (not only by application code);
--   * lifecycle triggers: terminal orders never reopen, paid/underpaid states must agree
--     with the exact allocated ledger sum, allocations only to active orders of the
--     same seller/receiving account;
--   * UNIQUE (network, receiving_account, tx_lt) as an additional identity guard;
--   * partial UNIQUE index on current customer usernames (unambiguous @username).

CREATE TABLE sellers (
  id INTEGER PRIMARY KEY CHECK (typeof(id) = 'integer' AND id > 0),
  display_name TEXT NOT NULL CHECK (length(trim(display_name)) BETWEEN 1 AND 64),
  network TEXT NOT NULL CHECK (network = 'testnet'),
  wallet_address TEXT NOT NULL UNIQUE  -- canonical raw workchain:hex receiving account; immutable
    CHECK (wallet_address GLOB '0:*' OR wallet_address GLOB '-1:*'),
  created_at TEXT NOT NULL
    CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')
);

CREATE TABLE customers (
  telegram_id INTEGER PRIMARY KEY CHECK (typeof(telegram_id) = 'integer' AND telegram_id > 0),
  username TEXT CHECK (username IS NULL OR (username = lower(username) AND length(username) BETWEEN 1 AND 32
                                            AND username NOT GLOB '*[^a-z0-9_]*')),
  chat_id INTEGER NOT NULL CHECK (typeof(chat_id) = 'integer' AND chat_id <> 0),
  first_seen_at TEXT NOT NULL
    CHECK (first_seen_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')
);
CREATE UNIQUE INDEX customers_current_username ON customers(username) WHERE username IS NOT NULL;

CREATE TABLE seller_customers (
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  customer_id INTEGER NOT NULL REFERENCES customers(telegram_id),
  joined_at TEXT NOT NULL
    CHECK (joined_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  PRIMARY KEY (seller_id, customer_id)
);

CREATE TABLE orders (
  code TEXT PRIMARY KEY               -- full TILL- + 12 random characters; never reused
    CHECK (length(code) = 17 AND code GLOB
      'TILL-[2-9A-HJKMNP-Z][2-9A-HJKMNP-Z][2-9A-HJKMNP-Z][2-9A-HJKMNP-Z][2-9A-HJKMNP-Z][2-9A-HJKMNP-Z][2-9A-HJKMNP-Z][2-9A-HJKMNP-Z][2-9A-HJKMNP-Z][2-9A-HJKMNP-Z][2-9A-HJKMNP-Z][2-9A-HJKMNP-Z]'),
  draft_id TEXT NOT NULL UNIQUE CHECK (length(draft_id) BETWEEN 1 AND 128),
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  customer_id INTEGER NOT NULL,
  customer_username TEXT NOT NULL CHECK (length(customer_username) BETWEEN 1 AND 32),
  amount_nano INTEGER NOT NULL CHECK (typeof(amount_nano) = 'integer' AND amount_nano > 0),
  status TEXT NOT NULL CHECK (status IN ('pending','underpaid','paid','expired','cancelled')),
  created_at TEXT NOT NULL
    CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  expires_at TEXT NOT NULL
    CHECK (expires_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  paid_at TEXT,
  cancelled_at TEXT,
  telegram_chat_id INTEGER CHECK (telegram_chat_id IS NULL OR typeof(telegram_chat_id) = 'integer'),
  telegram_message_id INTEGER CHECK (telegram_message_id IS NULL OR typeof(telegram_message_id) = 'integer'),
  telegram_sync_pending INTEGER NOT NULL DEFAULT 1 CHECK (telegram_sync_pending IN (0,1)),
  telegram_error TEXT,
  CHECK (expires_at > created_at),
  CHECK ((status = 'paid') = (paid_at IS NOT NULL)),
  CHECK ((status = 'cancelled') = (cancelled_at IS NOT NULL)),
  FOREIGN KEY (seller_id, customer_id) REFERENCES seller_customers(seller_id, customer_id)
);
CREATE INDEX orders_seller_status ON orders(seller_id, status);
CREATE INDEX orders_sync_pending ON orders(seller_id, telegram_sync_pending);

CREATE TABLE payments (
  id INTEGER PRIMARY KEY,
  network TEXT NOT NULL CHECK (network = 'testnet'),
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  receiving_account TEXT NOT NULL,
  tx_hash TEXT NOT NULL CHECK (length(tx_hash) BETWEEN 1 AND 128),
  tx_lt TEXT NOT NULL CHECK (length(tx_lt) BETWEEN 1 AND 20 AND tx_lt NOT GLOB '*[^0-9]*'),
  chain_time TEXT NOT NULL
    CHECK (chain_time GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  observed_at TEXT NOT NULL
    CHECK (observed_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  amount_nano INTEGER NOT NULL CHECK (typeof(amount_nano) = 'integer' AND amount_nano > 0),
  comment TEXT,
  order_code TEXT REFERENCES orders(code),
  referenced_code TEXT,
  classification TEXT NOT NULL CHECK (classification IN
    ('allocated','unknown_code','invalid_comment','predates_order','late','after_paid')),
  UNIQUE (network, receiving_account, tx_hash),
  UNIQUE (network, receiving_account, tx_lt),
  CHECK ((classification = 'allocated') = (order_code IS NOT NULL)),
  CHECK (order_code IS NULL OR referenced_code = order_code),
  CHECK ((classification = 'invalid_comment') = (referenced_code IS NULL))
);
CREATE INDEX payments_order ON payments(order_code) WHERE order_code IS NOT NULL;
CREATE INDEX payments_seller_observed ON payments(seller_id, observed_at);

CREATE TABLE watcher_checkpoints (
  seller_id INTEGER PRIMARY KEY REFERENCES sellers(id),
  tx_hash TEXT CHECK (tx_hash IS NULL OR length(tx_hash) BETWEEN 1 AND 128),
  tx_lt TEXT CHECK (tx_lt IS NULL OR (length(tx_lt) BETWEEN 1 AND 20 AND tx_lt NOT GLOB '*[^0-9]*')),
  updated_at TEXT NOT NULL,
  CHECK ((tx_hash IS NULL) = (tx_lt IS NULL))
);

-- Manager-owned auth uses these tables via OrderEngine.transaction(); the engine
-- does not implement pairing or sessions.
CREATE TABLE pairing_codes (
  code_hash TEXT PRIMARY KEY,
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  expires_at TEXT NOT NULL,
  failed_attempts INTEGER NOT NULL DEFAULT 0 CHECK (typeof(failed_attempts) = 'integer' AND failed_attempts >= 0),
  consumed_at TEXT
);

CREATE TABLE sessions (
  token_hash TEXT PRIMARY KEY,
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  expires_at TEXT NOT NULL,
  revoked_at TEXT
);

-- ---------------------------------------------------------------------------
-- Immutability: sellers' receiver, customers/membership registry, order codes.
-- ---------------------------------------------------------------------------
CREATE TRIGGER sellers_no_delete BEFORE DELETE ON sellers
BEGIN SELECT RAISE(ABORT, 'sellers are permanent'); END;

CREATE TRIGGER sellers_receiver_immutable BEFORE UPDATE ON sellers
WHEN NEW.id IS NOT OLD.id OR NEW.wallet_address IS NOT OLD.wallet_address
  OR NEW.network IS NOT OLD.network OR NEW.created_at IS NOT OLD.created_at
BEGIN SELECT RAISE(ABORT, 'seller receiver is immutable'); END;

CREATE TRIGGER customers_no_delete BEFORE DELETE ON customers
BEGIN SELECT RAISE(ABORT, 'customers are permanent'); END;

CREATE TRIGGER customers_identity_immutable BEFORE UPDATE ON customers
WHEN NEW.telegram_id IS NOT OLD.telegram_id OR NEW.first_seen_at IS NOT OLD.first_seen_at
BEGIN SELECT RAISE(ABORT, 'customer identity is immutable'); END;

CREATE TRIGGER seller_customers_no_delete BEFORE DELETE ON seller_customers
BEGIN SELECT RAISE(ABORT, 'membership is permanent'); END;

CREATE TRIGGER seller_customers_no_update BEFORE UPDATE ON seller_customers
BEGIN SELECT RAISE(ABORT, 'membership is immutable'); END;

CREATE TRIGGER orders_no_delete BEFORE DELETE ON orders
BEGIN SELECT RAISE(ABORT, 'order codes are permanent'); END;

CREATE TRIGGER orders_insert_pending BEFORE INSERT ON orders
WHEN NEW.status IS NOT 'pending' OR NEW.paid_at IS NOT NULL OR NEW.cancelled_at IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'orders start pending'); END;

CREATE TRIGGER orders_identity_immutable BEFORE UPDATE ON orders
WHEN NEW.code IS NOT OLD.code OR NEW.draft_id IS NOT OLD.draft_id OR NEW.seller_id IS NOT OLD.seller_id
  OR NEW.customer_id IS NOT OLD.customer_id OR NEW.customer_username IS NOT OLD.customer_username
  OR NEW.amount_nano IS NOT OLD.amount_nano OR NEW.created_at IS NOT OLD.created_at
  OR NEW.expires_at IS NOT OLD.expires_at
BEGIN SELECT RAISE(ABORT, 'order terms are immutable'); END;

CREATE TRIGGER orders_terminal_never_reopen BEFORE UPDATE ON orders
WHEN OLD.status IN ('paid','expired','cancelled')
  AND (NEW.status IS NOT OLD.status OR NEW.paid_at IS NOT OLD.paid_at OR NEW.cancelled_at IS NOT OLD.cancelled_at)
BEGIN SELECT RAISE(ABORT, 'terminal orders never reopen'); END;

CREATE TRIGGER orders_no_return_to_pending BEFORE UPDATE OF status ON orders
WHEN OLD.status = 'underpaid' AND NEW.status = 'pending'
BEGIN SELECT RAISE(ABORT, 'underpaid orders cannot return to pending'); END;

-- Paid/underpaid must agree with the exact allocated ledger sum (no independent counter).
-- Allocations only reach active orders, so every allocation before the settling one sums
-- below amount_nano (< 2^63). Comparing the settling payment with the remainder before it
-- avoids a SUM over the settling transfer, which could exceed signed 64-bit range.
CREATE TRIGGER orders_paid_requires_ledger BEFORE UPDATE OF status ON orders
WHEN NEW.status = 'paid' AND OLD.status IS NOT 'paid' AND NOT EXISTS (
  SELECT 1 FROM payments last
  WHERE last.id = (SELECT MAX(id) FROM payments WHERE order_code = NEW.code)
    AND last.amount_nano >= NEW.amount_nano - COALESCE(
      (SELECT SUM(amount_nano) FROM payments WHERE order_code = NEW.code AND id < last.id), 0))
BEGIN SELECT RAISE(ABORT, 'paid requires allocated ledger sum'); END;

CREATE TRIGGER orders_underpaid_requires_ledger BEFORE UPDATE OF status ON orders
WHEN NEW.status = 'underpaid' AND OLD.status IS NOT 'underpaid'
  AND COALESCE((SELECT SUM(amount_nano) FROM payments WHERE order_code = NEW.code), 0)
      NOT BETWEEN 1 AND NEW.amount_nano - 1
BEGIN SELECT RAISE(ABORT, 'underpaid requires partial allocated ledger sum'); END;

-- ---------------------------------------------------------------------------
-- Immutable payment ledger.
-- ---------------------------------------------------------------------------
CREATE TRIGGER payments_no_update BEFORE UPDATE ON payments
BEGIN SELECT RAISE(ABORT, 'payment ledger is immutable'); END;

CREATE TRIGGER payments_no_delete BEFORE DELETE ON payments
BEGIN SELECT RAISE(ABORT, 'payment ledger is immutable'); END;

CREATE TRIGGER payments_receiver_matches_seller BEFORE INSERT ON payments
WHEN NEW.receiving_account IS NOT (SELECT wallet_address FROM sellers WHERE id = NEW.seller_id)
BEGIN SELECT RAISE(ABORT, 'payment receiver does not match seller'); END;

CREATE TRIGGER payments_allocation_eligible BEFORE INSERT ON payments
WHEN NEW.order_code IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM orders o
  WHERE o.code = NEW.order_code AND o.seller_id = NEW.seller_id
    AND o.status IN ('pending','underpaid') AND NEW.chain_time >= o.created_at)
BEGIN SELECT RAISE(ABORT, 'allocation requires an active order of this seller'); END;

-- ---------------------------------------------------------------------------
-- Watcher recovery boundary: never deleted, never replaced by an empty boundary.
-- ---------------------------------------------------------------------------
CREATE TRIGGER checkpoints_no_delete BEFORE DELETE ON watcher_checkpoints
BEGIN SELECT RAISE(ABORT, 'checkpoint boundary is permanent'); END;

CREATE TRIGGER checkpoints_no_reset BEFORE UPDATE ON watcher_checkpoints
WHEN NEW.seller_id IS NOT OLD.seller_id OR (OLD.tx_hash IS NOT NULL AND NEW.tx_hash IS NULL)
BEGIN SELECT RAISE(ABORT, 'checkpoint cannot be reset'); END;
