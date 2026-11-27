-- Till schema version 6: the multi-merchant layer (M9, docs/72 §3).
-- Applied by app/db.py on top of the unchanged v1 base, v2 journal, v3 boundary, v4
-- reconciliation and v5 allocation-correction layers, in the same BEGIN IMMEDIATE
-- transaction as PRAGMA user_version = 6, so an interrupted creation or migration leaves
-- the previous valid schema or the complete v6 schema.
--
-- What v6 changes, and nothing more:
--   * NEW tables:
--       - merchant_profiles: one per seller (timezone, unguessable onboarding slug, status).
--         Profiles are never deleted; seller_id, created_at and onboarding_slug are immutable.
--         display_name stays on sellers (editable there, as before); timezone and status are
--         editable here.
--       - merchant_credentials: at most one merchant console key per merchant, stored as its
--         SHA-256 hex only. Never deleted; the key hash is replaced only by a rotation.
--       - merchant_schema_origin: how this layer came to exist, with the ledger digest that
--         the migration verified unchanged.
--   * No existing table, trigger or row is changed. The migration inserts one profile per
--     existing seller (Asia/Dubai, active, random slug) and no credential.
--
-- SQLite guards enforce the shape and immutability rules within the application trust model;
-- IANA time-zone validity, wallet validation and "every seller has exactly one profile"
-- are checked in code (app/merchants.py, app/db.py verify_current).

CREATE TABLE merchant_schema_origin (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  origin TEXT NOT NULL CHECK (origin IN ('created_v6','migrated_v1','migrated_v2','migrated_v3','migrated_v4',
                                         'migrated_v5')),
  from_schema_version INTEGER NOT NULL CHECK (from_schema_version IN (0, 1, 2, 3, 4, 5)),
  to_schema_version INTEGER NOT NULL CHECK (to_schema_version = 6),
  rule_version TEXT NOT NULL CHECK (rule_version = 'till-multi-merchant.v1'),
  default_timezone TEXT NOT NULL CHECK (default_timezone = 'Asia/Dubai'),
  profiles_created INTEGER NOT NULL CHECK (typeof(profiles_created) = 'integer' AND profiles_created >= 0),
  ledger_digest TEXT NOT NULL CHECK (length(ledger_digest) = 64 AND ledger_digest NOT GLOB '*[^0-9a-f]*'),
  source_version TEXT NOT NULL CHECK (length(source_version) BETWEEN 1 AND 128),
  migrated_at TEXT NOT NULL
    CHECK (migrated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  origin_digest TEXT NOT NULL CHECK (length(origin_digest) = 64 AND origin_digest NOT GLOB '*[^0-9a-f]*'),
  CHECK ((origin = 'created_v6') = (from_schema_version = 0)),
  CHECK ((origin = 'migrated_v1') = (from_schema_version = 1)),
  CHECK ((origin = 'migrated_v2') = (from_schema_version = 2)),
  CHECK ((origin = 'migrated_v3') = (from_schema_version = 3)),
  CHECK ((origin = 'migrated_v4') = (from_schema_version = 4))
);

CREATE TRIGGER merchant_schema_origin_no_update BEFORE UPDATE ON merchant_schema_origin
BEGIN SELECT RAISE(ABORT, 'merchant schema origin is immutable'); END;

CREATE TRIGGER merchant_schema_origin_no_delete BEFORE DELETE ON merchant_schema_origin
BEGIN SELECT RAISE(ABORT, 'merchant schema origin is immutable'); END;

CREATE TABLE merchant_profiles (
  seller_id INTEGER PRIMARY KEY REFERENCES sellers(id) CHECK (typeof(seller_id) = 'integer' AND seller_id > 0),
  timezone TEXT NOT NULL CHECK (length(timezone) BETWEEN 1 AND 64),   -- IANA name, validated in code
  onboarding_slug TEXT NOT NULL UNIQUE
    CHECK (length(onboarding_slug) = 12 AND onboarding_slug NOT GLOB '*[^a-z2-9]*'),
  status TEXT NOT NULL CHECK (status IN ('active', 'suspended')),
  created_at TEXT NOT NULL
    CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  updated_at TEXT NOT NULL
    CHECK (updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')
);

CREATE TRIGGER merchant_profiles_no_delete BEFORE DELETE ON merchant_profiles
BEGIN SELECT RAISE(ABORT, 'merchant profiles are permanent'); END;

CREATE TRIGGER merchant_profiles_identity_immutable BEFORE UPDATE ON merchant_profiles
WHEN NEW.seller_id IS NOT OLD.seller_id OR NEW.created_at IS NOT OLD.created_at
  OR NEW.onboarding_slug IS NOT OLD.onboarding_slug
BEGIN SELECT RAISE(ABORT, 'merchant identity and onboarding link are immutable'); END;

CREATE TABLE merchant_credentials (
  seller_id INTEGER PRIMARY KEY REFERENCES merchant_profiles(seller_id),
  key_hash TEXT NOT NULL UNIQUE CHECK (length(key_hash) = 64 AND key_hash NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL
    CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  rotated_at TEXT
    CHECK (rotated_at IS NULL OR
           rotated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')
);

CREATE TRIGGER merchant_credentials_no_delete BEFORE DELETE ON merchant_credentials
BEGIN SELECT RAISE(ABORT, 'merchant credentials are never deleted; rotate the key instead'); END;

CREATE TRIGGER merchant_credentials_identity_immutable BEFORE UPDATE ON merchant_credentials
WHEN NEW.seller_id IS NOT OLD.seller_id OR NEW.created_at IS NOT OLD.created_at
  OR (NEW.key_hash IS NOT OLD.key_hash AND NEW.rotated_at IS NULL)
BEGIN SELECT RAISE(ABORT, 'merchant credential identity is immutable; a new key hash is a rotation'); END;
