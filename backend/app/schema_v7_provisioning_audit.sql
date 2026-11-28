-- Till schema version 7: the persistent provisioning audit layer (M12, docs/88 §3.A).
-- Applied by app/db.py on top of the unchanged v1 base, v2 journal, v3 boundary, v4
-- reconciliation, v5 allocation-correction and v6 merchant layers, in the same BEGIN IMMEDIATE
-- transaction as PRAGMA user_version = 7, so an interrupted creation or migration leaves the
-- previous valid schema or the complete v7 schema.
--
-- What v7 changes, and nothing more:
--   * NEW tables:
--       - provisioning_audit: one append-only row per successful operator provisioning outcome
--         (provision, merchant-provision, merchant-key rotation, suspend, activate) committed in
--         the SAME transaction as the change, plus the refusals documented in
--         app/provisioning_audit.py. Rows form a SHA-256 hash chain (prev_digest -> record_digest)
--         that app/db.py verify_current recomputes. Never updated, never deleted. It holds no
--         secret, key, token or key hash: only the merchant id, its public receiving address, the
--         verification result, the bound plan/approval digest and head, and configuration
--         provenance (config file SHA-256, network, app commit if known, operator flag NAMES).
--       - provisioning_audit_schema_origin: how this layer came to exist, with the merchant
--         ledger digest that the migration verified unchanged.
--   * No existing table, trigger or row is changed.

