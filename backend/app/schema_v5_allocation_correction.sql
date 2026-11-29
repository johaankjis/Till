-- Till schema version 5: audited allocation correction of an existing late payment.
-- Contract: docs/43-late-payment-allocation-correction-proposal.md.
-- Applied by app/db.py on top of the unchanged v1 base, v2 journal, v3 boundary and v4
-- reconciliation layers, in the same BEGIN IMMEDIATE transaction as
-- PRAGMA user_version = 5, so an interrupted creation or migration leaves the previous
-- valid schema or the complete v5 schema.
--
-- What v5 changes, and nothing more:
--   * NEW immutable tables:
--       - allocation_correction_approvals: the owner's digest-bound approval (exact plan
--         digest, accountable operator, reason, scope, approval time and the explicitly
--         approved UTC execution deadline). One per payment, order and plan.
--       - allocation_corrections: one narrow allocation of an already recorded, immutable
--         'late' receipt to the order it references. Unique payment, order, disposition
--         and approval. It credits the full receipt once; no payment-ledger row is
--         written or changed, and the watcher checkpoint and boundary are untouched.
--       - allocation_correction_schema_origin: how this layer came to exist.
--   * The correction INSERT is inseparable from its settlement: an AFTER INSERT trigger
--     moves exactly that 'expired' order to 'paid' (paid_at = corrected_at) and sets the
--     existing Telegram outbox flag; if that is not exactly one coherent transition the
--     whole statement aborts, so no correction can exist without its settlement.
--   * Two guards are REPLACED by strictly narrower *_v5 variants (originals dropped by
--     name). Every case they refused is still refused, except one:
--       - orders_terminal_never_reopen_v5 = the v4 rule, plus 'expired' -> 'paid' only
--         when a correction for that order with corrected_at = the new paid_at exists and
--         the order has no allocated ledger credit;
--       - orders_paid_requires_ledger_v5 = the v1 rule, plus the same correction case.
--     The v4 automatic delayed-confirmation path is unchanged. Cancelled and paid orders
--     never change; nothing returns to an active status.
--   * No existing row is rewritten. No v1-v4 table is changed.
--
-- SQLite guards enforce accounting invariants within the application trust model;
-- canonical digest/evidence validation is performed by app/allocation_correction.py.
-- Database administrators able to change the schema are outside that model.

