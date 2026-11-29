BEGIN TRANSACTION;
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
INSERT INTO "boundary_schema_origin" VALUES(1,'created_v3',0,3,'till-backend m6d provisioning-boundary v3','2026-11-25T22:59:37Z',0,'cb36379c71493a2ecba67c197188164c006558cd14e19e080fadd91274637359');
CREATE TABLE customers (
  telegram_id INTEGER PRIMARY KEY CHECK (typeof(telegram_id) = 'integer' AND telegram_id > 0),
  username TEXT CHECK (username IS NULL OR (username = lower(username) AND length(username) BETWEEN 1 AND 32
                                            AND username NOT GLOB '*[^a-z0-9_]*')),
  chat_id INTEGER NOT NULL CHECK (typeof(chat_id) = 'integer' AND chat_id <> 0),
  first_seen_at TEXT NOT NULL
    CHECK (first_seen_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')
);
INSERT INTO "customers" VALUES(1001,'alex',1001,'2026-11-25T20:03:10Z');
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
INSERT INTO "history_assessments" VALUES(1,1,'till-history-assessor.v1','eligible','native_incoming_payment','accepted positive native-coin payment','[["in_msg.value","500000000"],["description.credit_ph",{"credit":"500000000"}]]',1,'payment_recorded','500000000','dc41f5b61461c98aa19f512dbac593612b80eeff86bf9a0bed9981234274adf3','2026-11-25T22:15:38Z');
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
INSERT INTO "history_batches" VALUES(1,'testnet',1,'0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1','8b28890ddf8f93b057ba4eb2a26f219da889822e2bc3109706370e5cd489eea6','112006266000003','54bf58e740a3a1aca0a464f7995fbaa4f8095884195be003dfb7a0f6172b3e7d','112136878000001',1,2698,'till-history-assessor.v1','{"assessor":"till-history-assessor.v1","expected":["8b28890ddf8f93b057ba4eb2a26f219da889822e2bc3109706370e5cd489eea6","112006266000003"],"head":["54bf58e740a3a1aca0a464f7995fbaa4f8095884195be003dfb7a0f6172b3e7d","112136878000001"],"members":[["54bf58e740a3a1aca0a464f7995fbaa4f8095884195be003dfb7a0f6172b3e7d","112136878000001","47402a481742f387039eede5d3ff7d72bcf5634daf3fbfe0c9eb4f3a0dd6c858","dc41f5b61461c98aa19f512dbac593612b80eeff86bf9a0bed9981234274adf3","payment_recorded","500000000"]],"receiver":"0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1","seller_id":1,"source":{"endpoint":"https://testnet.toncenter.com/api/v3/transactions","provider":"toncenter-testnet-v3","simulated":false},"version":1}','6a3b722677c6cba55053277ea867c62d8f6c255a58b1ec292a1dfaf1edd404bd','2026-11-25T22:15:38Z');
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
INSERT INTO "history_dispositions" VALUES(1,'testnet',1,'0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1','54bf58e740a3a1aca0a464f7995fbaa4f8095884195be003dfb7a0f6172b3e7d','112136878000001','8b28890ddf8f93b057ba4eb2a26f219da889822e2bc3109706370e5cd489eea6','112006266000003',1,1,1,0,'payment_recorded','500000000',1,'native_incoming_payment',1,'2026-11-25T22:15:38Z');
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
INSERT INTO "history_evidence" VALUES(1,'testnet',1,'0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1','toncenter-testnet-v3','https://testnet.toncenter.com/api/v3/transactions',0,'2026-11-25T22:15:38Z','54bf58e740a3a1aca0a464f7995fbaa4f8095884195be003dfb7a0f6172b3e7d','112136878000001','8b28890ddf8f93b057ba4eb2a26f219da889822e2bc3109706370e5cd489eea6','112006266000003','till-cjson.v1','{"account":"0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1","account_state_after":{"account_status":"active","balance":"2498897856","code_hash":"IINLe3KxEhR+Gy+0V7hOdNGjDwT3N9T2KmaOlVLSty8=","data_hash":"9BL/d8BKyTCLGjcWHn1u5nGUmWEIAGKdcG3JCk//K6k=","extra_currencies":{},"frozen_hash":null,"hash":"UQQ+WjPJBXNc8BIjru9dwyl3WFB5dmkn/ZQ1MDu8Rio="},"account_state_before":{"account_status":"active","balance":"1998952078","code_hash":"IINLe3KxEhR+Gy+0V7hOdNGjDwT3N9T2KmaOlVLSty8=","data_hash":"9BL/d8BKyTCLGjcWHn1u5nGUmWEIAGKdcG3JCk//K6k=","extra_currencies":{},"frozen_hash":null,"hash":"CWk2XsL7DHbLobFugr+80Ic8wnjEkbnLvpWILvl4oKI="},"block_ref":{"seqno":105519272,"shard":"6000000000000000","workchain":0},"description":{"aborted":false,"action":{"action_list_hash":"lqKW0iTyhcZ77pPDD4owkVfw2qNdxbh+QQt4YwoJz8c=","msgs_created":0,"no_funds":false,"result_code":0,"skipped_actions":0,"spec_actions":0,"status_change":"unchanged","success":true,"tot_actions":0,"tot_msg_size":{"bits":"0","cells":"0"},"valid":true},"compute_ph":{"account_activated":false,"exit_code":0,"gas_fees":"51868","gas_limit":"1000000","gas_used":"778","mode":0,"msg_state_used":false,"skipped":false,"success":true,"vm_final_state_hash":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=","vm_init_state_hash":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=","vm_steps":23},"credit_first":false,"credit_ph":{"credit":"500000000"},"destroyed":false,"storage_ph":{"status_change":"unchanged","storage_fees_collected":"2354"},"type":"ord"},"emulated":false,"end_status":"active","finality":"finalized","hash":"VL9Y50CjoaygpGT3mV+6pPgJWIQZW+AD37eg9hcrPn0=","in_msg":{"bounce":true,"bounced":false,"created_at":"1795637055","created_lt":"112136873000044","decoded_opcode":"text_comment","destination":"0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1","extra_flags":"0","fwd_fee":"44446","hash":"gn7rTAQEoeihvzFuJiqDdjbcomo43xAgFl34Ablo9/8=","ihr_disabled":true,"ihr_fee":"0","import_fee":null,"init_state":null,"message_content":{"body":"te6cckEBAQEAFwAAKgAAAABUSUxMLVQ2Vlk5RE40MlVIUfRhysQ=","decoded":{"@type":"text_comment","comment":"TILL-T6VY9DN42UHQ","type":"text_comment"},"hash":"qbw9cFXGd8L8Nl1f4oxkJ6xTr/T9SEV8e0VZO/5OSLc="},"opcode":"0x00000000","source":"0:D2704D86A5BD64E3F86570E34FD2367F338C2DCF526DF988D8C1A91633994258","value":"500000000","value_extra_currencies":{}},"lt":"112136878000001","mc_block_seqno":100344030,"now":1795637056,"orig_status":"active","out_msgs":[],"prev_trans_hash":"iyiJDd+Pk7BXuk6yom8hnaiJgi4rwxCXBjcOXNSJ7qY=","prev_trans_lt":"112006266000003","total_fees":"54222","total_fees_extra_currencies":{},"trace_id":"Ucrf4pHygCLGkZWbTh3cUCRJFMX0qxiGtyXAMMS/FLg="}',2698,'d7042f499eaccb00e8526ac845f7dfe1b7752cf4cbfda76abd81e3856000da05','till-projection.v1','[["account","0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1"],["hash","VL9Y50CjoaygpGT3mV+6pPgJWIQZW+AD37eg9hcrPn0="],["lt","112136878000001"],["prev_trans_hash","iyiJDd+Pk7BXuk6yom8hnaiJgi4rwxCXBjcOXNSJ7qY="],["prev_trans_lt","112006266000003"],["now",1795637056],["finality","finalized"],["emulated",false],["description.type","ord"],["description.aborted",false],["description.destroyed",false],["description.bounce",{"absent":true}],["description.credit_ph",{"credit":"500000000"}],["description.compute_ph.skipped",false],["description.compute_ph.success",true],["description.action.success",true],["description.action.valid",true],["description.action.no_funds",false],["in_msg.source","0:D2704D86A5BD64E3F86570E34FD2367F338C2DCF526DF988D8C1A91633994258"],["in_msg.destination","0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1"],["in_msg.value","500000000"],["in_msg.value_extra_currencies",{}],["in_msg.bounced",false],["in_msg.opcode","0x00000000"],["in_msg.message_content.decoded",{"@type":"text_comment","comment":"TILL-T6VY9DN42UHQ","type":"text_comment"}],["out_msgs",[]]]','13f81eee09eebddde0888b4153aea6f22fb966ab594127f486ee34bf30defc52','toncenter-v3-row.v1','47402a481742f387039eede5d3ff7d72bcf5634daf3fbfe0c9eb4f3a0dd6c858');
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
INSERT INTO "history_profile_approvals" VALUES(1,'native_incoming_payment',1,'payment_recorded','native_incoming_payment.v1','fb04985cf9eb29b69d4756836d07f9d8c8464f219e2adc2df7346bda11756f2f','Ordinary finalized non-emulated receiving record for the watched testnet account; no abort/destroy/bounce phase; internal inbound message from a valid sender with a positive exact decimal value equal to the credit phase, no extra currencies, successful compute and action phases and an empty or plain text-comment payload (payments.py).','native_incoming_payment','[["probes/ton/fixtures/live-generic-comment.json","fbe3436a9eabd98219a10a17f3a677fb38f7fd9229aaaa05ee8897c165de7b23"],["probes/ton/fixtures/synthetic-till-code.json","83a98ad543969e7d5f509317f6e4c1a3df2d59293a6796811b512c023a0cc81f"]]','existing approved Milestone 1/2 positive payment profile (docs/05, docs/15, probes/ton); carried forward unchanged by M6B',0,'e5c79863363fd9d2b8581276ca90d86b083212731dc1e3de7286f3d2afbab6fd','2026-11-25T22:59:37Z');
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
INSERT INTO "legacy_audit_boundary" VALUES(1,'created_v2',0,2,'till-backend m6d provisioning-boundary v3','2026-11-25T22:59:37Z','[]',0,'4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945','5867049a5184c73bdc1ec4fc6bb9fc589caf242c171a948788567ea902eec69d');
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
INSERT INTO "orders" VALUES('TILL-T6VY9DN42UHQ','stage2-incident-draft',1,1001,'alex',500000000,'expired','2026-11-25T20:03:10Z','2026-11-25T20:13:10Z',NULL,NULL,1001,1000,0,NULL);
CREATE TABLE pairing_codes (
  code_hash TEXT PRIMARY KEY,
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  expires_at TEXT NOT NULL,
  failed_attempts INTEGER NOT NULL DEFAULT 0 CHECK (typeof(failed_attempts) = 'integer' AND failed_attempts >= 0),
  consumed_at TEXT
);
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
INSERT INTO "payments" VALUES(1,'testnet',1,'0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1','54bf58e740a3a1aca0a464f7995fbaa4f8095884195be003dfb7a0f6172b3e7d','112136878000001','2026-11-25T20:04:16Z','2026-11-25T22:15:38Z',500000000,'TILL-T6VY9DN42UHQ',NULL,'TILL-T6VY9DN42UHQ','late');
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
INSERT INTO "pre_boundary_evidence" VALUES(1,1,'0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1',0,'2882ef6f72dd17168feca592768557b4f010ba3fbb2e0bdd474f7f593832cb79','112001405000004','0000000000000000000000000000000000000000000000000000000000000000','0','till-cjson.v1','{"account":"0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1","account_state_after":{"account_status":"uninit","balance":"2000000000","code_hash":null,"data_hash":null,"extra_currencies":{},"frozen_hash":null,"hash":"V8vUva5MRP6CXMNywtymZIk1OS8bwDWUnPzkyPk2/tk="},"account_state_before":{"account_status":null,"balance":null,"code_hash":null,"data_hash":null,"extra_currencies":null,"frozen_hash":null,"hash":"kK7Illr6uxbrw8ubQI665xthjXh4i8gNCYQ1k8rJjaQ="},"block_ref":{"seqno":105386721,"shard":"8000000000000000","workchain":0},"description":{"aborted":true,"compute_ph":{"reason":"no_state","skipped":true},"credit_first":true,"credit_ph":{"credit":"2000000000"},"destroyed":false,"storage_ph":{"status_change":"unchanged","storage_fees_collected":"0"},"type":"ord"},"emulated":false,"end_status":"uninit","finality":"finalized","hash":"KILvb3LdFxaP7KWSdoVXtPAQuj+7LgvdR09/WTgyy3k=","in_msg":{"bounce":false,"bounced":false,"created_at":"1795583190","created_lt":"112001405000003","decoded_opcode":"text_comment","destination":"0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1","extra_flags":"0","fwd_fee":"44446","hash":"uK7ak3TSxcrbvToUE4KyRJXyboIFB9vyuikG/xS0U60=","ihr_disabled":true,"ihr_fee":"0","import_fee":null,"init_state":null,"message_content":{"body":"te6cckEBAQEAJAAARAAAAABodHRwczovL3QubWUvdGVzdGdpdmVyX3Rvbl9ib3TWi7fW","decoded":{"@type":"text_comment","comment":"https://t.me/testgiver_ton_bot","type":"text_comment"},"hash":"CMMIRQMWLHXJjH1x5SzZUOdTkBKcBkGwThU2UacDJt4="},"opcode":"0x00000000","source":"0:92112D13658A9C56482882E8486FC88C128E1CBDA130988AD4E6A6D082737C7E","value":"2000000000","value_extra_currencies":{}},"lt":"112001405000004","mc_block_seqno":100209462,"now":1795583190,"orig_status":"nonexist","out_msgs":[],"prev_trans_hash":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=","prev_trans_lt":"0","total_fees":"0","total_fees_extra_currencies":{},"trace_id":"p8j2EaFY2TEOd8XPVEqj1SnBUIAyJksPPrXMMPsWYkM="}',1978,'5722d92912a3c4f1063db4e009d3af6dc96c940df7280274fb70ca9f0e79fc84');
INSERT INTO "pre_boundary_evidence" VALUES(2,1,'0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1',1,'0950b406b524fee1d45d47688ba26279f6a183048ca8fe0627e58c6cae1901af','112001505000003','2882ef6f72dd17168feca592768557b4f010ba3fbb2e0bdd474f7f593832cb79','112001405000004','till-cjson.v1','{"account":"0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1","account_state_after":{"account_status":"uninit","balance":"1999999999","code_hash":null,"data_hash":null,"extra_currencies":{},"frozen_hash":null,"hash":"4ml3kEP7RVP1jhCVgtsaV4FUWqOWebk6RN2vqiCH7wg="},"account_state_before":{"account_status":"uninit","balance":"2000000000","code_hash":null,"data_hash":null,"extra_currencies":{},"frozen_hash":null,"hash":"V8vUva5MRP6CXMNywtymZIk1OS8bwDWUnPzkyPk2/tk="},"block_ref":{"seqno":105386821,"shard":"8000000000000000","workchain":0},"description":{"aborted":true,"bounce":{"fwd_fees":"44446","msg_fees":"22221","msg_size":{"bits":"0","cells":"0"},"type":"ok"},"compute_ph":{"reason":"no_state","skipped":true},"credit_first":false,"credit_ph":{"credit":"1000000"},"destroyed":false,"storage_ph":{"status_change":"unchanged","storage_fees_collected":"1"},"type":"ord"},"emulated":false,"end_status":"uninit","finality":"finalized","hash":"CVC0BrUk/uHUXUdoi6JiefahgwSMqP4GJ+WMbK4ZAa8=","in_msg":{"bounce":true,"bounced":false,"created_at":"1795583230","created_lt":"112001505000002","decoded_opcode":"text_comment","destination":"0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1","extra_flags":"0","fwd_fee":"64890","hash":"JXwrwiE/D+kKJNYZ0QdS9BmNyo4vyCwyebG9JC7x+RI=","ihr_disabled":true,"ihr_fee":"0","import_fee":null,"init_state":null,"message_content":{"body":"te6cckEBAQEALwAAWgAAAABHZXQgMzAwIHRlc3RuZXQgVE9OIHwgVEc6IEB0ZXN0bmV0X21hcmtldKC5Zfw=","decoded":{"@type":"text_comment","comment":"Get 300 testnet TON | TG: @testnet_market","type":"text_comment"},"hash":"jDCpizJtxp9nr39D6gv2U7rVmHJ+ip4GKRb3tbsjGls="},"opcode":"0x00000000","source":"0:B111A976236E3B5E990A250406098BE60EA7C1A242CD4055A774B106DAB968E7","value":"1000000","value_extra_currencies":{}},"lt":"112001505000003","mc_block_seqno":100209562,"now":1795583230,"orig_status":"uninit","out_msgs":[{"bounce":false,"bounced":true,"created_at":"1795583230","created_lt":"112001505000004","decoded_opcode":"bounce","destination":"0:B111A976236E3B5E990A250406098BE60EA7C1A242CD4055A774B106DAB968E7","extra_flags":"0","fwd_fee":"44446","hash":"1JDG9Wiodr5JvRrzeHpFNcQAZ9phWNdwa/YlPY5ayhQ=","ihr_disabled":true,"ihr_fee":"0","import_fee":null,"init_state":null,"message_content":{"body":"te6cckEBAQEAJgAASP////8AAAAAR2V0IDMwMCB0ZXN0bmV0IFRPTiB8IFRHOiBAdCV7ZnM=","decoded":{"@type":"bounce","payload":{"@type":"text_comment","text":"Get 300 testnet TON | TG: @t"}},"hash":"AB38evg12TX2LNUGLaMMn+5ViQDuonuKBWbSIedOlKA="},"opcode":"0xffffffff","source":"0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1","value":"933333","value_extra_currencies":{}}],"prev_trans_hash":"KILvb3LdFxaP7KWSdoVXtPAQuj+7LgvdR09/WTgyy3k=","prev_trans_lt":"112001405000004","total_fees":"22222","total_fees_extra_currencies":{},"trace_id":"fkOjMNd52rDmuJXQqoa2If3nL+LXz162wdHS4F+JAOE="}',2882,'44dd7872f4455a075f30e758e06637d365a8034fd4a2d908efe9ffcf81680150');
INSERT INTO "pre_boundary_evidence" VALUES(3,1,'0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1',2,'bd5cfe47f08c0aa7768c12f9df3323649f53289312212a2bbf71517a44c2ee5a','112003666000001','0950b406b524fee1d45d47688ba26279f6a183048ca8fe0627e58c6cae1901af','112001505000003','till-cjson.v1','{"account":"0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1","account_state_after":{"account_status":"active","balance":"1899003994","code_hash":"IINLe3KxEhR+Gy+0V7hOdNGjDwT3N9T2KmaOlVLSty8=","data_hash":"9BL/d8BKyTCLGjcWHn1u5nGUmWEIAGKdcG3JCk//K6k=","extra_currencies":{},"frozen_hash":null,"hash":"Z5sz4Xd83jl667Ykb3HtOzAWXkMyCJiJ1n4O9VCOjR0="},"account_state_before":{"account_status":"uninit","balance":"1999999999","code_hash":null,"data_hash":null,"extra_currencies":{},"frozen_hash":null,"hash":"4ml3kEP7RVP1jhCVgtsaV4FUWqOWebk6RN2vqiCH7wg="},"block_ref":{"seqno":105388978,"shard":"8000000000000000","workchain":0},"description":{"aborted":false,"action":{"action_list_hash":"KOSGXeeFmaFzU8mEMVkYfhVvqC1rptQMnFrnJKwe0SY=","msgs_created":1,"no_funds":false,"result_code":0,"skipped_actions":0,"spec_actions":0,"status_change":"unchanged","success":true,"tot_actions":1,"tot_msg_size":{"bits":"937","cells":"1"},"total_action_fees":"22221","total_fwd_fees":"66667","valid":true},"compute_ph":{"account_activated":false,"exit_code":0,"gas_credit":"10000","gas_fees":"329268","gas_limit":"0","gas_used":"4939","mode":0,"msg_state_used":false,"skipped":false,"success":true,"vm_final_state_hash":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=","vm_init_state_hash":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=","vm_steps":143},"credit_first":true,"destroyed":false,"storage_ph":{"status_change":"unchanged","storage_fees_collected":"2"},"type":"ord"},"emulated":false,"end_status":"active","finality":"finalized","hash":"vVz+R/CMCqd2jBL53zMjZJ9TKJMSISorv3FRekTC7lo=","in_msg":{"bounce":null,"bounced":null,"created_at":null,"created_lt":null,"decoded_opcode":"w5_external_signed_request","destination":"0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1","extra_flags":null,"fwd_fee":null,"hash":"wUIdD0am1nTFNCJ6OTy2m68qII32aBxt62O7pFQm2jY=","hash_norm":"qaML73vybZlYB8CufGL1++HS4xs/aodvmW/k3V4RoLU=","ihr_disabled":null,"ihr_fee":null,"import_fee":"0","init_state":{"body":"te6cckECFgEAArEAAgE0AQIBFP8A9KQT9LzyyAsDAFGAAAAAP////uALsHFrxotXJKMQcT1syJ2GBiop25CGwt+iWxfCN8EwoAIBIAQFAgFIBgcBAvIQAtzQINdJwSCRW49jINcLHyCCEGV4dG69IYIQc2ludL2wkl8D4IIQZXh0brqOtIAg1yEB0HTXIfpAMPpE+Cj6RDBYvZFb4O1E0IEBQdch9AWDB/QOb6ExkTDhgEDXIXB/2zzgMSDXSYECgLmRMOBw4hIRAgEgCAkCASAKCwAZvl8PaiaECAoOuQ+gLAIBbgwNAgFIDg8AGa3OdqJoQCDrkOuF/8AAGa8d9qJoQBDrkOuFj8AAF7Ml+1E0HHXIdcLH4AARsmL7UTQ1woAgAR4g1wsfghBzaWduuvLgin8RAeaO8O2i7fshgwjXIgKDCNcjIIAg1yHTH9Mf0x/tRNDSANMfINMf0//XCgAK+QFAzPkQmiiUXwrbMeHywIffArNQB7Dy0IRRJbry4IVQNrry4Ib4I7vy0IgikvgA3gGkf8jKAMsfAc8Wye1UIJL4D95w2zzYEgP27aLt+wL0BCFukmwhjkwCIdc5MHCUIccAs44tAdcoIHYeQ2wg10nACPLgkyDXSsAC8uCTINcdBscSwgBSMLDy0InXTNc5MAGk6GwShAe78uCT10rAAPLgk+1V4tIAAcAAkVvg69csCBQgkXCWAdcsCBwS4lIQseMPINdKExQVAJYB+kAB+kT4KPpEMFi68uCR7UTQgQFB1xj0BQSdf8jKAEAEgwf0U/Lgi44UA4MH9Fvy4Iwi1woAIW4Bs7Dy0JDiyFADzxYS9ADJ7VQAcjDXLAgkji0h8uCS0gDtRNDSAFETuvLQj1RQMJExnAGBAUDXIdcKAPLgjuLIygBYzxbJ7VST8sCN4gAQk1vbMeHXTNANynUE","decoded":null,"hash":"fQWpfLyGYs8caqqAdRWZR5RWLjnQcMNFR6U6jE+eGPE="},"message_content":{"body":"te6cckEBBAEAswABoXNpZ25////9awZxgwAAAAC4//AyYeTuT1m8Wtf/OEI78+oqOkvCn744Jt9iOmMOAo862IXBZ6+ttJj1LDoLBR0guQCu7Q3dX/ELADR8m1SB4AECCg7DyG0DAgMAAACkQgBpOCbDUt6ycfwyuHGn6Rs/mcYW56k2/MRsYNSLGcyhLCAvrwgAAAAAAAAAAAAAAAAAAAAAAABhY3RpdmF0ZSB0aGUgc2VsbGVyIHdhbGxldEAsy20=","decoded":{"@type":"w5_external_signed_request","request":{"@type":"w5_signed_request","inner":{"@type":"w5_actions_request","extended_actions":{"@type":"nothing_from_maybe"},"out_actions":{"@type":"something_from_maybe","value":{"cell_reference":{"@type":"out_list","action":{"@type":"action_send_msg","mode":"3","out_msg":{"@type":"message","body":{"@type":"first_from_either","value":{"@type":"text_comment","text":"activate the seller wallet"}},"info":{"@type":"int_msg_info","bounce":false,"bounced":false,"created_at":"0","created_lt":"0","dest":{"@type":"addr_std","address":"D2704D86A5BD64E3F86570E34FD2367F338C2DCF526DF988D8C1A91633994258","anycast":{"@type":"nothing_from_maybe"},"workchain_id":"0"},"fwd_fee":{"@type":"nanograms","amount":{"@type":"var_uint","len":"0","value":"0"}},"ihr_disabled":true,"ihr_fee":{"@type":"nanograms","amount":{"@type":"var_uint","len":"0","value":"0"}},"src":{"@type":"addr_none"},"value":{"@type":"currencies","grams":{"@type":"nanograms","amount":{"@type":"var_uint","len":"4","value":"100000000"}},"other":{"@type":"extra_currencies","dict":{"@type":"hashmap_empty"}}}},"init":{"@type":"nothing_from_maybe"}}},"prev":{"@type":"out_list_empty"}}}}},"msg_seqno":"0","signature":"E3FFC0C98793B93D66F16B5FFCE108EFCFA8A8E92F0A7EF8E09B7D88E98C380A3CEB6217059EBEB6D263D4B0E82C147482E402BBB437757FC42C00D1F26D5207","valid_until":"1795584387","wallet_id":"2147483645"}},"hash":"ULun8+0qbL+km3KOFPLVDxAkorzj8bJcvXFoncRvJdQ="},"opcode":"0x7369676e","source":null,"value":null,"value_extra_currencies":null},"lt":"112003666000001","mc_block_seqno":100211723,"now":1795584093,"orig_status":"uninit","out_msgs":[{"bounce":false,"bounced":false,"created_at":"1795584093","created_lt":"112003666000002","decoded_opcode":"text_comment","destination":"0:D2704D86A5BD64E3F86570E34FD2367F338C2DCF526DF988D8C1A91633994258","extra_flags":"0","fwd_fee":"44446","hash":"Ae+/hQ8lkAjyme/WETMjiNPseXOeIlO1iYfEJJNq0hU=","ihr_disabled":true,"ihr_fee":"0","import_fee":null,"init_state":null,"message_content":{"body":"te6cckEBAQEAIAAAPAAAAABhY3RpdmF0ZSB0aGUgc2VsbGVyIHdhbGxldFTrh3M=","decoded":{"@type":"text_comment","comment":"activate the seller wallet","type":"text_comment"},"hash":"55kBaKZ256IIAzol75HBzsBRKyv5gUDd9Db378UcGTY="},"opcode":"0x00000000","source":"0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1","value":"100000000","value_extra_currencies":{}}],"prev_trans_hash":"CVC0BrUk/uHUXUdoi6JiefahgwSMqP4GJ+WMbK4ZAa8=","prev_trans_lt":"112001505000003","total_fees":"951559","total_fees_extra_currencies":{},"trace_id":"vVz+R/CMCqd2jBL53zMjZJ9TKJMSISorv3FRekTC7lo="}',5931,'fae5807ba1ca084b437edd403bcda707ce6a43c3dae2b88823441b55d6487b9c');
INSERT INTO "pre_boundary_evidence" VALUES(4,1,'0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1',3,'8b28890ddf8f93b057ba4eb2a26f219da889822e2bc3109706370e5cd489eea6','112006266000003','bd5cfe47f08c0aa7768c12f9df3323649f53289312212a2bbf71517a44c2ee5a','112003666000001','till-cjson.v1','{"account":"0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1","account_state_after":{"account_status":"active","balance":"1998952078","code_hash":"IINLe3KxEhR+Gy+0V7hOdNGjDwT3N9T2KmaOlVLSty8=","data_hash":"9BL/d8BKyTCLGjcWHn1u5nGUmWEIAGKdcG3JCk//K6k=","extra_currencies":{},"frozen_hash":null,"hash":"CWk2XsL7DHbLobFugr+80Ic8wnjEkbnLvpWILvl4oKI="},"account_state_before":{"account_status":"active","balance":"1899003994","code_hash":"IINLe3KxEhR+Gy+0V7hOdNGjDwT3N9T2KmaOlVLSty8=","data_hash":"9BL/d8BKyTCLGjcWHn1u5nGUmWEIAGKdcG3JCk//K6k=","extra_currencies":{},"frozen_hash":null,"hash":"Z5sz4Xd83jl667Ykb3HtOzAWXkMyCJiJ1n4O9VCOjR0="},"block_ref":{"seqno":105391572,"shard":"8000000000000000","workchain":0},"description":{"aborted":false,"action":{"action_list_hash":"lqKW0iTyhcZ77pPDD4owkVfw2qNdxbh+QQt4YwoJz8c=","msgs_created":0,"no_funds":false,"result_code":0,"skipped_actions":0,"spec_actions":0,"status_change":"unchanged","success":true,"tot_actions":0,"tot_msg_size":{"bits":"0","cells":"0"},"valid":true},"compute_ph":{"account_activated":false,"exit_code":0,"gas_fees":"51868","gas_limit":"1000000","gas_used":"778","mode":0,"msg_state_used":false,"skipped":false,"success":true,"vm_final_state_hash":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=","vm_init_state_hash":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=","vm_steps":23},"credit_first":true,"credit_ph":{"credit":"100000000"},"destroyed":false,"storage_ph":{"status_change":"unchanged","storage_fees_collected":"48"},"type":"ord"},"emulated":false,"end_status":"active","finality":"finalized","hash":"iyiJDd+Pk7BXuk6yom8hnaiJgi4rwxCXBjcOXNSJ7qY=","in_msg":{"bounce":false,"bounced":false,"created_at":"1795585131","created_lt":"112006266000002","decoded_opcode":"text_comment","destination":"0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1","extra_flags":"0","fwd_fee":"44446","hash":"g1S72MobLgzIcsmWyxbCQCpfHcUsC46AmvJMr1QpqUk=","ihr_disabled":true,"ihr_fee":"0","import_fee":null,"init_state":null,"message_content":{"body":"te6cckEBAQEAGwAAMgAAAAB0aWxsIGN1c3RvbWVyIHRlc3RuZXTTGrhq","decoded":{"@type":"text_comment","comment":"till customer testnet","type":"text_comment"},"hash":"8ae/iWSzqDmQQl8RGiis8qNfLqmDQ5bBWP9Yijscwdw="},"opcode":"0x00000000","source":"0:D2704D86A5BD64E3F86570E34FD2367F338C2DCF526DF988D8C1A91633994258","value":"100000000","value_extra_currencies":{}},"lt":"112006266000003","mc_block_seqno":100214323,"now":1795585131,"orig_status":"active","out_msgs":[],"prev_trans_hash":"vVz+R/CMCqd2jBL53zMjZJ9TKJMSISorv3FRekTC7lo=","prev_trans_lt":"112003666000001","total_fees":"51916","total_fees_extra_currencies":{},"trace_id":"gkuRu0NrgVncJpHMddT1sVJHA1OKYlGPdhmaoPt+knE="}',2704,'a83bb8e9e68c7942e7f43aac6b500d0dcfd59e38db00f647de7b8435dbf36b2b');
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
INSERT INTO "provisioning_boundary" VALUES(1,1,'testnet','0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1','captured_head','8b28890ddf8f93b057ba4eb2a26f219da889822e2bc3109706370e5cd489eea6','112006266000003',1,4,'[{"position":0,"prev_tx_hash":"0000000000000000000000000000000000000000000000000000000000000000","prev_tx_lt":"0","raw_bytes":1978,"raw_sha256":"5722d92912a3c4f1063db4e009d3af6dc96c940df7280274fb70ca9f0e79fc84","tx_hash":"2882ef6f72dd17168feca592768557b4f010ba3fbb2e0bdd474f7f593832cb79","tx_lt":"112001405000004"},{"position":1,"prev_tx_hash":"2882ef6f72dd17168feca592768557b4f010ba3fbb2e0bdd474f7f593832cb79","prev_tx_lt":"112001405000004","raw_bytes":2882,"raw_sha256":"44dd7872f4455a075f30e758e06637d365a8034fd4a2d908efe9ffcf81680150","tx_hash":"0950b406b524fee1d45d47688ba26279f6a183048ca8fe0627e58c6cae1901af","tx_lt":"112001505000003"},{"position":2,"prev_tx_hash":"0950b406b524fee1d45d47688ba26279f6a183048ca8fe0627e58c6cae1901af","prev_tx_lt":"112001505000003","raw_bytes":5931,"raw_sha256":"fae5807ba1ca084b437edd403bcda707ce6a43c3dae2b88823441b55d6487b9c","tx_hash":"bd5cfe47f08c0aa7768c12f9df3323649f53289312212a2bbf71517a44c2ee5a","tx_lt":"112003666000001"},{"position":3,"prev_tx_hash":"bd5cfe47f08c0aa7768c12f9df3323649f53289312212a2bbf71517a44c2ee5a","prev_tx_lt":"112003666000001","raw_bytes":2704,"raw_sha256":"a83bb8e9e68c7942e7f43aac6b500d0dcfd59e38db00f647de7b8435dbf36b2b","tx_hash":"8b28890ddf8f93b057ba4eb2a26f219da889822e2bc3109706370e5cd489eea6","tx_lt":"112006266000003"}]','b3dbf93b820c27ebf8cb40144ab75a442deb84817a92d4667ff1154c64994d10','{"categories":{"aborted":2,"bounce_phase":1,"bounced_outgoing":1,"credit_value_mismatch":0,"external_in_marker":1,"extra_currencies":0,"incoming_value_not_reported":1,"incoming_value_unparseable":0,"no_inbound_message":0,"outgoing_messages":2,"positive_incoming_credit":3,"zero_incoming_credit":0},"positive_credit_nano":"2101000000","positive_credit_rows":3,"row_count":4,"rows":[{"categories":["aborted","positive_incoming_credit"],"incoming_credit_nano":"2000000000","tx_lt":"112001405000004"},{"categories":["aborted","bounce_phase","bounced_outgoing","outgoing_messages","positive_incoming_credit"],"incoming_credit_nano":"1000000","tx_lt":"112001505000003"},{"categories":["external_in_marker","incoming_value_not_reported","outgoing_messages"],"incoming_credit_nano":null,"tx_lt":"112003666000001"},{"categories":["positive_incoming_credit"],"incoming_credit_nano":"100000000","tx_lt":"112006266000003"}],"treatment":"pre_till_excluded","version":"till-pre-boundary-disclosure.v1"}',3,'2101000000','toncenter-testnet-v3','https://testnet.toncenter.com/api/v3/transactions','2026-11-25T16:00:00Z','2026-11-25T16:00:00Z','df7bdd79982634cc237caa515c0545c7d278c2809f8e7af623eb15278075a9c5','till-provisioning-boundary.v1','till-backend m6d provisioning-boundary v3',3,'4729c1e6739de1acffae020a9b81e75cfff3ef206413b051c2b7886301e76a2c');
CREATE TABLE seller_customers (
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  customer_id INTEGER NOT NULL REFERENCES customers(telegram_id),
  joined_at TEXT NOT NULL
    CHECK (joined_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),
  PRIMARY KEY (seller_id, customer_id)
);
INSERT INTO "seller_customers" VALUES(1,1001,'2026-11-25T20:03:10Z');
CREATE TABLE sellers (
  id INTEGER PRIMARY KEY CHECK (typeof(id) = 'integer' AND id > 0),
  display_name TEXT NOT NULL CHECK (length(trim(display_name)) BETWEEN 1 AND 64),
  network TEXT NOT NULL CHECK (network = 'testnet'),
  wallet_address TEXT NOT NULL UNIQUE  -- canonical raw workchain:hex receiving account; immutable
    CHECK (wallet_address GLOB '0:*' OR wallet_address GLOB '-1:*'),
  created_at TEXT NOT NULL
    CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z')
);
INSERT INTO "sellers" VALUES(1,'Till TESTNET DEMO','testnet','0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1','2026-11-25T16:00:00Z');
CREATE TABLE sessions (
  token_hash TEXT PRIMARY KEY,
  seller_id INTEGER NOT NULL REFERENCES sellers(id),
  expires_at TEXT NOT NULL,
  revoked_at TEXT
);
CREATE TABLE till_schema_meta (
  key TEXT PRIMARY KEY CHECK (length(key) BETWEEN 1 AND 64),
  value TEXT NOT NULL CHECK (length(value) BETWEEN 1 AND 256)
);
INSERT INTO "till_schema_meta" VALUES('schema_version','2');
INSERT INTO "till_schema_meta" VALUES('journal','till-audited-history.v1');
INSERT INTO "till_schema_meta" VALUES('encoding','till-cjson.v1');
INSERT INTO "till_schema_meta" VALUES('projection','till-projection.v1');
INSERT INTO "till_schema_meta" VALUES('boundary_schema_version','3');
INSERT INTO "till_schema_meta" VALUES('boundary','till-provisioning-boundary.v1');
INSERT INTO "till_schema_meta" VALUES('provision_plan','till-provision-plan.v1');
INSERT INTO "till_schema_meta" VALUES('disclosure','till-pre-boundary-disclosure.v1');
CREATE TABLE watcher_checkpoints (
  seller_id INTEGER PRIMARY KEY REFERENCES sellers(id),
  tx_hash TEXT CHECK (tx_hash IS NULL OR length(tx_hash) BETWEEN 1 AND 128),
  tx_lt TEXT CHECK (tx_lt IS NULL OR (length(tx_lt) BETWEEN 1 AND 20 AND tx_lt NOT GLOB '*[^0-9]*')),
  updated_at TEXT NOT NULL,
  CHECK ((tx_hash IS NULL) = (tx_lt IS NULL))
);
INSERT INTO "watcher_checkpoints" VALUES(1,'54bf58e740a3a1aca0a464f7995fbaa4f8095884195be003dfb7a0f6172b3e7d','112136878000001','2026-11-25T22:15:38Z');
CREATE UNIQUE INDEX customers_current_username ON customers(username) WHERE username IS NOT NULL;
CREATE INDEX orders_seller_status ON orders(seller_id, status);
CREATE INDEX orders_sync_pending ON orders(seller_id, telegram_sync_pending);
CREATE INDEX payments_order ON payments(order_code) WHERE order_code IS NOT NULL;
CREATE INDEX payments_seller_observed ON payments(seller_id, observed_at);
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
CREATE TRIGGER checkpoints_no_delete BEFORE DELETE ON watcher_checkpoints
BEGIN SELECT RAISE(ABORT, 'checkpoint boundary is permanent'); END;
CREATE TRIGGER checkpoints_no_reset BEFORE UPDATE ON watcher_checkpoints
WHEN NEW.seller_id IS NOT OLD.seller_id OR (OLD.tx_hash IS NOT NULL AND NEW.tx_hash IS NULL)
BEGIN SELECT RAISE(ABORT, 'checkpoint cannot be reset'); END;
CREATE INDEX history_evidence_identity ON history_evidence(network, receiving_account, tx_hash);
CREATE INDEX history_evidence_lt ON history_evidence(network, receiving_account, tx_lt);
CREATE INDEX history_assessments_evidence ON history_assessments(evidence_id);
CREATE INDEX history_batches_seller ON history_batches(seller_id, id);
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
CREATE TRIGGER checkpoints_advance_requires_history_batch BEFORE UPDATE ON watcher_checkpoints
WHEN (NEW.tx_hash IS NOT OLD.tx_hash OR NEW.tx_lt IS NOT OLD.tx_lt) AND NOT EXISTS (
  SELECT 1 FROM history_batches b
  WHERE b.id = (SELECT MAX(id) FROM history_batches WHERE seller_id = NEW.seller_id)
    AND b.expected_tx_hash IS OLD.tx_hash AND b.expected_tx_lt IS OLD.tx_lt
    AND b.head_tx_hash = NEW.tx_hash AND b.head_tx_lt = NEW.tx_lt
    AND (SELECT count(*) FROM history_dispositions d WHERE d.batch_id = b.id) = b.member_count)
BEGIN SELECT RAISE(ABORT, 'checkpoint advancement requires a committed complete history batch'); END;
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
CREATE TRIGGER legacy_unattested_boundary_only_at_migration BEFORE INSERT ON legacy_unattested_boundary
WHEN EXISTS (SELECT 1 FROM boundary_schema_origin)
  OR NEW.receiving_account IS NOT (SELECT wallet_address FROM sellers WHERE id = NEW.seller_id)
  OR NOT EXISTS (SELECT 1 FROM watcher_checkpoints c WHERE c.seller_id = NEW.seller_id
                 AND c.tx_hash IS NEW.checkpoint_tx_hash AND c.tx_lt IS NEW.checkpoint_tx_lt)
BEGIN SELECT RAISE(ABORT, 'legacy unattested boundary is recorded only by the v3 migration'); END;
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
CREATE TRIGGER checkpoints_insert_requires_boundary BEFORE INSERT ON watcher_checkpoints
WHEN NOT EXISTS (
  SELECT 1 FROM provisioning_boundary b
  WHERE b.seller_id = NEW.seller_id AND b.head_tx_hash IS NEW.tx_hash AND b.head_tx_lt IS NEW.tx_lt
    AND (SELECT count(*) FROM pre_boundary_evidence e WHERE e.boundary_id = b.id) = b.row_count)
BEGIN SELECT RAISE(ABORT, 'checkpoint requires the matching complete provisioning boundary'); END;
CREATE TRIGGER payments_canonical_lt BEFORE INSERT ON payments
WHEN length(NEW.tx_lt) > 1 AND substr(NEW.tx_lt, 1, 1) = '0'
BEGIN SELECT RAISE(ABORT, 'logical time must be a canonical decimal string'); END;
CREATE TRIGGER history_evidence_canonical_lt BEFORE INSERT ON history_evidence
WHEN NEW.tx_lt IS NOT NULL AND length(NEW.tx_lt) > 1 AND substr(NEW.tx_lt, 1, 1) = '0'
BEGIN SELECT RAISE(ABORT, 'logical time must be a canonical decimal string'); END;
CREATE TRIGGER history_dispositions_canonical_lt BEFORE INSERT ON history_dispositions
WHEN length(NEW.tx_lt) > 1 AND substr(NEW.tx_lt, 1, 1) = '0'
BEGIN SELECT RAISE(ABORT, 'logical time must be a canonical decimal string'); END;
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
COMMIT;
