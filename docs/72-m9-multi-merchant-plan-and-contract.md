# 72. M9 Multi-Merchant Onboarding: plan and implementation contract

**Baseline:** `39e3cb6` (M8C closeout in docs/71). **Branch:** `m9/integration`. **Simulation only.**

**Manager-owned contract files:**
- `backend/app/merchant_contracts.py`
- `g2-app/src/merchant-contract.ts`

Change these only through the manager. A worker that needs a change asks for it and records the request as a deviation.

## 1. What exists today (inspected before design)

The ledger is already **seller-scoped**. M9 extends this model and does not add a parallel merchant table.

| Existing | Scope today |
|---|---|
| `sellers(id, display_name, network, wallet_address UNIQUE, created_at)` | `wallet_address`, `network`, `id` and `created_at` are immutable (trigger). `display_name` is editable. |
| `seller_customers(seller_id, customer_id)` | Membership per seller. One Telegram customer can already belong to many sellers. |
| `orders.seller_id`, `payments.seller_id` | `payments_receiver_matches_seller` and `payments_allocation_eligible[_v4]` already refuse cross-seller allocation. |
| `watcher_checkpoints`, `provisioning_boundary` | One row per seller. `simulation_empty` boundaries are allowed for any number of sellers. Testnet kinds require a pristine single-seller database. |
| `pairing_codes.seller_id`, `sessions.seller_id` | Seller-bound, **but** `Auth.issue_pairing_code` consumes every seller's open codes, and `pair()` only tries the newest open code. |
| Aliases (`voice_aliases.py`) | Already keyed by seller id, outside the database. |

**Single-merchant assumptions to remove:**
1. `main.py` rejects any seller other than 1 (`if seller != 1`) in `seller_for` and in the WebSocket handshake.
2. The runtime has one `Watcher(seller_id=1)` and one `PersistentMockChain` for seller 1's wallet only.
3. The notification failure path uses `pending_notifications(1)`, and `BotAdapter.sync_pending(engine)` defaults to seller 1.
4. `/seller/readiness` uses `boundary_summary(1)`. `/demo/messages` returns **every** merchant's mock Telegram messages.
5. The business day is fixed to Asia/Dubai (`orders._business_bounds`, `assistant_queries`).
6. Telegram `/start s_<seller_id>` only accepts the adapter's own seller id, and seller ids are enumerable.
7. `provision.require_mock_seller` and `_readonly_mock_precheck` assume seller 1, and the CLI `pair` always issues for seller 1.

## 2. Identity model

| Credential | Shape | Stored | Grants | Never grants |
|---|---|---|---|---|
| **Merchant key** | `till_mk_` + 43 urlsafe chars (32 random bytes) | SHA-256 hash only, in `merchant_credentials` | The `/merchant/*` console API for that merchant: profile, onboarding link, issuing a glasses pairing code, revoking glasses sessions | The `/ws` socket, payments, orders, voice |
| **Glasses session** | Unchanged (`token_urlsafe(32)`, 24 h) | Hash in `sessions` | The `/ws` socket and the `/seller/*` and `/demo/*` routes for that merchant | The `/merchant/*` console |
| **Pairing code** | Unchanged (6 digits, 5 min, one use) | Hash in `pairing_codes` with `seller_id` | One glasses session for that seller | — |

**Rules:**
- **Identity comes only from the credential.**
  - Every request derives `seller_id` from the hash lookup of the bearer credential, on every request and on every WebSocket message (existing behaviour).
  - The server ignores any `merchant_id`, `seller_id` or `customer_id` field in a body as a source of identity. A body `customer_id` is only accepted after a membership check against the authenticated seller's roster.
- **Deny by default.** A missing, malformed, unknown, expired or revoked credential gives 401, or close code 4401 on `/ws`. So does a session whose merchant profile is not `active`. The two credential kinds are not interchangeable.
- **Merchant key handling:**
  - The key is returned **once**, in the registration response. A lost key is replaced with the local operator CLI `merchant-key --merchant <id>`, which rotates it (the old hash stops working).
  - The server never logs credentials.
