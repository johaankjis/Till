# 73. M9 backend notes (worker)

**Branch:** `m9/backend` from `a013d4e` (docs/72 contract, on `m9/integration`). Local commits only; nothing pushed,
merged or deployed. **Simulation only:** no network, no paid API call (OpenRouter, Deepgram, Anthropic, Telegram, TON),
no real transaction, no key or secret file read. `backend/app/merchant_contracts.py` and
`backend/app/assistant_contracts.py` are unchanged (imported only).

## 1. What changed, per contract section

### §2 Identity (`app/auth.py`, `app/merchants.py`)

| Item | Implementation |
|---|---|
| Merchant key | `merchants.new_key()` = `till_mk_` + `token_urlsafe(32)` (51 chars). Only `sha256` hex is stored (`merchant_credentials.key_hash`). `Auth.authenticate_merchant(key)` checks the exact shape, then the hash, then `status = 'active'` (`unauthorized` / `merchant_inactive`, both 401). |
| Glasses session | Unchanged shape. `Auth.authenticate(token)` now joins `merchant_profiles` and requires `active`; a token starting with `till_mk_` is refused before any lookup. The two kinds are never interchangeable (shape, prefix and table all differ). |
| `seller != 1` | Removed from `seller_for` and the `/ws` handshake. Identity comes only from the credential, on every request and every socket message (existing per-message check). |
| Pairing codes | `issue_pairing_code(seller)` consumes only that seller's open codes (≤ 1 open code per merchant) and refuses an inactive merchant. `pair()` looks the code up **by hash** among all unconsumed, unexpired codes; a suspended merchant's code pairs nothing. The global limit of 5 attempts/minute is unchanged. See D-2 for wrong-code counting. |
| Logout / revoke | `Auth.logout(token)` revokes only that session; `revoke_all(seller)` returns the count. Both routes also close the affected live sockets with 4401 immediately (they would otherwise close on their next message). |
| Logging | Nothing new is logged. Error messages are fixed strings; no credential, key, wallet field or pairing code appears in any response error, log or exception. |

### §3 Schema v6 (`app/schema_v6_merchants.sql`, `app/db.py`)

- `SCHEMA_VERSION = 6`, `MIGRATABLE_VERSIONS = (1, 2, 3, 4, 5)`, meta rows `merchant_schema_version = "6"` and
  `merchants = "till-multi-merchant.v1"`; `verify_current` requires exactly the v6 object set (same `_verify_layers`
  pattern), re-verifies the v5 correction layer, the immutable `merchant_schema_origin` record (digest recomputed),
  **exactly one profile per seller** (counts both tables and the join) and that every profile time zone is valid.
- Tables exactly as docs/72 §3, plus `merchant_schema_origin` (origin, from/to version, rule version, default time zone,
  `profiles_created`, the pre-layer `ledger_digest`, source version, time, digest). Triggers: profiles not deletable;
  `seller_id`, `created_at`, `onboarding_slug` immutable; credentials not deletable; credential `seller_id`/`created_at`
  immutable and a new `key_hash` only together with `rotated_at` (a rotation); origin immutable.
- `_apply_merchant_layer` (one `BEGIN IMMEDIATE` with every earlier layer and `user_version`): DDL, meta, one profile
  per existing seller (`Asia/Dubai`, `active`, random slug), **no credential**; it computes
  `db.merchant_ledger_digest` (every column of every row of sellers, customers, seller_customers, orders, payments,
  watcher_checkpoints, in primary-key order) before and after and raises `SchemaError` (rollback) if they differ.
- New sellers get their profile in the same transaction: `provision_seller`, `provision_boundary` (testnet audited
  path) and `register_merchant` (simulation: seller + profile + optional credential + `simulation_empty` boundary +
  null checkpoint, one transaction).

### §4 Wallet and business configuration

- `merchants.validate_wallet`: ≥ 12 whitespace words → `seed_phrase_refused`; bare 64/128 hex (optional `0x`) →
  `private_key_refused` (both with `KEY_MATERIAL_MESSAGE`, checked **before** any other parsing); raw `0:`/`-1:` + 64
  hex → lowercase; 48-char friendly → `payments._decode_friendly` + `payments.canonical_address` (CRC) **and** a
  test-only tag (mainnet tags refused) → canonical raw; anything else `invalid_wallet`. A wallet used by any seller →
  409 `wallet_in_use`. The wallet is immutable (`wallet_immutable`; the v1 trigger also forbids it).
