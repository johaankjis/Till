-- Till schema version 3: audited initial provisioning boundary (additive).
-- Approved contract: docs/39-m6d-initial-provisioning-boundary-proposal.md §3-§5; handoff docs/40.
-- Applied by app/db.py on top of the unchanged v1 base (schema.sql) and v2 journal
-- (schema_v2_journal.sql), in the same BEGIN IMMEDIATE transaction as
-- PRAGMA user_version = 3, so an interrupted creation/migration leaves the previous
-- valid schema (v1 or v2) or the complete v3 schema.
--
-- Logical times are canonical decimal TEXT (no leading zeros). Every LT comparison
-- below is length-then-lexicographic over those strings:
--     a <= b  <=>  length(a) < length(b) OR (length(a) = length(b) AND a <= b)
-- (BINARY collation over ASCII digits). Nothing is compared through REAL or a
-- signed 64-bit cast. Non-canonical LT text is rejected for new ledger/journal rows.
--
-- Immutability: provisioning_boundary, pre_boundary_evidence,
-- legacy_unattested_boundary and boundary_schema_origin reject UPDATE and DELETE.
-- The existing checkpoints_no_reset / checkpoints_no_delete /
-- checkpoints_advance_requires_history_batch triggers are unchanged.

-- One row per v3 database: how the v3 layer came to exist. The v2
-- legacy_audit_boundary (to_schema_version = 2) keeps describing the journal layer;
-- this row records the v3 layer without editing that immutable v2 record.
CREATE TABLE boundary_schema_origin (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  origin TEXT NOT NULL CHECK (origin IN ('created_v3','migrated_v1','migrated_v2')),
  from_schema_version INTEGER NOT NULL CHECK (from_schema_version IN (0, 1, 2)),
  to_schema_version INTEGER NOT NULL CHECK (to_schema_version = 3),
  source_version TEXT NOT NULL CHECK (length(source_version) BETWEEN 1 AND 128),
  migrated_at TEXT NOT NULL
    CHECK (migrated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  unattested_count INTEGER NOT NULL CHECK (typeof(unattested_count) = 'integer' AND unattested_count >= 0),
  origin_digest TEXT NOT NULL CHECK (length(origin_digest) = 64 AND origin_digest NOT GLOB '*[^0-9a-f]*'),
  CHECK ((origin = 'created_v3') = (from_schema_version = 0)),
  CHECK ((origin = 'migrated_v1') = (from_schema_version = 1)),
  CHECK (origin <> 'created_v3' OR unattested_count = 0)
);

-- Disclosure for a checkpoint that existed before v3 (mock/Mac/legacy databases).
-- It is NOT a provisioning boundary: no evidence, no head attestation, nothing
-- fabricated. The journal guarantee starts after that checkpoint (docs/34 §7).
CREATE TABLE legacy_unattested_boundary (
  id INTEGER PRIMARY KEY,
  seller_id INTEGER NOT NULL UNIQUE REFERENCES sellers(id),
  network TEXT NOT NULL CHECK (network = 'testnet'),
  receiving_account TEXT NOT NULL,
  checkpoint_tx_hash TEXT,
  checkpoint_tx_lt TEXT,
  from_schema_version INTEGER NOT NULL CHECK (from_schema_version IN (1, 2)),
  legacy_boundary_digest TEXT NOT NULL
    CHECK (length(legacy_boundary_digest) = 64 AND legacy_boundary_digest NOT GLOB '*[^0-9a-f]*'),
  payment_count INTEGER NOT NULL CHECK (typeof(payment_count) = 'integer' AND payment_count >= 0),
  ledger_digest TEXT NOT NULL CHECK (length(ledger_digest) = 64 AND ledger_digest NOT GLOB '*[^0-9a-f]*'),
  source_version TEXT NOT NULL CHECK (length(source_version) BETWEEN 1 AND 128),
  migrated_at TEXT NOT NULL
    CHECK (migrated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  disclosure TEXT NOT NULL CHECK (length(disclosure) BETWEEN 1 AND 300),
  unattested_digest TEXT NOT NULL UNIQUE
    CHECK (length(unattested_digest) = 64 AND unattested_digest NOT GLOB '*[^0-9a-f]*'),
  CHECK ((checkpoint_tx_hash IS NULL) = (checkpoint_tx_lt IS NULL))
);

-- The one-time initial provisioning boundary of a seller/receiver.
CREATE TABLE provisioning_boundary (
  id INTEGER PRIMARY KEY,
  seller_id INTEGER NOT NULL UNIQUE REFERENCES sellers(id),
  network TEXT NOT NULL CHECK (network = 'testnet'),
  receiving_account TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL CHECK (kind IN ('captured_head','empty_account','simulation_empty')),
  head_tx_hash TEXT CHECK (head_tx_hash IS NULL OR (length(head_tx_hash) = 64 AND head_tx_hash NOT GLOB '*[^0-9a-f]*')),
  head_tx_lt TEXT CHECK (head_tx_lt IS NULL OR (length(head_tx_lt) BETWEEN 1 AND 20
                         AND head_tx_lt NOT GLOB '*[^0-9]*' AND (head_tx_lt = '0' OR head_tx_lt NOT GLOB '0*'))),
  predecessor_zero_verified INTEGER NOT NULL CHECK (predecessor_zero_verified IN (0, 1)),
  row_count INTEGER NOT NULL CHECK (typeof(row_count) = 'integer' AND row_count >= 0),
  manifest_json TEXT NOT NULL CHECK (length(manifest_json) BETWEEN 2 AND 4194304),
  manifest_sha256 TEXT NOT NULL CHECK (length(manifest_sha256) = 64 AND manifest_sha256 NOT GLOB '*[^0-9a-f]*'),
  disclosure_json TEXT NOT NULL CHECK (length(disclosure_json) BETWEEN 2 AND 4194304),
  positive_credit_rows INTEGER NOT NULL
    CHECK (typeof(positive_credit_rows) = 'integer' AND positive_credit_rows >= 0),
  positive_credit_nano TEXT NOT NULL
    CHECK (length(positive_credit_nano) BETWEEN 1 AND 40 AND positive_credit_nano NOT GLOB '*[^0-9]*'
           AND (positive_credit_nano = '0' OR positive_credit_nano NOT GLOB '0*')),
  provider TEXT CHECK (provider IS NULL OR length(provider) BETWEEN 1 AND 64),
  endpoint TEXT CHECK (endpoint IS NULL OR (length(endpoint) BETWEEN 1 AND 256 AND endpoint NOT GLOB '*[?#@]*')),
  captured_at TEXT
    CHECK (captured_at IS NULL OR captured_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  committed_at TEXT NOT NULL
    CHECK (committed_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  plan_digest TEXT CHECK (plan_digest IS NULL OR (length(plan_digest) = 64 AND plan_digest NOT GLOB '*[^0-9a-f]*')),
  boundary_version TEXT NOT NULL CHECK (boundary_version = 'till-provisioning-boundary.v1'),
  source_version TEXT NOT NULL CHECK (length(source_version) BETWEEN 1 AND 128),
  schema_version INTEGER NOT NULL CHECK (schema_version = 3),
  boundary_digest TEXT NOT NULL UNIQUE
    CHECK (length(boundary_digest) = 64 AND boundary_digest NOT GLOB '*[^0-9a-f]*'),
  CHECK ((head_tx_hash IS NULL) = (head_tx_lt IS NULL)),
  CHECK (positive_credit_rows <= row_count),
  CHECK (kind <> 'captured_head' OR (head_tx_hash IS NOT NULL AND row_count >= 1 AND predecessor_zero_verified = 1
                                     AND plan_digest IS NOT NULL AND provider IS NOT NULL
                                     AND endpoint IS NOT NULL AND captured_at IS NOT NULL)),
  CHECK (kind <> 'empty_account' OR (head_tx_hash IS NULL AND row_count = 0 AND predecessor_zero_verified = 1
                                     AND plan_digest IS NOT NULL AND provider IS NOT NULL
                                     AND endpoint IS NOT NULL AND captured_at IS NOT NULL)),
  CHECK (kind <> 'simulation_empty' OR (head_tx_hash IS NULL AND row_count = 0 AND predecessor_zero_verified = 0
                                        AND plan_digest IS NULL AND provider IS NULL AND endpoint IS NULL
                                        AND captured_at IS NULL)),
  CHECK (kind = 'captured_head' OR (positive_credit_rows = 0 AND positive_credit_nano = '0'))
);

-- Complete, immutable pre-boundary history (head back to the zero predecessor).
-- Deliberately separate from history_evidence: no assessment, disposition,
-- payment or allocation can ever reference it.
CREATE TABLE pre_boundary_evidence (
  id INTEGER PRIMARY KEY,
  boundary_id INTEGER NOT NULL REFERENCES provisioning_boundary(id),
  receiving_account TEXT NOT NULL,
  position INTEGER NOT NULL CHECK (typeof(position) = 'integer' AND position >= 0),
  tx_hash TEXT NOT NULL CHECK (length(tx_hash) = 64 AND tx_hash NOT GLOB '*[^0-9a-f]*'),
  tx_lt TEXT NOT NULL CHECK (length(tx_lt) BETWEEN 1 AND 20 AND tx_lt NOT GLOB '*[^0-9]*'
                             AND (tx_lt = '0' OR tx_lt NOT GLOB '0*')),
  prev_tx_hash TEXT NOT NULL CHECK (length(prev_tx_hash) = 64 AND prev_tx_hash NOT GLOB '*[^0-9a-f]*'),
  prev_tx_lt TEXT NOT NULL CHECK (length(prev_tx_lt) BETWEEN 1 AND 20 AND prev_tx_lt NOT GLOB '*[^0-9]*'
                                  AND (prev_tx_lt = '0' OR prev_tx_lt NOT GLOB '0*')),
  encoding_version TEXT NOT NULL CHECK (encoding_version = 'till-cjson.v1'),
  raw_json TEXT NOT NULL,
  raw_bytes INTEGER NOT NULL CHECK (typeof(raw_bytes) = 'integer' AND raw_bytes BETWEEN 2 AND 1048576),
  raw_sha256 TEXT NOT NULL CHECK (length(raw_sha256) = 64 AND raw_sha256 NOT GLOB '*[^0-9a-f]*'),
  CHECK (raw_bytes = length(CAST(raw_json AS BLOB))),
  UNIQUE (boundary_id, position),
  UNIQUE (receiving_account, tx_hash),
  UNIQUE (receiving_account, tx_lt)
);

-- ---------------------------------------------------------------------------
-- Immutability.
-- ---------------------------------------------------------------------------
CREATE TRIGGER boundary_schema_origin_no_update BEFORE UPDATE ON boundary_schema_origin
BEGIN SELECT RAISE(ABORT, 'v3 schema origin is immutable'); END;
CREATE TRIGGER boundary_schema_origin_no_delete BEFORE DELETE ON boundary_schema_origin
BEGIN SELECT RAISE(ABORT, 'v3 schema origin is immutable'); END;
CREATE TRIGGER legacy_unattested_boundary_no_update BEFORE UPDATE ON legacy_unattested_boundary
BEGIN SELECT RAISE(ABORT, 'legacy unattested boundary is immutable'); END;
CREATE TRIGGER legacy_unattested_boundary_no_delete BEFORE DELETE ON legacy_unattested_boundary
BEGIN SELECT RAISE(ABORT, 'legacy unattested boundary is immutable'); END;
CREATE TRIGGER provisioning_boundary_no_update BEFORE UPDATE ON provisioning_boundary
BEGIN SELECT RAISE(ABORT, 'provisioning boundary is immutable'); END;
CREATE TRIGGER provisioning_boundary_no_delete BEFORE DELETE ON provisioning_boundary
BEGIN SELECT RAISE(ABORT, 'provisioning boundary is immutable'); END;
CREATE TRIGGER pre_boundary_evidence_no_update BEFORE UPDATE ON pre_boundary_evidence
BEGIN SELECT RAISE(ABORT, 'pre-boundary evidence is immutable'); END;
CREATE TRIGGER pre_boundary_evidence_no_delete BEFORE DELETE ON pre_boundary_evidence
BEGIN SELECT RAISE(ABORT, 'pre-boundary evidence is immutable'); END;

-- Only one v3 layer record, written while the layer is being created.
CREATE TRIGGER legacy_unattested_boundary_only_at_migration BEFORE INSERT ON legacy_unattested_boundary
WHEN EXISTS (SELECT 1 FROM boundary_schema_origin)
  OR NEW.receiving_account IS NOT (SELECT wallet_address FROM sellers WHERE id = NEW.seller_id)
  OR NOT EXISTS (SELECT 1 FROM watcher_checkpoints c WHERE c.seller_id = NEW.seller_id
                 AND c.tx_hash IS NEW.checkpoint_tx_hash AND c.tx_lt IS NEW.checkpoint_tx_lt)
BEGIN SELECT RAISE(ABORT, 'legacy unattested boundary is recorded only by the v3 migration'); END;

-- ---------------------------------------------------------------------------
-- One-time boundary creation on a pristine database (per seller for the
-- evidence-free simulation_empty kind, which excludes no history at all).
-- ---------------------------------------------------------------------------
CREATE TRIGGER provisioning_boundary_pristine BEFORE INSERT ON provisioning_boundary
WHEN NEW.receiving_account IS NOT (SELECT wallet_address FROM sellers WHERE id = NEW.seller_id)
  OR NEW.network IS NOT (SELECT network FROM sellers WHERE id = NEW.seller_id)
  OR EXISTS (SELECT 1 FROM watcher_checkpoints WHERE seller_id = NEW.seller_id)
  OR EXISTS (SELECT 1 FROM orders WHERE seller_id = NEW.seller_id)
  OR EXISTS (SELECT 1 FROM payments WHERE seller_id = NEW.seller_id OR receiving_account = NEW.receiving_account)
  OR EXISTS (SELECT 1 FROM history_batches WHERE seller_id = NEW.seller_id)
  OR EXISTS (SELECT 1 FROM history_dispositions WHERE seller_id = NEW.seller_id)
  OR EXISTS (SELECT 1 FROM history_evidence WHERE seller_id = NEW.seller_id)
  OR EXISTS (SELECT 1 FROM history_window_observations WHERE seller_id = NEW.seller_id)
  OR EXISTS (SELECT 1 FROM legacy_unattested_boundary WHERE seller_id = NEW.seller_id)
  OR (NEW.kind <> 'simulation_empty' AND (
        EXISTS (SELECT 1 FROM watcher_checkpoints) OR EXISTS (SELECT 1 FROM orders)
     OR EXISTS (SELECT 1 FROM payments) OR EXISTS (SELECT 1 FROM history_batches)
     OR EXISTS (SELECT 1 FROM history_dispositions) OR EXISTS (SELECT 1 FROM history_evidence)
     OR EXISTS (SELECT 1 FROM legacy_unattested_boundary)
     OR EXISTS (SELECT 1 FROM sellers WHERE id <> NEW.seller_id)))
BEGIN SELECT RAISE(ABORT, 'provisioning boundary requires a pristine database'); END;

-- Evidence is appended only while its boundary is unsealed (no checkpoint yet),
-- strictly in position order, linked to its predecessor, never past the head.
CREATE TRIGGER pre_boundary_evidence_sequence BEFORE INSERT ON pre_boundary_evidence
WHEN NOT EXISTS (
  SELECT 1 FROM provisioning_boundary b
  WHERE b.id = NEW.boundary_id AND b.kind = 'captured_head' AND b.receiving_account = NEW.receiving_account
    AND NEW.position < b.row_count
    AND NOT EXISTS (SELECT 1 FROM watcher_checkpoints c WHERE c.seller_id = b.seller_id)
    AND NEW.position = (SELECT count(*) FROM pre_boundary_evidence e WHERE e.boundary_id = b.id)
    AND (length(NEW.tx_lt) < length(b.head_tx_lt)
         OR (length(NEW.tx_lt) = length(b.head_tx_lt) AND NEW.tx_lt <= b.head_tx_lt))
    AND (NEW.position > 0 OR (NEW.prev_tx_hash = '0000000000000000000000000000000000000000000000000000000000000000'
                              AND NEW.prev_tx_lt = '0'))
    AND (NEW.position = 0 OR EXISTS (
          SELECT 1 FROM pre_boundary_evidence p
          WHERE p.boundary_id = b.id AND p.position = NEW.position - 1
            AND p.tx_hash = NEW.prev_tx_hash AND p.tx_lt = NEW.prev_tx_lt
            AND (length(p.tx_lt) < length(NEW.tx_lt)
                 OR (length(p.tx_lt) = length(NEW.tx_lt) AND p.tx_lt < NEW.tx_lt))))
    AND (NEW.position <> b.row_count - 1 OR (NEW.tx_hash = b.head_tx_hash AND NEW.tx_lt = b.head_tx_lt)))
BEGIN SELECT RAISE(ABORT, 'pre-boundary evidence must extend its unsealed boundary in chain order'); END;

-- Every initial checkpoint requires the seller's matching, complete (sealed) boundary.
CREATE TRIGGER checkpoints_insert_requires_boundary BEFORE INSERT ON watcher_checkpoints
WHEN NOT EXISTS (
  SELECT 1 FROM provisioning_boundary b
  WHERE b.seller_id = NEW.seller_id AND b.head_tx_hash IS NEW.tx_hash AND b.head_tx_lt IS NEW.tx_lt
    AND (SELECT count(*) FROM pre_boundary_evidence e WHERE e.boundary_id = b.id) = b.row_count)
BEGIN SELECT RAISE(ABORT, 'checkpoint requires the matching complete provisioning boundary'); END;

-- ---------------------------------------------------------------------------
-- Canonical logical times for new ledger/journal identities.
-- ---------------------------------------------------------------------------
CREATE TRIGGER payments_canonical_lt BEFORE INSERT ON payments
WHEN length(NEW.tx_lt) > 1 AND substr(NEW.tx_lt, 1, 1) = '0'
BEGIN SELECT RAISE(ABORT, 'logical time must be a canonical decimal string'); END;
CREATE TRIGGER history_evidence_canonical_lt BEFORE INSERT ON history_evidence
WHEN NEW.tx_lt IS NOT NULL AND length(NEW.tx_lt) > 1 AND substr(NEW.tx_lt, 1, 1) = '0'
BEGIN SELECT RAISE(ABORT, 'logical time must be a canonical decimal string'); END;
CREATE TRIGGER history_dispositions_canonical_lt BEFORE INSERT ON history_dispositions
WHEN length(NEW.tx_lt) > 1 AND substr(NEW.tx_lt, 1, 1) = '0'
BEGIN SELECT RAISE(ABORT, 'logical time must be a canonical decimal string'); END;

-- ---------------------------------------------------------------------------
-- Pre-boundary history is excluded forever: no payment, journal evidence or
-- disposition at LT <= the boundary head, or for any pre-boundary identity.
-- ---------------------------------------------------------------------------
CREATE TRIGGER payments_not_pre_boundary BEFORE INSERT ON payments
WHEN EXISTS (
  SELECT 1 FROM provisioning_boundary b
  WHERE b.network = NEW.network AND b.receiving_account = NEW.receiving_account AND b.head_tx_lt IS NOT NULL
    AND (length(NEW.tx_lt) < length(b.head_tx_lt)
         OR (length(NEW.tx_lt) = length(b.head_tx_lt) AND NEW.tx_lt <= b.head_tx_lt)))
  OR EXISTS (
  SELECT 1 FROM pre_boundary_evidence e
  WHERE e.receiving_account = NEW.receiving_account AND (e.tx_hash = lower(NEW.tx_hash) OR e.tx_lt = NEW.tx_lt))
BEGIN SELECT RAISE(ABORT, 'pre-boundary history can never become a payment'); END;

CREATE TRIGGER history_evidence_not_pre_boundary BEFORE INSERT ON history_evidence
WHEN NEW.tx_lt IS NOT NULL AND (EXISTS (
  SELECT 1 FROM provisioning_boundary b
  WHERE b.network = NEW.network AND b.receiving_account = NEW.receiving_account AND b.head_tx_lt IS NOT NULL
    AND (length(NEW.tx_lt) < length(b.head_tx_lt)
         OR (length(NEW.tx_lt) = length(b.head_tx_lt) AND NEW.tx_lt <= b.head_tx_lt)))
  OR EXISTS (
  SELECT 1 FROM pre_boundary_evidence e
  WHERE e.receiving_account = NEW.receiving_account AND (e.tx_hash = lower(NEW.tx_hash) OR e.tx_lt = NEW.tx_lt)))
BEGIN SELECT RAISE(ABORT, 'pre-boundary history is never journal evidence'); END;

CREATE TRIGGER history_dispositions_not_pre_boundary BEFORE INSERT ON history_dispositions
WHEN EXISTS (
  SELECT 1 FROM provisioning_boundary b
  WHERE b.network = NEW.network AND b.receiving_account = NEW.receiving_account AND b.head_tx_lt IS NOT NULL
    AND (length(NEW.tx_lt) < length(b.head_tx_lt)
         OR (length(NEW.tx_lt) = length(b.head_tx_lt) AND NEW.tx_lt <= b.head_tx_lt)))
  OR EXISTS (
  SELECT 1 FROM pre_boundary_evidence e
  WHERE e.receiving_account = NEW.receiving_account AND (e.tx_hash = lower(NEW.tx_hash) OR e.tx_lt = NEW.tx_lt))
BEGIN SELECT RAISE(ABORT, 'pre-boundary history can never receive a disposition'); END;