- **Testnet mode is unchanged.**
  - In `testnet-demo` mode, `/merchants/register` returns 404. A live testnet merchant still needs the audited M6D provisioning boundary, which is single-seller by schema. Multi-merchant live provisioning is future work.
  - The deployed M7D service is not touched.
- **Pairing codes per merchant.**
  - Issuing a code consumes only **that seller's** open codes.
  - `pair()` looks the code up by hash among all unconsumed, unexpired codes, so codes for different merchants coexist.
  - The existing global limit of 5 attempts per minute is kept.
  - At most one open code per merchant.
  - Issuance retries on a hash collision with any code (existing behaviour).

## 3. Schema v6: the merchant layer (`schema_v6_merchants.sql`)

The v6 layer follows the existing pattern:
- `SCHEMA_VERSION = 6`;
- a `merchant_schema_origin` record;
- meta rows `merchant_schema_version = "6"` and `merchants = "till-multi-merchant.v1"`;
- one `BEGIN IMMEDIATE` transaction;
- an explicit offline `migrate --backup-verified` for v1..v5 databases (new databases are created at v6);
- `verify_current` requires exactly the v6 object set.

```sql
CREATE TABLE merchant_profiles (
  seller_id INTEGER PRIMARY KEY REFERENCES sellers(id),
  timezone TEXT NOT NULL CHECK (length(timezone) BETWEEN 1 AND 64),   -- IANA name, validated in code
  onboarding_slug TEXT NOT NULL UNIQUE CHECK (length(onboarding_slug) = 12 AND onboarding_slug NOT GLOB '*[^a-z2-9]*'),
  status TEXT NOT NULL CHECK (status IN ('active', 'suspended')),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL                   -- canonical UTC, same GLOB checks
);
CREATE TABLE merchant_credentials (
  seller_id INTEGER PRIMARY KEY REFERENCES merchant_profiles(seller_id),
  key_hash TEXT NOT NULL UNIQUE CHECK (length(key_hash) = 64 AND key_hash NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL, rotated_at TEXT
);
```

**Triggers:**
- profiles cannot be deleted;
- `seller_id` and `created_at` are immutable;
- `onboarding_slug` is immutable (a rotated link is future work);
- credentials cannot be deleted.

**Data rules:**
- Every seller has exactly one profile: the startup check counts both tables.
- New sellers are created together with their profile and, in simulation, their `simulation_empty` boundary and checkpoint, in one transaction.

**Migration (v5 → v6, and v1..v4 via the chain):**
- It creates a profile for **every existing seller**:
  - `timezone = 'Asia/Dubai'`, the current fixed business timezone, so "today" does not shift;
  - `status = 'active'`;
  - a random slug.
- It creates no credential. The existing merchant gets a key later with `merchant-key --merchant 1`.
- **It rewrites no existing row.** A ledger digest over sellers, customers, seller_customers, orders, payments and checkpoints is taken before and after, and must match.
- **Rollback** is restoring the verified backup, the same as v2..v5. Older binaries refuse `user_version = 6`.
- The migration is tested only on synthetic databases. The backend worker writes the full procedure in docs/73 and the manager summarizes it in the M9 kit.

## 4. Wallet and business configuration

**`wallet_address`** (immutable once registered):
- Accepted forms:
  - raw `0:<64 hex>` or `-1:<64 hex>`;
  - a 48-character friendly address that passes the existing `payments.canonical_address` checks (CRC, test-only tag, mainnet-flag refusal).
- It is stored as canonical raw.
- A wallet already used by another merchant gives 409 `wallet_in_use`.
- **Key material is refused, never stored or echoed:**
  - input that looks like a seed phrase (12 or more whitespace-separated words) gives `seed_phrase_refused`;
  - bare 64 or 128 hex characters with no workchain give `private_key_refused`.
  - The message is: *"Till never needs a seed phrase or private key. Enter only your receiving wallet address."*
  - The rejected value never appears in a response, log or exception.