CREATE TABLE allocation_correction_schema_origin (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  origin TEXT NOT NULL CHECK (origin IN ('created_v5','migrated_v1','migrated_v2','migrated_v3','migrated_v4')),
  from_schema_version INTEGER NOT NULL CHECK (from_schema_version IN (0, 1, 2, 3, 4)),
  to_schema_version INTEGER NOT NULL CHECK (to_schema_version = 5),
  rule_version TEXT NOT NULL CHECK (rule_version = 'till-late-allocation-correction.v1'),
  source_version TEXT NOT NULL CHECK (length(source_version) BETWEEN 1 AND 128),
  migrated_at TEXT NOT NULL
    CHECK (migrated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  origin_digest TEXT NOT NULL CHECK (length(origin_digest) = 64 AND origin_digest NOT GLOB '*[^0-9a-f]*'),
  CHECK ((origin = 'created_v5') = (from_schema_version = 0)),
  CHECK ((origin = 'migrated_v1') = (from_schema_version = 1)),
  CHECK ((origin = 'migrated_v2') = (from_schema_version = 2)),
  CHECK ((origin = 'migrated_v3') = (from_schema_version = 3))
);

CREATE TRIGGER allocation_correction_schema_origin_no_update BEFORE UPDATE ON allocation_correction_schema_origin
BEGIN SELECT RAISE(ABORT, 'allocation correction schema origin is immutable'); END;

CREATE TRIGGER allocation_correction_schema_origin_no_delete BEFORE DELETE ON allocation_correction_schema_origin
BEGIN SELECT RAISE(ABORT, 'allocation correction schema origin is immutable'); END;

CREATE TABLE allocation_correction_approvals (
  id INTEGER PRIMARY KEY,
  approval_version TEXT NOT NULL CHECK (approval_version = 'till-late-allocation-approval.v1'),
  plan_digest TEXT NOT NULL UNIQUE CHECK (length(plan_digest) = 64 AND plan_digest NOT GLOB '*[^0-9a-f]*'),
  payment_id INTEGER NOT NULL UNIQUE REFERENCES payments(id),
  order_code TEXT NOT NULL UNIQUE REFERENCES orders(code),
  scope TEXT NOT NULL CHECK (length(scope) BETWEEN 1 AND 300),
  operator TEXT NOT NULL CHECK (length(operator) BETWEEN 1 AND 128),
  reason TEXT NOT NULL CHECK (length(reason) BETWEEN 8 AND 500),
  approved_at TEXT NOT NULL
    CHECK (approved_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  deadline_at TEXT NOT NULL
    CHECK (deadline_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  approval_digest TEXT NOT NULL UNIQUE
    CHECK (length(approval_digest) = 64 AND approval_digest NOT GLOB '*[^0-9a-f]*'),
  CHECK (deadline_at > approved_at)
);

CREATE TRIGGER allocation_correction_approvals_no_update BEFORE UPDATE ON allocation_correction_approvals
BEGIN SELECT RAISE(ABORT, 'allocation correction approvals are immutable'); END;

CREATE TRIGGER allocation_correction_approvals_no_delete BEFORE DELETE ON allocation_correction_approvals
BEGIN SELECT RAISE(ABORT, 'allocation correction approvals are immutable'); END;

-- An approval only names an existing late receipt and the order it references.
CREATE TRIGGER allocation_correction_approvals_insert_valid BEFORE INSERT ON allocation_correction_approvals
WHEN NOT EXISTS (
  SELECT 1 FROM payments p JOIN orders o ON o.code = NEW.order_code
  WHERE p.id = NEW.payment_id AND p.classification = 'late' AND p.order_code IS NULL
    AND p.referenced_code = NEW.order_code AND o.seller_id = p.seller_id)
BEGIN SELECT RAISE(ABORT, 'approval must name a late receipt and the order it references'); END;

CREATE TABLE allocation_corrections (
  id INTEGER PRIMARY KEY,
  network TEXT NOT NULL CHECK (network = 'testnet'),
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  receiving_account TEXT NOT NULL,
  payment_id INTEGER NOT NULL UNIQUE REFERENCES payments(id),
  tx_hash TEXT NOT NULL CHECK (length(tx_hash) = 64 AND tx_hash NOT GLOB '*[^0-9a-f]*'),
  tx_lt TEXT NOT NULL CHECK (length(tx_lt) BETWEEN 1 AND 20 AND tx_lt NOT GLOB '*[^0-9]*'
                             AND (tx_lt = '0' OR tx_lt NOT GLOB '0*')),
  order_code TEXT NOT NULL UNIQUE REFERENCES orders(code),
  disposition_id INTEGER NOT NULL UNIQUE REFERENCES history_dispositions(id),
  approval_id INTEGER NOT NULL UNIQUE REFERENCES allocation_correction_approvals(id),
  amount_nano INTEGER NOT NULL CHECK (typeof(amount_nano) = 'integer' AND amount_nano > 0),
  chain_time TEXT NOT NULL
    CHECK (chain_time GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  observed_at TEXT NOT NULL
    CHECK (observed_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  order_created_at TEXT NOT NULL,
  order_expires_at TEXT NOT NULL,
  approved_at TEXT NOT NULL,
  deadline_at TEXT NOT NULL,
  corrected_at TEXT NOT NULL
    CHECK (corrected_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  checkpoint_tx_hash TEXT NOT NULL CHECK (length(checkpoint_tx_hash) = 64 AND checkpoint_tx_hash NOT GLOB '*[^0-9a-f]*'),
  checkpoint_tx_lt TEXT NOT NULL CHECK (length(checkpoint_tx_lt) BETWEEN 1 AND 20 AND checkpoint_tx_lt NOT GLOB '*[^0-9]*'),
  boundary_digest TEXT NOT NULL CHECK (length(boundary_digest) = 64 AND boundary_digest NOT GLOB '*[^0-9a-f]*'),
  plan_digest TEXT NOT NULL UNIQUE CHECK (length(plan_digest) = 64 AND plan_digest NOT GLOB '*[^0-9a-f]*'),
  approval_digest TEXT NOT NULL UNIQUE CHECK (length(approval_digest) = 64 AND approval_digest NOT GLOB '*[^0-9a-f]*'),
  rule_version TEXT NOT NULL CHECK (rule_version = 'till-late-allocation-correction.v1'),
  observation_grace_seconds INTEGER NOT NULL
    CHECK (typeof(observation_grace_seconds) = 'integer' AND observation_grace_seconds = 86400),
  correction_digest TEXT NOT NULL UNIQUE
    CHECK (length(correction_digest) = 64 AND correction_digest NOT GLOB '*[^0-9a-f]*'),
  UNIQUE (network, receiving_account, tx_hash),
  UNIQUE (network, receiving_account, tx_lt),
  CHECK (order_created_at <= chain_time AND chain_time < order_expires_at AND order_expires_at <= observed_at),
  CHECK (corrected_at >= observed_at AND corrected_at >= approved_at AND corrected_at <= deadline_at),
  CHECK (deadline_at > approved_at)
);

CREATE TRIGGER allocation_corrections_no_update BEFORE UPDATE ON allocation_corrections
BEGIN SELECT RAISE(ABORT, 'allocation corrections are immutable'); END;

CREATE TRIGGER allocation_corrections_no_delete BEFORE DELETE ON allocation_corrections
BEGIN SELECT RAISE(ABORT, 'allocation corrections are immutable'); END;

-- Narrow relational guard: the exact unallocated late receipt, the exact expired order with
-- zero credit and no competing receipt, the receipt's committed payment disposition with
-- genuine evidence and an eligible assessment, the matching approval, the recorded
-- observation within 24 h of expiry, and an identity after the provisioning boundary and at
-- or before the current checkpoint.
CREATE TRIGGER allocation_corrections_insert_valid BEFORE INSERT ON allocation_corrections
WHEN NOT EXISTS (
  SELECT 1 FROM payments p
  JOIN orders o ON o.code = NEW.order_code
  JOIN sellers s ON s.id = NEW.seller_id
  JOIN history_dispositions d ON d.id = NEW.disposition_id
  JOIN history_evidence e ON e.id = d.evidence_id
  JOIN history_assessments a ON a.id = d.assessment_id
  JOIN history_profile_approvals pa ON pa.id = d.profile_approval_id AND pa.id = a.profile_approval_id
  JOIN history_batches b ON b.id = d.batch_id
  JOIN allocation_correction_approvals ap ON ap.id = NEW.approval_id
  JOIN watcher_checkpoints c ON c.seller_id = NEW.seller_id
  JOIN provisioning_boundary pb ON pb.seller_id = NEW.seller_id
  WHERE p.id = NEW.payment_id AND p.classification = 'late' AND p.order_code IS NULL
    AND p.referenced_code = NEW.order_code AND p.network = NEW.network AND p.seller_id = NEW.seller_id
    AND p.receiving_account = NEW.receiving_account AND p.tx_hash = NEW.tx_hash AND p.tx_lt = NEW.tx_lt
    AND p.amount_nano = NEW.amount_nano AND p.chain_time = NEW.chain_time AND p.observed_at = NEW.observed_at
    AND s.network = NEW.network AND s.wallet_address = NEW.receiving_account
    AND o.seller_id = NEW.seller_id AND o.status = 'expired' AND o.paid_at IS NULL AND o.cancelled_at IS NULL
    AND o.amount_nano = NEW.amount_nano AND o.created_at = NEW.order_created_at
    AND o.expires_at = NEW.order_expires_at
    AND d.kind = 'payment_recorded' AND d.payment_id = NEW.payment_id AND d.seller_id = NEW.seller_id
    AND d.network = NEW.network AND d.receiving_account = NEW.receiving_account
    AND d.tx_hash = NEW.tx_hash AND d.tx_lt = NEW.tx_lt AND d.incoming_value_nano = CAST(NEW.amount_nano AS TEXT)
    AND e.simulated = 0 AND e.tx_hash = NEW.tx_hash AND e.tx_lt = NEW.tx_lt AND e.seller_id = NEW.seller_id
    AND e.network = d.network AND e.receiving_account = d.receiving_account
    AND e.prev_tx_hash = d.prev_tx_hash AND e.prev_tx_lt = d.prev_tx_lt
    AND a.evidence_id = e.id AND a.verdict = 'eligible' AND a.disposition_kind = 'payment_recorded'
    AND a.incoming_value_nano = d.incoming_value_nano
    AND pa.synthetic = 0 AND pa.disposition_kind = 'payment_recorded'
    AND b.seller_id = NEW.seller_id AND d.batch_position < b.member_count
    AND (SELECT count(*) FROM history_dispositions x WHERE x.batch_id = b.id) = b.member_count
    AND ap.payment_id = NEW.payment_id AND ap.order_code = NEW.order_code AND ap.plan_digest = NEW.plan_digest
    AND ap.approval_digest = NEW.approval_digest AND ap.approved_at = NEW.approved_at
    AND ap.deadline_at = NEW.deadline_at
    AND c.tx_hash = NEW.checkpoint_tx_hash AND c.tx_lt = NEW.checkpoint_tx_lt
    AND (length(NEW.tx_lt) < length(c.tx_lt) OR (length(NEW.tx_lt) = length(c.tx_lt) AND NEW.tx_lt <= c.tx_lt))
    AND pb.boundary_digest = NEW.boundary_digest AND pb.kind IN ('captured_head','empty_account')
    AND (pb.head_tx_lt IS NULL OR length(NEW.tx_lt) > length(pb.head_tx_lt)
         OR (length(NEW.tx_lt) = length(pb.head_tx_lt) AND NEW.tx_lt > pb.head_tx_lt)))
  OR NEW.observed_at > strftime('%Y-%m-%dT%H:%M:%SZ', NEW.order_expires_at, '+' || NEW.observation_grace_seconds || ' seconds')
  OR strftime('%Y-%m-%dT%H:%M:%SZ', NEW.order_expires_at, '+' || NEW.observation_grace_seconds || ' seconds') IS NULL
  OR EXISTS (SELECT 1 FROM payments q WHERE q.order_code = NEW.order_code)
  OR EXISTS (SELECT 1 FROM legacy_unattested_boundary l WHERE l.seller_id = NEW.seller_id)
  OR EXISTS (SELECT 1 FROM payments q WHERE q.referenced_code = NEW.order_code AND q.id <> NEW.payment_id)
  OR EXISTS (SELECT 1 FROM delayed_confirmations dc WHERE dc.order_code = NEW.order_code
             OR (dc.network = NEW.network AND dc.receiving_account = NEW.receiving_account
                 AND (dc.tx_hash = NEW.tx_hash OR dc.tx_lt = NEW.tx_lt)))
  OR EXISTS (SELECT 1 FROM pre_boundary_evidence pe WHERE pe.receiving_account = NEW.receiving_account
             AND (pe.tx_hash = NEW.tx_hash OR pe.tx_lt = NEW.tx_lt))
BEGIN SELECT RAISE(ABORT, 'allocation correction does not match an eligible late receipt, order and approval'); END;

-- Inseparable settlement: exactly this expired order becomes paid at corrected_at, with the
-- existing Telegram outbox flag set; anything else aborts the correction INSERT itself.
CREATE TRIGGER allocation_corrections_settle AFTER INSERT ON allocation_corrections
BEGIN
  UPDATE orders SET status = 'paid', paid_at = NEW.corrected_at, telegram_sync_pending = 1
  WHERE code = NEW.order_code AND seller_id = NEW.seller_id AND status = 'expired'
    AND paid_at IS NULL AND cancelled_at IS NULL;
  SELECT RAISE(ABORT, 'allocation correction must settle exactly one expired order')
  WHERE changes() <> 1 OR NOT EXISTS (
    SELECT 1 FROM orders WHERE code = NEW.order_code AND status = 'paid' AND paid_at = NEW.corrected_at
      AND cancelled_at IS NULL AND telegram_sync_pending = 1);
END;

-- Replaces orders_paid_requires_ledger (v1): identical, plus the matching correction.
DROP TRIGGER orders_paid_requires_ledger;
CREATE TRIGGER orders_paid_requires_ledger_v5 BEFORE UPDATE OF status ON orders
WHEN NEW.status = 'paid' AND OLD.status IS NOT 'paid' AND NOT EXISTS (
  SELECT 1 FROM payments last
  WHERE last.id = (SELECT MAX(id) FROM payments WHERE order_code = NEW.code)
    AND last.amount_nano >= NEW.amount_nano - COALESCE(
      (SELECT SUM(amount_nano) FROM payments WHERE order_code = NEW.code AND id < last.id), 0))
  AND NOT EXISTS (
  SELECT 1 FROM allocation_corrections k
  WHERE k.order_code = NEW.code AND k.amount_nano = NEW.amount_nano AND k.corrected_at = NEW.paid_at
    AND OLD.status = 'expired' AND NOT EXISTS (SELECT 1 FROM payments WHERE order_code = NEW.code))
BEGIN SELECT RAISE(ABORT, 'paid requires allocated ledger sum'); END;

-- Replaces orders_terminal_never_reopen_v4: identical, plus the single correction transition.
DROP TRIGGER orders_terminal_never_reopen_v4;
CREATE TRIGGER orders_terminal_never_reopen_v5 BEFORE UPDATE ON orders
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
  AND NOT (OLD.status = 'expired' AND NEW.status = 'paid' AND OLD.paid_at IS NULL
           AND NEW.cancelled_at IS NULL AND OLD.cancelled_at IS NULL AND NEW.paid_at IS NOT NULL
           AND EXISTS (SELECT 1 FROM allocation_corrections k
                       WHERE k.order_code = NEW.code AND k.corrected_at = NEW.paid_at
                         AND k.amount_nano = NEW.amount_nano)
           AND NOT EXISTS (SELECT 1 FROM payments WHERE order_code = NEW.code)
           AND NOT EXISTS (SELECT 1 FROM delayed_confirmations WHERE order_code = NEW.code))
BEGIN SELECT RAISE(ABORT, 'terminal orders never reopen'); END;
