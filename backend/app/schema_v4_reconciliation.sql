-- Till schema version 4: chain-time timeliness with a bounded reconciliation grace (M6D-R2).
-- Contract: docs/42-milestone-6d-r2-history-head-verification.md §5-§6.
-- Applied by app/db.py on top of the unchanged v1 base (schema.sql), v2 journal
-- (schema_v2_journal.sql) and v3 boundary layer (schema_v3_boundary.sql), in the same
-- BEGIN IMMEDIATE transaction as PRAGMA user_version = 4, so an interrupted creation or
-- migration leaves the previous valid schema or the complete v4 schema.
--
-- What v4 changes, and nothing more:
--   * NEW immutable table delayed_confirmations: one row per verified on-chain payment
--     that was sent before its order expired (created_at <= chain_time < expires_at)
--     but first processed after expiry, within 86400 s of expires_at. The row is written
--     BEFORE the payment ledger row in the same engine transaction and records exactly
--     which payment, chain time, processing time and outcome it covers.
--   * Two v1 guards are REPLACED by strictly narrower *_v4 variants (the v1 originals
--     are dropped by name). Every case the v1 guard refused is still refused, except one:
--       - payments_allocation_eligible_v4 additionally admits an allocation to an
--         'expired' order only when a matching delayed_confirmations row exists
--         (same order, tx identity, amount, chain time and processing time) and the
--         chain time is before expires_at and the processing time is within the grace;
--       - orders_terminal_never_reopen_v4 additionally admits exactly one transition,
--         'expired' -> 'paid', only when a delayed_confirmations row with outcome 'paid'
--         for that order records the settling (latest) allocated payment and its
--         processing time equals the new paid_at.
--     Cancelled and paid orders are never changed; nothing ever returns to an active
--     status ('pending'/'underpaid'); no order is reopened for new charges.
--   * No existing row is rewritten. No v2/v3 table or trigger is changed.
--
-- Immutability: delayed_confirmations and reconciliation_schema_origin reject UPDATE
-- and DELETE.