- `display_name`: the existing `provision_seller` rule. `timezone`: `zoneinfo.available_timezones()`, ≤ 64 chars.
- Business day: `orders._business_bounds(now, tz)` and `orders.merchant_zone(conn, seller)`; used by the snapshot
  (`business_date`, `timezone`, `today`, terminal/problem windows), `/seller/today`, Ask Till `TODAY_SALES` and the
  `CUSTOMER_STATUS` "Paid today" line. Seller 1 (migrated, `Asia/Dubai`) is unchanged: the migrated v5 file gives the same
  `today`, business date, time zone and open orders as the old binary computed (`test_m9_schema_v6`).

### §5 HTTP API (`app/main.py`)

| Route | Notes |
|---|---|
| `POST /merchants/register` | 404 in testnet-demo. Rate limit 5 / 600 s per process, counted before parsing (429 `rate_limited`). Allowed fields `display_name, wallet_address, timezone`; anything else 400 `unsupported_field`. 201 `{merchant: MerchantProfile, merchant_key}`. Runs one poll cycle so the new merchant's watcher is healthy at once. |
| `GET /merchant/me`, `POST /merchant/profile`, `POST /merchant/pairing-code`, `POST /merchant/sessions/revoke` | Merchant key only. Profile edits broadcast a fresh snapshot to paired glasses. |
| `POST /pair` | Adds `merchant: MerchantSummary`. 401/429 keep their plain detail. |
| `POST /session/logout` | Glasses session only; revokes only that session. |
| `/seller/today`, `/seller/readiness`, `/demo/messages`, `/demo/transactions` | Session merchant only: readiness uses that merchant's watcher status and `boundary_summary(seller)`; `/demo/messages` returns only messages (and send/edit events) whose message id belongs to this merchant's orders; `/demo/transactions` only pays the session merchant's own order, to its own wallet. |
| Snapshot | Adds `merchant` (MerchantSummary) and capability `"merchants"`; `watcher.status` is this merchant's. |

Error bodies on the merchant routes and `/session/logout`: `{"detail": {"code", "message"}}` with codes from
`MERCHANT_ERROR_CODES` (see D-1 for the pre-existing routes).

### §6 Telegram (`app/telegram.py`, `app/config.py`, `app/provision.py`)

- `handle_update` parses the payload with `merchants.parse_onboarding_payload`: `m_<12 of [a-z2-9]>` →
  `engine.merchant_by_slug` (active only); `s_1` → seller 1 (refused if seller 1 is not active); any other `s_<n>`,
  unknown or suspended slug → ignored. The existing idempotent `upsert_customer` does the rest; one global customer
  row, one membership per merchant.
- `TILL_TELEGRAM_BOT_USERNAME` (optional, validated, `@` stripped) → `onboarding_link`; unset → `null`.
- `provision.telegram_start(...)` builds a synthetic private-chat `/start <payload>` update and runs the **real**
  `BotAdapter.handle_update` (used by the CLI and the fixture). The webhook stays disabled in simulation.
- Request text already names the merchant (`Pay … GRAM to <display_name>`). Telegram texts show only explicit UTC chain
  times, no business date, so no time-zone change was needed there.

### §7 Payment routing (`app/main.py`, `app/mock_state.py`)

- `Runtime.watches`: one `MerchantWatch` (watcher + its own health) per **active** merchant, synced at every poll
  (new merchants added, suspended ones dropped; never one that is being polled). `poll()` polls all of them serially on
  the existing one-thread executor (seller 1 first). Health (`watcher_status_for`, `watcher_detail_status_for`,
  `watcher_diagnostics(seller)`) is per merchant; charges (`listen_start`, `prepare_charge`, `confirm`) are gated by
  the session merchant's status only. A non-transient (storage/integrity) failure of any watcher still latches the
  global `fault` (all merchants `error`). Compatibility views (`rt.watcher`, `rt.watcher_status`, `_last_poll_ok`, …)
  map to the primary merchant (seller 1), so every pre-M9 runtime test is unchanged.