CREATE TABLE provisioning_audit_schema_origin (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  origin TEXT NOT NULL CHECK (origin IN ('created_v7','migrated_v1','migrated_v2','migrated_v3','migrated_v4',
                                         'migrated_v5','migrated_v6')),
  from_schema_version INTEGER NOT NULL CHECK (from_schema_version IN (0, 1, 2, 3, 4, 5, 6)),
  to_schema_version INTEGER NOT NULL CHECK (to_schema_version = 7),
  rule_version TEXT NOT NULL CHECK (rule_version = 'till-provisioning-audit.v1'),
  ledger_digest TEXT NOT NULL CHECK (length(ledger_digest) = 64 AND ledger_digest NOT GLOB '*[^0-9a-f]*'),
  source_version TEXT NOT NULL CHECK (length(source_version) BETWEEN 1 AND 128),
  migrated_at TEXT NOT NULL
    CHECK (migrated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  origin_digest TEXT NOT NULL CHECK (length(origin_digest) = 64 AND origin_digest NOT GLOB '*[^0-9a-f]*'),
  CHECK ((origin = 'created_v7') = (from_schema_version = 0)),
  CHECK ((origin = 'migrated_v1') = (from_schema_version = 1)),
  CHECK ((origin = 'migrated_v2') = (from_schema_version = 2)),
  CHECK ((origin = 'migrated_v3') = (from_schema_version = 3)),
  CHECK ((origin = 'migrated_v4') = (from_schema_version = 4)),
  CHECK ((origin = 'migrated_v5') = (from_schema_version = 5)),
  CHECK ((origin = 'migrated_v6') = (from_schema_version = 6))
);

CREATE TRIGGER provisioning_audit_schema_origin_no_update BEFORE UPDATE ON provisioning_audit_schema_origin
BEGIN SELECT RAISE(ABORT, 'provisioning audit schema origin is immutable'); END;

CREATE TRIGGER provisioning_audit_schema_origin_no_delete BEFORE DELETE ON provisioning_audit_schema_origin
BEGIN SELECT RAISE(ABORT, 'provisioning audit schema origin is immutable'); END;

CREATE TABLE provisioning_audit (
  id INTEGER PRIMARY KEY CHECK (typeof(id) = 'integer' AND id > 0),
  recorded_at TEXT NOT NULL
    CHECK (recorded_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  action TEXT NOT NULL
    CHECK (action IN ('provision', 'merchant-provision', 'merchant-key', 'suspend', 'activate')),
  seller_id INTEGER NOT NULL REFERENCES sellers(id) CHECK (typeof(seller_id) = 'integer' AND seller_id > 0),
  network TEXT NOT NULL CHECK (network = 'testnet'),
  receiving_account TEXT NOT NULL
    CHECK (length(receiving_account) = 66 AND substr(receiving_account, 1, 2) = '0:'
           AND substr(receiving_account, 3) NOT GLOB '*[^0-9a-f]*'),
  verification TEXT NOT NULL
    CHECK (verification IN ('audited', 'legacy_unattested', 'unverified')
           OR (substr(verification, 1, 8) = 'refused:' AND length(verification) BETWEEN 9 AND 72
               AND substr(verification, 9) NOT GLOB '*[^a-z0-9_]*')),
  boundary_kind TEXT CHECK (boundary_kind IS NULL OR boundary_kind IN ('captured_head', 'empty_account',
                                                                       'simulation_empty')),
  plan_digest TEXT CHECK (plan_digest IS NULL OR (length(plan_digest) = 64 AND plan_digest NOT GLOB '*[^0-9a-f]*')),
  approval_digest TEXT
    CHECK (approval_digest IS NULL OR (length(approval_digest) = 64 AND approval_digest NOT GLOB '*[^0-9a-f]*')),
  head_tx_lt TEXT CHECK (head_tx_lt IS NULL OR (length(head_tx_lt) BETWEEN 1 AND 20 AND head_tx_lt NOT GLOB '*[^0-9]*')),
  head_tx_hash TEXT
    CHECK (head_tx_hash IS NULL OR (length(head_tx_hash) = 64 AND head_tx_hash NOT GLOB '*[^0-9a-f]*')),
  config_sha256 TEXT
    CHECK (config_sha256 IS NULL OR (length(config_sha256) = 64 AND config_sha256 NOT GLOB '*[^0-9a-f]*')),
  config_network TEXT CHECK (config_network IS NULL OR config_network = 'testnet'),
  app_commit TEXT
    CHECK (app_commit IS NULL OR (length(app_commit) BETWEEN 7 AND 40 AND app_commit NOT GLOB '*[^0-9a-f]*')),
  operator_flags TEXT NOT NULL CHECK (length(operator_flags) BETWEEN 2 AND 512),
  rule_version TEXT NOT NULL CHECK (rule_version = 'till-provisioning-audit.v1'),
  source_version TEXT NOT NULL CHECK (length(source_version) BETWEEN 1 AND 128),
  prev_digest TEXT NOT NULL CHECK (length(prev_digest) = 64 AND prev_digest NOT GLOB '*[^0-9a-f]*'),
  record_digest TEXT NOT NULL UNIQUE
    CHECK (length(record_digest) = 64 AND record_digest NOT GLOB '*[^0-9a-f]*')
);

CREATE TRIGGER provisioning_audit_no_update BEFORE UPDATE ON provisioning_audit
BEGIN SELECT RAISE(ABORT, 'provisioning audit records are append-only'); END;

CREATE TRIGGER provisioning_audit_no_delete BEFORE DELETE ON provisioning_audit
BEGIN SELECT RAISE(ABORT, 'provisioning audit records are append-only'); END;

CREATE TRIGGER provisioning_audit_chain BEFORE INSERT ON provisioning_audit
WHEN NEW.id IS NOT (SELECT COALESCE(MAX(id), 0) + 1 FROM provisioning_audit)
  OR NEW.prev_digest IS NOT COALESCE((SELECT record_digest FROM provisioning_audit ORDER BY id DESC LIMIT 1),
                                     '0000000000000000000000000000000000000000000000000000000000000000')
  OR NEW.receiving_account IS NOT (SELECT wallet_address FROM sellers WHERE id = NEW.seller_id)
  OR NEW.network IS NOT (SELECT network FROM sellers WHERE id = NEW.seller_id)
BEGIN SELECT RAISE(ABORT, 'provisioning audit must extend the hash chain for the merchant''s own receiver'); END;