- Changing a wallet means registering a new merchant. Payment history is tied to the receiver.

**`display_name`:** 1–64 printable characters after collapsing whitespace (the existing `provision_seller` rule). It is editable.

**`timezone`:** an IANA name in `zoneinfo.available_timezones()`, at most 64 characters. It is editable. Every business-day bound uses the merchant's timezone:
- snapshot "today";
- `/seller/today`;
- Ask Till TODAY_SALES and "paid today" lines;
- Telegram text where a date is shown.

## 5. HTTP API (simulation mode; all JSON; existing 8 KiB body limit; existing CORS)

The error body is FastAPI's `{"detail": "<message>"}`. Every 4xx except 404 also carries a stable `code` from `MERCHANT_ERROR_CODES`, as `{"detail": {"code": "...", "message": "..."}}`. 401 and 429 keep their existing plain detail for `/pair`.

| Method and path | Auth | Request | Success |
|---|---|---|---|
| `POST /merchants/register` | none (simulation only; 404 in testnet mode); rate limit 5 per 10 min per process, else 429 `rate_limited` | `{display_name, wallet_address, timezone}` | 201 `{merchant: MerchantProfile, merchant_key}` |
| `GET /merchant/me` | merchant key | — | `{merchant: MerchantProfile}` |
| `POST /merchant/profile` | merchant key | `{display_name?, timezone?}`. A `wallet_address` field gives 400 `wallet_immutable`. | `{merchant: MerchantProfile}` |
| `POST /merchant/pairing-code` | merchant key | `{}` | `{pairing_code, expires_at}` |
| `POST /merchant/sessions/revoke` | merchant key | `{}` | `{revoked: <int>}` |
| `POST /pair` | none (existing) | `{pairing_code}` | Existing `{session_token, expires_at}` **plus** `merchant: MerchantSummary` |
| `POST /session/logout` | glasses session | `{}` | `{ok: true}`. Revokes **only this session**; the socket closes 4401 on its next message. |
| `GET /seller/today`, `GET /seller/readiness`, `GET /demo/messages`, `POST /demo/transactions` | glasses session | unchanged | Scoped to the session's merchant. `/demo/messages` only returns messages for this merchant's orders and onboarding chats. |

```text
MerchantProfile = {
  id, display_name, wallet_address (canonical raw), wallet_short ("0:abcd…wxyz"),
  timezone, status, onboarding_payload ("m_<slug>"),
  onboarding_link ("https://t.me/<bot>?start=m_<slug>" | null when no bot username is configured),
  created_at
}
MerchantSummary = { id, display_name, wallet_short, timezone }
```

**Snapshot (`/ws`):**
- It adds `merchant: MerchantSummary` for the session's merchant.
- `capabilities` gains `"merchants"`.
- The watcher status shown is **this merchant's** watcher.

## 6. Telegram onboarding (existing bot; no new bot)

- **One bot, per-merchant deep links.**
  - `https://t.me/<bot>?start=m_<slug>`, where the slug is 12 random characters from `[a-z2-9]`, unguessable and not enumerable.
  - The bot username comes from config (`TILL_TELEGRAM_BOT_USERNAME`). When it is unset, only the payload is shown.
- `handle_update` resolves `m_<slug>` to an **active** merchant and upserts `seller_customers(seller, customer)` idempotently. This is the existing upsert, now with a resolved seller.
- **Legacy:** `s_1` keeps working for seller 1 only (already-printed links). Any other `s_<n>` is ignored, so ids are not enumerable.
- **One customer, many merchants:**
  - The customer row stays global (Telegram identity). Joining a second merchant adds a second membership.
  - Rosters, orders, payment requests and Ask Till only ever show the authenticated merchant's members.
  - The customer's Telegram request names the merchant (`Pay 3 GRAM to <display_name>`, already in the composed text).