- `PersistentMockChain(path, primary, accounts=())`: one history per receiving account. The file keeps `account`/`rows`
  for the primary (seller 1) exactly as before, so an existing file loads unchanged and an older binary still reads
  it; other accounts go under `accounts`. Histories of accounts not watched by this process are preserved on save.
- Notifications run for **every** merchant; an exception escaping one merchant's sync marks only that merchant's pending
  orders and the first error is re-raised after all merchants were attempted (existing latch rules apply).
- Unchanged: idempotency, the order-code registry, tx hash/lt uniqueness per receiver, noncustody, Prepare → confirm →
  Send. Isolation is proven end to end: a payment to B's wallet carrying A's code is recorded for B as `unknown_code`
  and never touches A's order (the v1 triggers already forbid it).

### §8 Voice / Ask Till (`app/assistant.py`)

- `listen_start.context.customer_id` was already validated against the connection's roster (`VoiceConnection.customers`
  is seller-scoped); now covered by a two-merchant test (a merchant-1-only customer is dropped for merchant 2).
  Aliases (`AliasStore.for_seller`) and queries are scoped; tested over the socket.
- **S-1:** `assistant.is_pure_correction(text)` — every `normalize`d token is in `CORRECTION_WORDS`, `NUMBER_WORDS`,
  `{gram, grams, g}` or all digits. In `_decide_charge`, an amount without a resolved customer becomes an amount-only
  proposal **only** for a pure correction; otherwise it is `UNKNOWN_CUSTOMER` (with `heard` = the first name-like token:
  not vocabulary, filler, pronoun, action or navigation word, alphabetic, ≥ 2 letters, with closest roster picks) or
  `MISSING_CUSTOMER`, keeping the amount (`pending_amount`) and never using `client_customer`/`pending_customer`.
  Verified against the old code: all five required phrases gave an amount-only proposal at `a013d4e`; now all are
  clarifications. No microphone change.

### §9 CLI and fixtures (`app/cli.py`, `app/demo_fixtures.py`, `app/provision.py`)

`register-merchant`, `merchant-key`, `telegram-start` (mock databases only: the existing read-only precheck that
seller 1 is the synthetic receiver, before any write), `merchants` (no keys or hashes), `pair --merchant ID` and
`revoke --merchant ID` (default 1). Keys are printed once, or written to a **new** `--key-file` with mode 0600 (an
existing path is refused). `python -m app.demo_fixtures --two-merchants [--key-file F]` is idempotent and mock-only
(merchant 2 "Noor Bakery (SIMULATION)", `Europe/London`, `SYNTHETIC_RECEIVER_2 = "0:" + "2"*64`; memberships through
the real start path, §6). `migrate --backup-verified` now ends at v6 and prints the merchant-layer digest check.

## 2. Tests

| Suite | Result |
|---|---|
| Baseline at `a013d4e` | 1691 passed, 87 subtests |
| Final `cd backend && python -m pytest -q` | **1826 passed**, 87 subtests, 0 failed (1 existing Starlette deprecation warning) |
| New files | `test_m9_schema_v6.py` 23, `test_m9_multi_merchant.py` 46, `test_m9_s1_safety.py` 66 (135 new tests) |

Existing tests changed only where the contract changes them: v5 → v6 version/"Schema v6 ready"/future-version (7)
assertions in four migration suites, the pinned CLI command list (still no record/profile/approve/skip/reset
command), the capability list (`+ "merchants"`), and the scoped-adapter Telegram test (`s_2` is now ignored, §6).

docs/72 §11 coverage (backend-observable): 1 register/pair (console registration; CLI-path pairing of merchant 1;
migration in `test_m9_schema_v6`), 2 isolation incl. cross-merchant `get_order`/`cancel`/`list_orders`/detail and
`/demo/transactions`, 3 shared `alex` charged by both, 4 `TODAY_SALES` per time zone (Dubai 28 Nov vs London 27 Nov
at 21:00 UTC), 5 reconciliation and the foreign-code case, 6 every unauthorized case (none, bad, key on `/ws` and
`/seller/*`, session on `/merchant/*`, logged out, revoked, suspended, body `seller_id`/`merchant_id`, foreign
`customer_id`, foreign context customer), 7 server side (logout closes the socket; context is per connection),
8 migration/old binary/restore, 9 the bench (§4) and every existing M8C Ask Till backend suite (`test_m8c_*`)
unchanged and passing (A-1..A-18 itself is not a backend test list in this repository; the manager runs it on the
kit), 10 this table.

