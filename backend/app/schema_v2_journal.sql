-- Till schema version 2: append-only audited receiving-account history journal.
-- Approved contract: docs/34-f1-recovery-contract-proposal.md; handoff docs/35.
-- Applied by app/db.py on top of the unchanged version-1 schema (schema.sql), in the
-- same BEGIN IMMEDIATE transaction as PRAGMA user_version = 2, so an interrupted
-- migration leaves either the complete v1 or the complete v2 schema.
--
-- Every journal table is append-only (UPDATE/DELETE abort). Money/logical times are
-- exact decimal TEXT; hashes are lowercase SHA-256/TON hex. Cross-table triggers make
-- a payment disposition reference exactly one matching ledger row, keep non-credit
-- dispositions and payments mutually exclusive per identity, and make every change of
-- the watcher checkpoint require a fully populated committed history batch whose
-- expected boundary is the old checkpoint and whose head is the new checkpoint.

CREATE TABLE till_schema_meta (
  key TEXT PRIMARY KEY CHECK (length(key) BETWEEN 1 AND 64),
  value TEXT NOT NULL CHECK (length(value) BETWEEN 1 AND 256)
);

CREATE TABLE legacy_audit_boundary (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  origin TEXT NOT NULL CHECK (origin IN ('migrated_v1','created_v2')),
  from_schema_version INTEGER NOT NULL CHECK (from_schema_version IN (0, 1)),
  to_schema_version INTEGER NOT NULL CHECK (to_schema_version = 2),
  source_version TEXT NOT NULL CHECK (length(source_version) BETWEEN 1 AND 128),
  migrated_at TEXT NOT NULL
    CHECK (migrated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  checkpoints_json TEXT NOT NULL,
  payment_count INTEGER NOT NULL CHECK (typeof(payment_count) = 'integer' AND payment_count >= 0),
  ledger_digest TEXT NOT NULL CHECK (length(ledger_digest) = 64 AND ledger_digest NOT GLOB '*[^0-9a-f]*'),
  boundary_digest TEXT NOT NULL CHECK (length(boundary_digest) = 64 AND boundary_digest NOT GLOB '*[^0-9a-f]*')
);

CREATE TABLE history_profile_approvals (
  id INTEGER PRIMARY KEY,
  profile_id TEXT NOT NULL CHECK (length(profile_id) BETWEEN 1 AND 64),
  profile_version INTEGER NOT NULL CHECK (typeof(profile_version) = 'integer' AND profile_version >= 1),
  disposition_kind TEXT NOT NULL CHECK (disposition_kind IN ('payment_recorded','verified_non_credit')),
  validator_version TEXT NOT NULL CHECK (length(validator_version) BETWEEN 1 AND 64),
  validator_digest TEXT NOT NULL CHECK (length(validator_digest) = 64 AND validator_digest NOT GLOB '*[^0-9a-f]*'),
  rule_text TEXT NOT NULL CHECK (length(rule_text) BETWEEN 1 AND 2000),
  reason_code TEXT NOT NULL CHECK (length(reason_code) BETWEEN 1 AND 64),
  fixture_refs_json TEXT NOT NULL CHECK (length(fixture_refs_json) <= 8192),
  approval_provenance TEXT NOT NULL CHECK (length(approval_provenance) BETWEEN 1 AND 500),
  synthetic INTEGER NOT NULL CHECK (synthetic IN (0, 1)),
  approval_digest TEXT NOT NULL UNIQUE
    CHECK (length(approval_digest) = 64 AND approval_digest NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL
    CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  UNIQUE (profile_id, profile_version),
  CHECK ((synthetic = 1) = (profile_id GLOB 'synthetic_test.*'))
);

CREATE TABLE history_evidence (
  id INTEGER PRIMARY KEY,
  network TEXT NOT NULL CHECK (network = 'testnet'),
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  receiving_account TEXT NOT NULL,
  provider TEXT NOT NULL CHECK (length(provider) BETWEEN 1 AND 64),
  endpoint TEXT NOT NULL CHECK (length(endpoint) BETWEEN 1 AND 256 AND endpoint NOT GLOB '*[?#@]*'),
  simulated INTEGER NOT NULL CHECK (simulated IN (0, 1)),
  first_fetched_at TEXT NOT NULL
    CHECK (first_fetched_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  tx_hash TEXT CHECK (tx_hash IS NULL OR (length(tx_hash) = 64 AND tx_hash NOT GLOB '*[^0-9a-f]*')),
  tx_lt TEXT CHECK (tx_lt IS NULL OR (length(tx_lt) BETWEEN 1 AND 20 AND tx_lt NOT GLOB '*[^0-9]*')),
  prev_tx_hash TEXT CHECK (prev_tx_hash IS NULL OR (length(prev_tx_hash) = 64 AND prev_tx_hash NOT GLOB '*[^0-9a-f]*')),
  prev_tx_lt TEXT CHECK (prev_tx_lt IS NULL OR (length(prev_tx_lt) BETWEEN 1 AND 20 AND prev_tx_lt NOT GLOB '*[^0-9]*')),
  encoding_version TEXT NOT NULL CHECK (encoding_version = 'till-cjson.v1'),
  raw_json TEXT NOT NULL,
  raw_bytes INTEGER NOT NULL CHECK (typeof(raw_bytes) = 'integer' AND raw_bytes BETWEEN 2 AND 1048576),
  raw_sha256 TEXT NOT NULL CHECK (length(raw_sha256) = 64 AND raw_sha256 NOT GLOB '*[^0-9a-f]*'),
  projection_version TEXT NOT NULL CHECK (projection_version = 'till-projection.v1'),
  projection_json TEXT NOT NULL,
  projection_sha256 TEXT NOT NULL CHECK (length(projection_sha256) = 64 AND projection_sha256 NOT GLOB '*[^0-9a-f]*'),
  adapter_version TEXT NOT NULL CHECK (length(adapter_version) BETWEEN 1 AND 64),
  evidence_digest TEXT NOT NULL UNIQUE
    CHECK (length(evidence_digest) = 64 AND evidence_digest NOT GLOB '*[^0-9a-f]*'),
  CHECK (raw_bytes = length(CAST(raw_json AS BLOB))),
  CHECK ((tx_hash IS NULL) = (tx_lt IS NULL)),
  CHECK ((prev_tx_hash IS NULL) = (prev_tx_lt IS NULL))
);
CREATE INDEX history_evidence_identity ON history_evidence(network, receiving_account, tx_hash);
CREATE INDEX history_evidence_lt ON history_evidence(network, receiving_account, tx_lt);

CREATE TABLE history_assessments (
  id INTEGER PRIMARY KEY,
  evidence_id INTEGER NOT NULL REFERENCES history_evidence(id),
  assessor_version TEXT NOT NULL CHECK (length(assessor_version) BETWEEN 1 AND 64),
  verdict TEXT NOT NULL CHECK (verdict IN ('blocked','eligible')),
  reason_code TEXT NOT NULL CHECK (length(reason_code) BETWEEN 1 AND 64),
  explanation TEXT NOT NULL CHECK (length(explanation) BETWEEN 1 AND 300),
  support_json TEXT NOT NULL CHECK (length(support_json) <= 65536),
  profile_approval_id INTEGER REFERENCES history_profile_approvals(id),
  disposition_kind TEXT CHECK (disposition_kind IS NULL OR disposition_kind IN ('payment_recorded','verified_non_credit')),
  incoming_value_nano TEXT
    CHECK (incoming_value_nano IS NULL OR (length(incoming_value_nano) BETWEEN 1 AND 19
           AND incoming_value_nano NOT GLOB '*[^0-9]*'
           AND (incoming_value_nano = '0' OR incoming_value_nano NOT GLOB '0*'))),
  assessment_digest TEXT NOT NULL UNIQUE
    CHECK (length(assessment_digest) = 64 AND assessment_digest NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL
    CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  CHECK ((verdict = 'eligible') = (profile_approval_id IS NOT NULL)),
  CHECK ((verdict = 'eligible') = (disposition_kind IS NOT NULL)),
  CHECK ((verdict = 'eligible') = (incoming_value_nano IS NOT NULL)),
  CHECK (disposition_kind IS NOT 'verified_non_credit' OR incoming_value_nano = '0'),
  CHECK (disposition_kind IS NOT 'payment_recorded' OR incoming_value_nano <> '0')
);
CREATE INDEX history_assessments_evidence ON history_assessments(evidence_id);

CREATE TABLE history_window_observations (
  id INTEGER PRIMARY KEY,
  network TEXT NOT NULL CHECK (network = 'testnet'),
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  receiving_account TEXT NOT NULL,
  expected_tx_hash TEXT,
  expected_tx_lt TEXT,
  reason_code TEXT NOT NULL CHECK (length(reason_code) BETWEEN 1 AND 64),
  explanation TEXT NOT NULL CHECK (length(explanation) BETWEEN 1 AND 300),
  manifest_json TEXT NOT NULL CHECK (length(manifest_json) <= 262144),
  manifest_sha256 TEXT NOT NULL CHECK (length(manifest_sha256) = 64 AND manifest_sha256 NOT GLOB '*[^0-9a-f]*'),
  observation_digest TEXT NOT NULL UNIQUE
    CHECK (length(observation_digest) = 64 AND observation_digest NOT GLOB '*[^0-9a-f]*'),
  first_observed_at TEXT NOT NULL
    CHECK (first_observed_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  CHECK ((expected_tx_hash IS NULL) = (expected_tx_lt IS NULL))
);

CREATE TABLE history_batches (
  id INTEGER PRIMARY KEY,
  network TEXT NOT NULL CHECK (network = 'testnet'),
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  receiving_account TEXT NOT NULL,
  expected_tx_hash TEXT,
  expected_tx_lt TEXT,
  head_tx_hash TEXT NOT NULL CHECK (length(head_tx_hash) = 64 AND head_tx_hash NOT GLOB '*[^0-9a-f]*'),
  head_tx_lt TEXT NOT NULL CHECK (length(head_tx_lt) BETWEEN 1 AND 20 AND head_tx_lt NOT GLOB '*[^0-9]*'),
  member_count INTEGER NOT NULL CHECK (typeof(member_count) = 'integer' AND member_count >= 1),
  aggregate_bytes INTEGER NOT NULL CHECK (typeof(aggregate_bytes) = 'integer' AND aggregate_bytes BETWEEN 2 AND 16777216),
  assessor_version TEXT NOT NULL CHECK (length(assessor_version) BETWEEN 1 AND 64),
  manifest_json TEXT NOT NULL,
  manifest_sha256 TEXT NOT NULL UNIQUE
    CHECK (length(manifest_sha256) = 64 AND manifest_sha256 NOT GLOB '*[^0-9a-f]*'),
  committed_at TEXT NOT NULL
    CHECK (committed_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  CHECK ((expected_tx_hash IS NULL) = (expected_tx_lt IS NULL))
);
CREATE INDEX history_batches_seller ON history_batches(seller_id, id);

CREATE TABLE history_dispositions (
  id INTEGER PRIMARY KEY,
  network TEXT NOT NULL CHECK (network = 'testnet'),
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  receiving_account TEXT NOT NULL,
  tx_hash TEXT NOT NULL CHECK (length(tx_hash) = 64 AND tx_hash NOT GLOB '*[^0-9a-f]*'),
  tx_lt TEXT NOT NULL CHECK (length(tx_lt) BETWEEN 1 AND 20 AND tx_lt NOT GLOB '*[^0-9]*'),
  prev_tx_hash TEXT NOT NULL,
  prev_tx_lt TEXT NOT NULL,
  evidence_id INTEGER NOT NULL REFERENCES history_evidence(id),
  assessment_id INTEGER NOT NULL REFERENCES history_assessments(id),
  batch_id INTEGER NOT NULL REFERENCES history_batches(id),
  batch_position INTEGER NOT NULL CHECK (typeof(batch_position) = 'integer' AND batch_position >= 0),
  kind TEXT NOT NULL CHECK (kind IN ('payment_recorded','verified_non_credit')),
  incoming_value_nano TEXT NOT NULL
    CHECK (length(incoming_value_nano) BETWEEN 1 AND 19 AND incoming_value_nano NOT GLOB '*[^0-9]*'
           AND (incoming_value_nano = '0' OR incoming_value_nano NOT GLOB '0*')),
  payment_id INTEGER UNIQUE REFERENCES payments(id),
  reason_code TEXT NOT NULL CHECK (length(reason_code) BETWEEN 1 AND 64),
  profile_approval_id INTEGER NOT NULL REFERENCES history_profile_approvals(id),
  created_at TEXT NOT NULL
    CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  UNIQUE (network, receiving_account, tx_hash),
  UNIQUE (network, receiving_account, tx_lt),
  UNIQUE (batch_id, batch_position),
  CHECK ((kind = 'payment_recorded') = (payment_id IS NOT NULL)),
  CHECK (kind <> 'verified_non_credit' OR incoming_value_nano = '0'),
  CHECK (kind <> 'payment_recorded' OR incoming_value_nano <> '0')
);

-- ---------------------------------------------------------------------------
-- Append-only enforcement.
-- ---------------------------------------------------------------------------
CREATE TRIGGER till_schema_meta_no_update BEFORE UPDATE ON till_schema_meta
BEGIN SELECT RAISE(ABORT, 'schema provenance is immutable'); END;
CREATE TRIGGER till_schema_meta_no_delete BEFORE DELETE ON till_schema_meta
BEGIN SELECT RAISE(ABORT, 'schema provenance is immutable'); END;
CREATE TRIGGER legacy_audit_boundary_no_update BEFORE UPDATE ON legacy_audit_boundary
BEGIN SELECT RAISE(ABORT, 'legacy audit boundary is immutable'); END;
CREATE TRIGGER legacy_audit_boundary_no_delete BEFORE DELETE ON legacy_audit_boundary
BEGIN SELECT RAISE(ABORT, 'legacy audit boundary is immutable'); END;
CREATE TRIGGER history_profile_approvals_no_update BEFORE UPDATE ON history_profile_approvals
BEGIN SELECT RAISE(ABORT, 'profile approvals are append-only'); END;
CREATE TRIGGER history_profile_approvals_no_delete BEFORE DELETE ON history_profile_approvals
BEGIN SELECT RAISE(ABORT, 'profile approvals are append-only'); END;
CREATE TRIGGER history_evidence_no_update BEFORE UPDATE ON history_evidence
BEGIN SELECT RAISE(ABORT, 'history evidence is append-only'); END;
CREATE TRIGGER history_evidence_no_delete BEFORE DELETE ON history_evidence
BEGIN SELECT RAISE(ABORT, 'history evidence is append-only'); END;
CREATE TRIGGER history_assessments_no_update BEFORE UPDATE ON history_assessments
BEGIN SELECT RAISE(ABORT, 'history assessments are append-only'); END;
CREATE TRIGGER history_assessments_no_delete BEFORE DELETE ON history_assessments
BEGIN SELECT RAISE(ABORT, 'history assessments are append-only'); END;
CREATE TRIGGER history_window_observations_no_update BEFORE UPDATE ON history_window_observations
BEGIN SELECT RAISE(ABORT, 'history observations are append-only'); END;
CREATE TRIGGER history_window_observations_no_delete BEFORE DELETE ON history_window_observations
BEGIN SELECT RAISE(ABORT, 'history observations are append-only'); END;
CREATE TRIGGER history_batches_no_update BEFORE UPDATE ON history_batches
BEGIN SELECT RAISE(ABORT, 'history batches are append-only'); END;
CREATE TRIGGER history_batches_no_delete BEFORE DELETE ON history_batches
BEGIN SELECT RAISE(ABORT, 'history batches are append-only'); END;
CREATE TRIGGER history_dispositions_no_update BEFORE UPDATE ON history_dispositions
BEGIN SELECT RAISE(ABORT, 'history dispositions are immutable'); END;
CREATE TRIGGER history_dispositions_no_delete BEFORE DELETE ON history_dispositions
BEGIN SELECT RAISE(ABORT, 'history dispositions are immutable'); END;

-- ---------------------------------------------------------------------------
-- Identity and cross-table consistency.
-- ---------------------------------------------------------------------------
CREATE TRIGGER history_evidence_receiver BEFORE INSERT ON history_evidence
WHEN NEW.receiving_account IS NOT (SELECT wallet_address FROM sellers WHERE id = NEW.seller_id)
BEGIN SELECT RAISE(ABORT, 'evidence receiver does not match seller'); END;

CREATE TRIGGER history_window_observations_receiver BEFORE INSERT ON history_window_observations
WHEN NEW.receiving_account IS NOT (SELECT wallet_address FROM sellers WHERE id = NEW.seller_id)
BEGIN SELECT RAISE(ABORT, 'observation receiver does not match seller'); END;

CREATE TRIGGER history_assessments_consistent BEFORE INSERT ON history_assessments
WHEN NEW.verdict = 'eligible' AND NOT EXISTS (
  SELECT 1 FROM history_profile_approvals a JOIN history_evidence e ON e.id = NEW.evidence_id
  WHERE a.id = NEW.profile_approval_id AND a.disposition_kind = NEW.disposition_kind
    AND e.tx_hash IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'eligible assessment requires a matching approval and identified evidence'); END;

CREATE TRIGGER history_batches_expected_current BEFORE INSERT ON history_batches
WHEN NEW.receiving_account IS NOT (SELECT wallet_address FROM sellers WHERE id = NEW.seller_id)
  OR NOT EXISTS (SELECT 1 FROM watcher_checkpoints c WHERE c.seller_id = NEW.seller_id
                 AND c.tx_hash IS NEW.expected_tx_hash AND c.tx_lt IS NEW.expected_tx_lt)
BEGIN SELECT RAISE(ABORT, 'history batch must start at the current checkpoint of its receiver'); END;

CREATE TRIGGER history_dispositions_consistent BEFORE INSERT ON history_dispositions
WHEN NOT EXISTS (
  SELECT 1 FROM history_batches b
  JOIN watcher_checkpoints c ON c.seller_id = b.seller_id
  JOIN history_evidence e ON e.id = NEW.evidence_id
  JOIN history_assessments s ON s.id = NEW.assessment_id
  JOIN history_profile_approvals a ON a.id = NEW.profile_approval_id
  WHERE b.id = NEW.batch_id AND b.seller_id = NEW.seller_id AND b.network = NEW.network
    AND b.receiving_account = NEW.receiving_account AND NEW.batch_position < b.member_count
    AND c.tx_hash IS b.expected_tx_hash AND c.tx_lt IS b.expected_tx_lt
    AND e.seller_id = NEW.seller_id AND e.network = NEW.network AND e.receiving_account = NEW.receiving_account
    AND e.tx_hash = NEW.tx_hash AND e.tx_lt = NEW.tx_lt
    AND e.prev_tx_hash = NEW.prev_tx_hash AND e.prev_tx_lt = NEW.prev_tx_lt
    AND s.evidence_id = e.id AND s.verdict = 'eligible' AND s.disposition_kind = NEW.kind
    AND s.profile_approval_id = NEW.profile_approval_id AND s.incoming_value_nano = NEW.incoming_value_nano
    AND a.disposition_kind = NEW.kind)
BEGIN SELECT RAISE(ABORT, 'disposition does not match its batch, evidence, assessment and approval'); END;

CREATE TRIGGER history_dispositions_payment_matches BEFORE INSERT ON history_dispositions
WHEN NEW.kind = 'payment_recorded' AND NOT EXISTS (
  SELECT 1 FROM payments p
  WHERE p.id = NEW.payment_id AND p.seller_id = NEW.seller_id AND p.network = NEW.network
    AND p.receiving_account = NEW.receiving_account AND p.tx_hash = NEW.tx_hash AND p.tx_lt = NEW.tx_lt
    AND CAST(p.amount_nano AS TEXT) = NEW.incoming_value_nano)
BEGIN SELECT RAISE(ABORT, 'payment disposition must reference its exact ledger entry'); END;

CREATE TRIGGER history_dispositions_non_credit_has_no_payment BEFORE INSERT ON history_dispositions
WHEN NEW.kind = 'verified_non_credit' AND EXISTS (
  SELECT 1 FROM payments p WHERE p.network = NEW.network AND p.receiving_account = NEW.receiving_account
    AND (p.tx_hash = NEW.tx_hash OR p.tx_lt = NEW.tx_lt))
BEGIN SELECT RAISE(ABORT, 'non-credit disposition conflicts with a payment ledger identity'); END;

CREATE TRIGGER payments_not_non_credit BEFORE INSERT ON payments
WHEN EXISTS (
  SELECT 1 FROM history_dispositions d WHERE d.kind = 'verified_non_credit' AND d.network = NEW.network
    AND d.receiving_account = NEW.receiving_account AND (d.tx_hash = NEW.tx_hash OR d.tx_lt = NEW.tx_lt))
BEGIN SELECT RAISE(ABORT, 'payment conflicts with a verified non-credit disposition'); END;

-- Every checkpoint change requires the latest committed, fully populated batch from
-- exactly the old boundary to exactly the new head (no payment-only advancement).
CREATE TRIGGER checkpoints_advance_requires_history_batch BEFORE UPDATE ON watcher_checkpoints
WHEN (NEW.tx_hash IS NOT OLD.tx_hash OR NEW.tx_lt IS NOT OLD.tx_lt) AND NOT EXISTS (
  SELECT 1 FROM history_batches b
  WHERE b.id = (SELECT MAX(id) FROM history_batches WHERE seller_id = NEW.seller_id)
    AND b.expected_tx_hash IS OLD.tx_hash AND b.expected_tx_lt IS OLD.tx_lt
    AND b.head_tx_hash = NEW.tx_hash AND b.head_tx_lt = NEW.tx_lt
    AND (SELECT count(*) FROM history_dispositions d WHERE d.batch_id = b.id) = b.member_count)
BEGIN SELECT RAISE(ABORT, 'checkpoint advancement requires a committed complete history batch'); END;