-- One row per v4 database: how the v4 layer came to exist (like boundary_schema_origin).
CREATE TABLE reconciliation_schema_origin (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  origin TEXT NOT NULL CHECK (origin IN ('created_v4','migrated_v1','migrated_v2','migrated_v3')),
  from_schema_version INTEGER NOT NULL CHECK (from_schema_version IN (0, 1, 2, 3)),
  to_schema_version INTEGER NOT NULL CHECK (to_schema_version = 4),
  rule_version TEXT NOT NULL CHECK (rule_version = 'till-chain-time-grace.v1'),
  grace_seconds INTEGER NOT NULL CHECK (typeof(grace_seconds) = 'integer' AND grace_seconds = 86400),
  source_version TEXT NOT NULL CHECK (length(source_version) BETWEEN 1 AND 128),
  migrated_at TEXT NOT NULL
    CHECK (migrated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  origin_digest TEXT NOT NULL CHECK (length(origin_digest) = 64 AND origin_digest NOT GLOB '*[^0-9a-f]*'),
  CHECK ((origin = 'created_v4') = (from_schema_version = 0)),
  CHECK ((origin = 'migrated_v1') = (from_schema_version = 1)),
  CHECK ((origin = 'migrated_v2') = (from_schema_version = 2))
);

CREATE TRIGGER reconciliation_schema_origin_no_update BEFORE UPDATE ON reconciliation_schema_origin
BEGIN SELECT RAISE(ABORT, 'reconciliation schema origin is immutable'); END;

CREATE TRIGGER reconciliation_schema_origin_no_delete BEFORE DELETE ON reconciliation_schema_origin
BEGIN SELECT RAISE(ABORT, 'reconciliation schema origin is immutable'); END;

-- A verified payment sent on chain before its order expired but first processed after
-- expiry (delayed provider indexing). Written before the payment row it describes.
CREATE TABLE delayed_confirmations (
  id INTEGER PRIMARY KEY,
  network TEXT NOT NULL CHECK (network = 'testnet'),
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  receiving_account TEXT NOT NULL,
  order_code TEXT NOT NULL REFERENCES orders(code),
  tx_hash TEXT NOT NULL CHECK (length(tx_hash) BETWEEN 1 AND 128),
  tx_lt TEXT NOT NULL CHECK (length(tx_lt) BETWEEN 1 AND 20 AND tx_lt NOT GLOB '*[^0-9]*'),
  amount_nano INTEGER NOT NULL CHECK (typeof(amount_nano) = 'integer' AND amount_nano > 0),
  chain_time TEXT NOT NULL
    CHECK (chain_time GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  order_created_at TEXT NOT NULL,
  order_expires_at TEXT NOT NULL,
  processed_at TEXT NOT NULL
    CHECK (processed_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  received_before_nano TEXT NOT NULL
    CHECK (length(received_before_nano) BETWEEN 1 AND 20 AND received_before_nano NOT GLOB '*[^0-9]*'),
  outcome TEXT NOT NULL CHECK (outcome IN ('paid','partial')),
  rule_version TEXT NOT NULL CHECK (rule_version = 'till-chain-time-grace.v1'),
  grace_seconds INTEGER NOT NULL CHECK (typeof(grace_seconds) = 'integer' AND grace_seconds = 86400),
  UNIQUE (network, receiving_account, tx_hash),
  UNIQUE (network, receiving_account, tx_lt),
  CHECK (chain_time >= order_created_at AND chain_time < order_expires_at),
  CHECK (processed_at >= order_expires_at)
);
CREATE INDEX delayed_confirmations_order ON delayed_confirmations(order_code);

CREATE TRIGGER delayed_confirmations_no_update BEFORE UPDATE ON delayed_confirmations
BEGIN SELECT RAISE(ABORT, 'delayed confirmations are immutable'); END;

CREATE TRIGGER delayed_confirmations_no_delete BEFORE DELETE ON delayed_confirmations
BEGIN SELECT RAISE(ABORT, 'delayed confirmations are immutable'); END;

-- Only for an expired order of this seller/receiver, for a transaction not yet in the
-- ledger, with the order's exact terms, within the grace and with a consistent outcome.
CREATE TRIGGER delayed_confirmations_insert_valid BEFORE INSERT ON delayed_confirmations
WHEN NOT EXISTS (
  SELECT 1 FROM orders o JOIN sellers s ON s.id = o.seller_id
  WHERE o.code = NEW.order_code AND o.seller_id = NEW.seller_id AND o.status = 'expired'
    AND s.wallet_address = NEW.receiving_account AND s.network = NEW.network
    AND o.created_at = NEW.order_created_at AND o.expires_at = NEW.order_expires_at)
  OR NEW.processed_at > strftime('%Y-%m-%dT%H:%M:%SZ', NEW.order_expires_at, '+' || NEW.grace_seconds || ' seconds')
  OR strftime('%Y-%m-%dT%H:%M:%SZ', NEW.order_expires_at, '+' || NEW.grace_seconds || ' seconds') IS NULL
  OR EXISTS (SELECT 1 FROM payments p WHERE p.network = NEW.network AND p.receiving_account = NEW.receiving_account
             AND (p.tx_hash = NEW.tx_hash OR p.tx_lt = NEW.tx_lt))
  OR NEW.received_before_nano IS NOT (SELECT CAST(COALESCE(SUM(amount_nano), 0) AS TEXT) FROM payments
                                      WHERE order_code = NEW.order_code)
  OR (NEW.outcome = 'paid') IS NOT (NEW.amount_nano >= (SELECT amount_nano FROM orders WHERE code = NEW.order_code)
                                    - CAST(NEW.received_before_nano AS INTEGER))
BEGIN SELECT RAISE(ABORT, 'delayed confirmation does not match an expired order within the grace'); END;

-- Replaces the v1 payments_allocation_eligible (dropped below): identical for active
-- orders; an expired order is eligible only through a matching delayed confirmation.
DROP TRIGGER payments_allocation_eligible;
CREATE TRIGGER payments_allocation_eligible_v4 BEFORE INSERT ON payments
WHEN NEW.order_code IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM orders o
  WHERE o.code = NEW.order_code AND o.seller_id = NEW.seller_id
    AND o.status IN ('pending','underpaid') AND NEW.chain_time >= o.created_at)
  AND NOT EXISTS (
  SELECT 1 FROM orders o JOIN delayed_confirmations d ON d.order_code = o.code
  WHERE o.code = NEW.order_code AND o.seller_id = NEW.seller_id AND o.status = 'expired'
    AND d.seller_id = NEW.seller_id AND d.network = NEW.network AND d.receiving_account = NEW.receiving_account
    AND d.tx_hash = NEW.tx_hash AND d.tx_lt = NEW.tx_lt AND d.amount_nano = NEW.amount_nano
    AND d.chain_time = NEW.chain_time AND d.processed_at = NEW.observed_at
    AND NEW.chain_time >= o.created_at AND NEW.chain_time < o.expires_at
    AND NEW.observed_at >= o.expires_at
    AND NEW.observed_at <= strftime('%Y-%m-%dT%H:%M:%SZ', o.expires_at, '+' || d.grace_seconds || ' seconds'))
BEGIN SELECT RAISE(ABORT, 'allocation requires an active order of this seller'); END;

-- Replaces the v1 orders_terminal_never_reopen (dropped below): identical, except the
-- single delayed-confirmation transition 'expired' -> 'paid' described above.
DROP TRIGGER orders_terminal_never_reopen;
CREATE TRIGGER orders_terminal_never_reopen_v4 BEFORE UPDATE ON orders
WHEN OLD.status IN ('paid','expired','cancelled')
  AND (NEW.status IS NOT OLD.status OR NEW.paid_at IS NOT OLD.paid_at OR NEW.cancelled_at IS NOT OLD.cancelled_at)
  AND NOT (OLD.status = 'expired' AND NEW.status = 'paid' AND OLD.paid_at IS NULL
           AND NEW.cancelled_at IS NULL AND OLD.cancelled_at IS NULL AND NEW.paid_at IS NOT NULL
           AND EXISTS (
             SELECT 1 FROM delayed_confirmations d JOIN payments p
               ON p.network = d.network AND p.receiving_account = d.receiving_account
              AND p.tx_hash = d.tx_hash AND p.tx_lt = d.tx_lt
             WHERE d.order_code = NEW.code AND d.outcome = 'paid' AND d.processed_at = NEW.paid_at
               AND p.order_code = NEW.code AND p.classification = 'allocated'
               AND p.id = (SELECT MAX(id) FROM payments WHERE order_code = NEW.code)))
BEGIN SELECT RAISE(ABORT, 'terminal orders never reopen'); END;
