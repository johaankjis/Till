Durable schema v3 fixture for the docs/43 audited late-payment allocation correction.
NOT an operator database: no live database was read, copied or migrated to make it.

`stage2_v3.sql` is the `sqlite3.Connection.iterdump()` of a database produced OFFLINE by the
exact deployed release `d196617cadfa7be5e9b7a0238a2fcd4950093461` (schema v3), with
`generate_stage2_v3.py` (run against `git archive d196617 backend docs/references`):

1. d196617 two-phase audited provisioning over the four GENUINE pre-boundary rows of
   `docs/references/f1-testnet-records-2026-11-25/` (boundary head LT 112006266000003);
2. order `TILL-T6VY9DN42UHQ`, 500000000 nano, created 2026-11-25T20:03:10Z, expired 20:13:10Z,
   request and EXPIRED messages delivered through `MockTelegramTransport` (message id 1000);
3. at 2026-11-25T22:15:38Z the d196617 `Watcher` polls a caught-up listing that contains the
   GENUINE payment row `VL9Y50Cj…` LT 112136878000001 (byte-identical to
   `../m6d_r2_toncenter/seller_asc_after_checkpoint.json`) and commits it: payment id 1,
   classification `late`, `order_code` NULL, `referenced_code` `TILL-T6VY9DN42UHQ`.

It reproduces the operator's Stage 2 report facts: schema v3, integrity ok, zero FK
violations, the expired order with no paid/cancelled time, payment 1 (500000000 nano,
chain time 20:04:16Z, observation 22:15:38Z = expiry + 2:02:28), checkpoint LT
112136878000001 / hash 54bf58e7…3e7d, one evidence row (the boundary-head anchor is
pre-boundary history and is never journal evidence).

SYNTHETIC, stated: provisioning wall time 2026-11-25T16:00:00Z (therefore the boundary
digest is 4729c1e6…, not the reported live 6c331a8f…), customer `alex`/1001, Telegram
message identities and the draft id. `legacy_audit_boundary.migrated_at` and
`history_profile_approvals.created_at` are the generator's wall time (release provenance
timestamps, as in any freshly created d196617 file). `user_version` is not part of an iterdump; tests
set `PRAGMA user_version = 3` after loading. `SHA256SUMS` pins both files.