- **Simulation:**
  - The webhook stays disabled.
  - The local CLI `telegram-start --payload m_<slug> --telegram-id N --username U` runs the **same** `handle_update` code with a synthetic private-chat update. It works only on a mock database.

## 7. Payment routing and reconciliation

- **One `Watcher` per active merchant,** each with its own checkpoint and boundary (existing per-seller design).
  - The runtime polls every active merchant in each cycle, serialized on the existing one-thread executor.
  - Health is **per merchant**. Charges for merchant A are gated only by A's watcher status.
  - A storage or integrity `fault` still latches globally, which is fail-safe.
- **The mock chain is multi-account:**
  - one persisted history per receiving account;
  - the existing single-account file loads as that account's history;
  - `/demo/transactions` appends to the **session merchant's** wallet only.
- **Cross-merchant isolation:**
  - A payment to merchant B's wallet whose comment carries merchant A's order code **never** allocates to A's order. It is classified for B (`unknown_code`), and the schema triggers already enforce this.
  - Each merchant's reconciliation, late, after-paid and correction logic stays seller-scoped.
- **Notifications:**
  - Notifications run for every merchant.
  - A failure marks only that merchant's orders.
- **Unchanged:**
  - idempotency (`draft_id UNIQUE`, the order-code registry, tx hash/lt uniqueness per receiver);
  - noncustody (Till only watches receiving addresses);
  - Prepare → confirm card (Discard focused) → Send.

## 8. Glasses, voice and the S-1 safety fix

- **Pairing binds the glasses to one merchant.**
  - The lens Home header and System Status show the merchant display name (truncated to the existing title budget).
  - The companion shows "Paired to <name> · <wallet_short> · <timezone>".
- **Switching merchants:**
  - The companion "Switch merchant" action calls `/session/logout`, deletes the stored token and closes the socket.
  - The frontend clears **all** session state: snapshot, unconfirmed draft and hub form, Ask Till context and answer, history and detail caches, voice state, capture stats and selected order. It then returns to Unpaired.
  - Defensive rule: if a snapshot arrives whose `merchant.id` differs from the one the client state was built on, the client does the same full reset before rendering.
- **The server side needs no extra merchant state.** Assistant context, drafts and voice state are already per connection, and a new merchant means a new token and connection. The backend also validates any `listen_start.context.customer_id` against the authenticated merchant's roster and drops it if it is not a member.
- **Ask Till** is otherwise unchanged. Queries and aliases are scoped to the session merchant. TODAY_SALES uses the merchant timezone.
- **S-1 (the docs/70 I-1 residual; model-independent):** the backend emits an amount-only proposal, which the client merges onto the shown customer, **only for a pure correction**.
  - **Pure correction:** every normalized transcript token is in `CORRECTION_VOCAB` (number words, digits and decimal point, units, and correction and filler words such as *actually, make, that, it, change, to, instead, no, sorry, please, the, amount, okay, um, uh, wait, set, charge*). `bill` and `invoice` are deliberately excluded because they double as names.
  - **Anything else** with no resolved customer becomes a clarification that keeps the amount:
    - `UNKNOWN_CUSTOMER` with `heard`, when a name-like token exists;
    - otherwise `MISSING_CUSTOMER`.
  - It never inherits `client_customer` or `pending_customer`.
  - Required regression cases, each with the model leaving every name field null:
    - "Carol, five grams";
    - "five grams Carol";
    - "charge um carol five grams";
    - "charge customer carol five grams";
    - "charge bill five grams".
  - "Actually, make that five", "change it to five grams" and "make it one gram" must still merge.
  - Add a property test: random insertion of a non-vocabulary token into a pure correction never yields an amount-only proposal.
- **No microphone redesign** in M9.

## 9. Local operator CLI (kit) and fixtures