## 3. Migration and rollback procedure (v1..v5 → v6)

1. **Stop Till** (the service and anything that opens the database).
2. **Back up** the whole database with SQLite's backup API (not a file copy of a live WAL database), e.g.
   `sqlite3 till.db ".backup 'till.db.v5-backup'"`. In simulation also copy `till.db.mock-chain.json` and
   `till.db.mock-telegram.json` (the mock chain and outbox the checkpoint refers to).
3. **Verify the backup:** `sqlite3 till.db.v5-backup "PRAGMA integrity_check"` → `ok`;
   `PRAGMA user_version` → the old version (5); and the same ledger as the live file, e.g.
   from `backend/`,
   `python -c "import sqlite3,sys; from app import db; c=sqlite3.connect(sys.argv[1]); print(db.merchant_ledger_digest(c))" till.db.v5-backup`
   prints the same digest as for `till.db`. Optionally restore it to a scratch path and open it with the old binary.
4. **Migrate:** `cd backend && python -m app.cli migrate --backup-verified --database till.db`. It runs in one
   `BEGIN IMMEDIATE`; it prints `Schema v6 ready (… merchant layer migrated_v5)`, the profile count and the merchant
   ledger digest before/after with `(identical)`. Any difference aborts the transaction (the file stays v5).
5. **Start the new binary** and issue the merchant console key for the migrated merchant:
   `python -m app.cli merchant-key --merchant 1 --key-file ./m1.key` (mock database) — the migration creates no key.
6. **Rollback** (if needed): stop Till; delete `till.db`, `till.db-wal`, `till.db-shm` (and `-journal`); copy the
   verified backup to `till.db` (and the two mock JSON files in simulation); start the **old** binary. Never drop the
   v6 tables instead. The old binary refuses `user_version = 6` (`SchemaError: unsupported schema version 6`), and the
   new binary refuses the restored v5 file until `migrate --backup-verified` is run again.

All of this is exercised on synthetic databases only: synthetic v1..v4 files (one and two sellers), real v5 files
produced by the pre-M9 code (`git archive a013d4e`, run in a subprocess), the old binary refusing v6 (open and
migrate), a backup-API backup verified then restored and reopened by the old binary, an interrupted and a hard-killed
migration, and a ledger drift that aborts the layer.

## 4. Offline bench (`python -m app.voice_bench_stacks --offline --quiet`, ledger in a scratch path)

Identical to docs/70 before and after the S-1 change (only mocked timings/costs differ): eval set v4, 183 cases;
**A/B/C 100%** intent and fields; D 92.3% (the same 14 mismatches); Ask Till query 14/14 and clarify 10/10 on every
stack; **old-customer leaks 0**; **0.0% false proposals and false navigations**; **0 request-check violations**.
Delta: none.

## 5. Deviations