| Command | Purpose |
|---|---|
| `python -m app.cli migrate --backup-verified` | Existing command, now ending at v6 |
| `python -m app.cli register-merchant --name N --wallet W --timezone TZ` | Mock database only. Prints the merchant key once, or writes it to `--key-file` with mode 0600. |
| `python -m app.cli merchant-key --merchant ID [--key-file F]` | Mock database only. Rotates the key. |
| `python -m app.cli pair [--merchant ID]` | Default 1 (existing behaviour) |
| `python -m app.cli merchants` | Lists id, name, `wallet_short`, timezone, status and onboarding payload. **No keys.** |
| `python -m app.cli telegram-start ...` | See §6 |
| `python -m app.demo_fixtures --two-merchants` | Idempotent and mock-only. Keeps merchant 1 and its roster, and adds merchant 2, "Noor Bakery (SIMULATION)", with synthetic wallet `SYNTHETIC_RECEIVER_2` and timezone `Europe/London`. Membership: shared customers `alex` (1001) and `maria_santos` (via the real `telegram-start` path using merchant 2's slug), plus `lina_k` only for merchant 2. |

## 10. Work split and file ownership

| Owner | Model | Files |
|---|---|---|
| Manager | `claudeAgent` / `claude-opus-5-5` | The two contract files, docs/71, 72 and 75, `docs/README.md`, integration, the kit (`/home/node/artifacts/till-m7b-sim`) |
| Backend worker | `claudeAgent` / `claude-opus-5-5` | `backend/**` except `merchant_contracts.py` and `assistant_contracts.py`; `docs/73-m9-backend-notes.md` |
| Frontend worker | `opencode` / `openrouter/z-ai/glm-5.3` | `g2-app/**` except `merchant-contract.ts` and `assistant-contract.ts`; `docs/74-m9-frontend-notes.md` |
| Reviewer | `antigravity` / `gemini-4-argon` | Read-only review of the exact integrated commit |

**Frontend scope** (built against this contract with mocked HTTP and WebSocket; the manager wires real-backend integration tests at integration):
- **Companion "Merchant" section:**
  - a Register form (name, wallet, timezone defaulting to `Intl…resolvedOptions().timeZone`, with the seed-phrase warning shown permanently);
  - the one-time key display (copy, plus "I have saved it");
  - "Use merchant key" to issue a pairing code and pair this companion, or show the code for another device;
  - the onboarding link and payload;
  - "Switch merchant".
- **Key handling:** the merchant key is held **in memory only**. It is never in storage, the URL, logs or the DOM after it is dismissed. Input fields are cleared on submit, the same way the pairing code is.
- **Lens:** the merchant name on the Home header and System Status, and the full reset on merchant change (§8).

## 11. Acceptance (two synthetic merchants)

1. Both merchants register and pair independently. Merchant 2 registers through the companion; merchant 1 is migrated and paired by the CLI.
2. Each merchant sees only their own customers, orders, payments, history and detail. Cross-merchant `get_order` or `cancel` on the other merchant's code returns "Unknown order".
3. The same customer (`alex`) is a member of both, and each merchant can charge them.
4. Ask Till TODAY_SALES returns each merchant's own total, in its own timezone.
5. Mock payments reconcile to the correct merchant. A foreign code never allocates.
6. Unauthorized access is denied:
   - no token;
   - a bad token;
   - a merchant key used on `/ws`;
   - a session used on `/merchant/*`;
   - a revoked or logged-out session;
   - a suspended merchant;
   - a body `seller_id`, `merchant_id` or foreign `customer_id`.
7. Switching merchants clears context and drafts, on both the frontend and the server connection.
8. A synthetic v5 single-merchant database migrates to v6 with an identical ledger digest. The old binary refuses v6. Restoring the backup works.
9. M8C still works: the offline bench gives the same results as docs/70, and Ask Till acceptance A-1..A-18 still passes.
10. Backend tests, frontend tests, typecheck and build pass.

## 12. Restrictions

Simulation only:
- no paid AI calls (offline bench and mocked transports only);
- the US$5 cap is unchanged;
- no real transactions;
- no production migration;
- no deployment, push or merge;
- the M7D live deployment is unchanged;
- no Fable.