| # | Deviation | Reason |
|---|---|---|
| D-1 | The coded error body (`{"detail": {code, message}}`) is used on the new routes (`/merchants/register`, `/merchant/*`, `/session/logout`). The pre-existing `/seller/*`, `/demo/*` and `/orders/*` keep their plain-string `detail` (as `/pair` does by contract). | Backward compatibility with existing clients and tests; most existing 4xx (e.g. bad `amount_nano`) have no fitting code. **Manager:** say if `/seller/*` and `/demo/*` 401s must also carry `unauthorized`. |
| D-2 | A wrong pairing code counts one failed attempt against **every** open code; any code reaching 5 is burned (previously: the single newest code). | After the hash lookup a wrong guess cannot be attributed to one merchant; this keeps each code's "≤ 5 wrong guesses" bound. Side effect: someone who can reach `/pair` can burn all open codes with 5 guesses (already the global per-minute limit); codes are re-issued from the console. **Manager:** alternative is dropping per-code counting and relying on the global limit. |
| D-3 | Merchant routes **refuse** unknown body fields (incl. `seller_id`, `merchant_id`, `customer_id`) with 400 `unsupported_field` instead of silently ignoring them. WebSocket commands still ignore body identity fields (tested). | Fail-closed; `unsupported_field` is in the contract's code list. |
| D-4 | With more than one watched merchant, the shared poll backoff treats a cycle as successful when **any** merchant polled healthily (single merchant: unchanged). | Otherwise one failing merchant's backoff (up to 20 s) could exceed `stale_after` (18 s at a 1 s interval) and turn healthy merchants stale, contradicting per-merchant gating. Per-merchant status itself is never relaxed. |
| D-5 | `BotAdapter.handle_update(..., seller_id)` keeps the parameter for compatibility but the payload now selects the merchant; the old `s_2`-for-a-scoped-adapter unit test now asserts "ignored". | docs/72 §6 (only `s_1` is legacy). |
| D-6 | In testnet-demo only seller 1 is ever watched. | The audited boundary is single-seller; registration is 404 there. |
| D-7 | Parameterless `prepare_charge` in simulation uses `alex` (1001) only if alex is a member of the session merchant; otherwise the existing "exactly one customer" rule. | A new merchant without alex would otherwise hit a foreign-key failure. |
| D-8 | No HTTP or CLI command suspends a merchant; `OrderEngine.set_merchant_status` is an engine/test seam. | The contract defines none. **Manager:** add a CLI `suspend`/`activate` if the kit needs it. |
| D-9 | `db.SOURCE_VERSION` is now `till-backend m9 multi-merchant v6` (recorded only in new origin/boundary rows). | Provenance of rows written by this release. |
| D-10 | The v6 origin record also stores `default_timezone`, `profiles_created` and the pre-layer `ledger_digest`. | Makes the "no row rewritten" check auditable after the fact. |
| D-11 | S-1 unit words are `{gram, grams, g}`; the name-like token for `heard` excludes action words, so "charge bill five grams" gives `MISSING_CUSTOMER` (no `heard`) rather than `UNKNOWN_CUSTOMER` "Bill". | Both are clarifications that keep the amount (the contract's "else MISSING_CUSTOMER" branch); "bill" stays out of the correction vocabulary as required. |
| D-12 | The Ask Till "Business day … (City)" line uses the merchant zone's last path segment (`_` → space), passed through the line fitter. Dubai output is unchanged. | Per-merchant time zone. |
| D-13 | `/demo/messages` events are filtered by message id; a failed first send has no message id and is shown to no merchant. | It cannot be attributed without leaking a shared customer's chat to the other merchant. |
| D-14 | Registration runs one poll cycle before responding; logout and revoke close live sockets immediately. | The new merchant is `healthy` at once; a switched-away session cannot keep a socket open. |
| D-15 | The two-merchant fixture also adds `maria_santos` (synthetic id 1006) to merchant 1 through the legacy `s_1` start, so she is genuinely shared; `lina_k` uses synthetic id 1009. | docs/72 §9 calls her a shared customer; merchant 1's demo roster did not contain her. |
| D-16 | If the host has no time-zone database, only `Asia/Dubai` and `UTC` are valid (fixed offsets). | Otherwise startup would refuse every migrated profile on such a host. |

**Contract changes requested from the manager:** none are required to build or integrate. Decisions requested:
D-1, D-2, D-8. Optional: add `SYNTHETIC_RECEIVER_2` and the fixture Telegram ids to `merchant_contracts.py` if the
frontend or kit needs them (they live in `app/provision.py` today).

## 6. Not done / open risks

- **Not done:** no frontend or kit change (out of scope); no real-database migration (synthetic only, by contract); no
  merchant suspension command (D-8); no rotation of onboarding slugs (immutable by contract).
- **Global fault latch:** an integrity fault in one merchant's watcher stops charges for all merchants (fail-safe, as
  specified).
- **Rate limits are per process and in memory** (registration and pairing); a restart resets them and several worker
  processes would multiply them. Till runs one process today.
- **Mock sidecar files:** a database rollback without restoring `*.mock-chain.json` makes the restored checkpoint older
  than the mock chain; the old binary would then re-ingest the newer mock rows (simulation only). The procedure in §3
  backs them up.
- **Polling cost grows with merchants:** each cycle polls every active merchant serially (fine for simulation; live
  multi-merchant polling is future work).
- **Pairing-code burning (D-2)** is a cross-merchant availability nuisance, not a confidentiality issue.
- The merchant key is a long-lived bearer secret held by the companion in memory; a leaked key can issue pairing codes
  and revoke sessions for that merchant (never payments). Rotation: `merchant-key --merchant ID`.
