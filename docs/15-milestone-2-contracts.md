# 15. Milestone 2 implementation contracts

Original pre-hackathon baseline: `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d`.
Milestone 2 starts from clean `6202ede12a48e6452f7b3b81b810e9b85e4a8ab4`, on integration branch `milestone-2/thin-payment-flow`; never merge it into `main` or push during this task. Workers start from the subsequent shared-contract commit, retaining that baseline as ancestor.

## Scope, ownership and execution

- Claude `claudeAgent / claude-opus-5-5`: `backend/app/db.py`, `orders.py`, `schema.sql`, `backend/tests/test_orders*.py`. Own schema/lifecycle/ledger/transactionality, standard-library-only engine. No shared app wiring.
- OpenCode `opencode / openrouter/z-ai/glm-5.3`: `backend/app/payments.py`, `watcher.py`, `telegram.py`, `payment_page.py`, `backend/tests/test_adapters*.py`. Own read-only testnet normalization/polling/links/pages/Telegram transports. Test against a fake EnginePort until the engine commit is integrated; do not write a second engine or edit engine files.
- Antigravity `antigravity / gemini-4-neon`: `g2-app/` frontend and its tests. Preserve existing probe APIs/tests; no production voice/menu bindings. Explicit browser preview uses a mock SDK transport, not a device claim.
- Codex manager: all other files, contracts, Python environment/locks, auth/session/pairing, FastAPI HTTP/WebSocket composition, mock demo endpoints, integration tests, shared docs and local integration commits. No delegated Codex worker, Fable, additional workers, push, deployment, signing or mainnet.

Workers use T3-created isolated worktrees. Only the manager changes shared interfaces. Python prerequisite is project-local `uv venv --seed` with installed `/usr/bin/python3` and no managed interpreter/system packages. `uv` resolves the missing-ensurepip problem without changing system Python. Lock dependencies with `uv pip compile backend/pyproject.toml --python backend/.venv/bin/python --generate-hashes -o backend/requirements.lock`; install into the isolated interpreter. Never commit its venv or credentials.

## Engine contract (synchronous, thread-safe)

Import types from `app.contracts`; implement `app.orders.OrderEngine(database_path, *, clock=None, code_factory=None)`. Clock returns timezone-aware UTC datetime; `.now()` returns it. Default code factory uses cryptographic randomness and DB collision retry. Canonical receiver is raw `workchain:hex`, not a network inference. Use one connection with a reentrant lock, explicit immediate transactions and `check_same_thread=False`. `.transaction()` is a context manager yielding that connection for manager-owned auth/provisioning; `.close()` closes it. Guard all public reads/writes with the same lock. `DomainError` signals expected invalid operations.

Implement documented SQLite schema with additional constraints/triggers where needed to preserve immutable ledger/order-code registry. Enable foreign keys and prevent payment update/delete. The following methods form the shared API:

| Method | Behavior |
|---|---|
| `provision_seller(display_name, wallet_address, seller_id=1)` | Return seller dict; preserve immutable testnet receiver on repeat; reject changed receiver |
| `get_seller(seller_id)` | Seller dict (`id`, `display_name`, canonical `wallet_address`, `network`); error if absent |
| `upsert_customer(seller_id, telegram_id, chat_id, username)` | Customer dict and seller membership; numeric ID is authoritative |
| `create_order(seller_id, customer_id, customer_username, amount_nano, draft_id, ttl_seconds=600)` | One durable order per draft; verify seller membership/current username; repeat with same payload returns same order, changed payload/foreign seller rejects |
| `get_order(code, seller_id=None)` | Full serialized order dict or null; when seller supplied never expose another seller's order |
| `cancel_order(seller_id, code)` | Serialized current order; cancel active only, retain partial funds, never reopen terminal state |
| `expire_orders(seller_id=None)` | Expire due pending/underpaid orders; return number changed |
| `process_batch(seller_id, payments, checkpoint=None)` | Atomically deduplicate/allocate normalized observations, expire by current processing time and advance optional checkpoint; return serialized payment rows; any invalid member rolls back batch |
| `initialize_checkpoint(seller_id, Checkpoint)` | Explicit initial boundary; allow null/null for mock empty history; never silently replace an existing checkpoint |
| `get_checkpoint(seller_id)` | Checkpoint or null if unprovisioned |
| `list_payments(seller_id)` | Immutable ledger evidence with classification and nullable allocation |
| `today(seller_id)` | `{business_date, timezone, count, total_nano}`; Dubai paid-at day; requested amounts only |
| `snapshot(seller_id)` | Shape below, excluding manager-added watcher field |
| `pending_notifications(seller_id)` | Serialized orders needing Telegram sync, including chat/message identity |
| `ack_notification(code, chat_id, message_id, status, received_nano)` | Save delivery identity, clear pending/error only if current status and accepted sum equal sent state |
| `fail_notification(code, error)` | Persist a redacted safe error and pending retry |

Serialized order fields: `code`, `display_ref`, `seller_id`, `customer_id`, `customer` (username), `amount_nano`, `received_nano`, `remaining_nano`, `extra_nano`, `status`, `created_at`, `expires_at`, `paid_at`, `cancelled_at`, `terminal_at`, `telegram_chat_id`, `telegram_message_id`, `telegram_sync_pending`, `telegram_error`. All API nano fields are decimal strings; PaymentObservation uses int, rejects bool/float/negative/overflow. Validate processing batch account/network/time/identity and full-code comment boundaries. Conservative processing-time late rule remains unchanged for `process_batch`; the verified history path applies the M6D-R2 chain-time reconciliation grace ([docs42](42-milestone-6d-r2-history-head-verification.md) §5, schema v4). Clock controls tests.

## Adapter contract

All modules import EnginePort/contracts without importing OrderEngine implementation. HTTP credentials are constructor-injected for future authorized use; mock default never reads existing credentials or makes service calls. Preserve probes unchanged.

- `payments.canonical_address(address) -> str`: checksum-validated friendly or canonical raw address. `payments.payment_links(address, amount_nano:int, code:str) -> dict`: `ton_uri`, `tonkeeper_https`; encode canonical receiver into a valid test-only friendly address for links; validate exact amount and permanent code.
- `payments.normalize_transaction(tx, account, observed_at=None) -> NormalizedTransaction`: accepted with PaymentObservation, known safe skip, or unsupported (blocks checkpoint). Adapt verified fixtures/phase semantics conservatively; do not invent complete target-wallet settlement support. No native/jetton confusion or mainnet fallback.
- `watcher.ToncenterClient.fetch_page(account, limit=20, end_lt=None) -> list[dict]`: fixed testnet HTTPS endpoint, redirects refused before following; bounded timeout/response; explicit limit. No automatic credential discovery. M6D-R2 adds `fetch_account_state(account)` (validated account head or None) and `fetch_page_ascending(account, start_lt, end_lt, limit)` (inclusive bounds), both on the same bounded transport and implemented by `MockChainClient` ([docs42](42-milestone-6d-r2-history-head-verification.md) §3–§4).
- `watcher.MockChainClient`: same fetch API, empty initially; `append_payment(account, amount_nano, comment, chain_time=None) -> dict` fabricates a clearly labelled ordinary receiving transaction chained to previous mock head; no network or real signing. Full fake tx metadata supports the normalizer.
- `watcher.Watcher(engine, client, seller_id=1, page_size=20, max_pages=100)`: `.poll_once()` fetches fixed head then predecessor-bounded pages to stored checkpoint (or zero predecessor for explicit empty history), verifies every hash/LT/account link, normalizes and applies oldest-first batch atomically with captured head checkpoint. Unsupported/gaps/bounds/network failure leave checkpoint and payments unchanged, status `error`; expose `.status` and `.last_checked_at`. Initial mock checkpoint is manager-provisioned null/null; production initial head must be explicitly provisioned. No absent-row-to-latest-head reset. Manager schedules polling via `asyncio.to_thread` in one process.
- `telegram.MockTelegramTransport`: async `send_message(chat_id, text, reply_markup=None) -> dict`, `edit_message(chat_id, message_id, text, reply_markup=None) -> dict`, records `.messages` and `.events`; simulated IDs, no credential/network.
- `telegram.TelegramHTTPTransport(token)`: equivalent API via documented HTTPS Bot API; future authorized only, bounded timeout, safe generic errors, never log token-bearing URLs.
- `telegram.BotAdapter(transport, public_base_url)`: async `.sync_pending(engine, seller_id=1)` sends/edits each pending order request, remainder or Paid receipt in original message; preserves flags/identity and safe failures; no separate paid receipt duplication. `.handle_update(engine, update, seller_id=1)` idempotently upserts customer membership for `/start s_<id>` from verified Telegram update numeric IDs. Manager validates webhook secret before calling.
- `payment_page.render_payment_page(order, seller, public_base_url, *, simulation=False) -> str`: escaped HTML with full code, requested/received/remainder/status, QR (SVG via qrcode allowed) and correct testnet links only while active. Public data excludes username/chat IDs. Prominent simulation banner for unowned fixture receiver. Poll minimal order-status HTTP endpoint; expired/cancelled/paid pages never offer a Pay action.

## Milestone 2 WebSocket/demo contract

Retain `/ws` first-frame authentication (`authenticate` token within five seconds), server-authoritative snapshots and session scoping. Tokens are paired via `POST /pair`; pairing UI is supported in browser development preview and companion WebView. API base defaults to `http://127.0.0.1:8000` in local preview, configurable `VITE_API_BASE_URL` (public origin only, no service keys). In a real companion app supply reachable permitted backend origin/manifest whitelist; no assumption that phone loopback reaches host.

- IDLE tap sends `{type:"prepare_charge"}`: server creates an ephemeral validated hardcoded draft of `500000000` nano to seeded `alex`, sends `{type:"confirm",draft_id,amount_nano:"500000000",asset:"GRAM",customer:"alex",alternatives:[]}`. This replaces voice for M2; audio/listen/parse are not implemented. No order or Telegram side effect until explicit confirmation.
- CONFIRM tap sends `{type:"confirm",draft_id}`; repeat idempotently returns current snapshot. Server schedules Telegram sync after durable creation, then broadcasts authoritative snapshot.
- Other messages: `request_snapshot`, `request_total`, `cancel` with full code, `discard_draft`. No menu/long-press production bindings until hardware validation. Root double-tap calls SDK shutdown mode 1; exit leaves persisted orders pending.
- Snapshot: `{type:"snapshot",server_time,business_date,timezone:"Asia/Dubai",watcher:{status,last_checked_at},today:{count,total_nano},open_orders:Order[],recent_terminal_orders:Order[],problems:Problem[],simulation:boolean}`. Preserve selected full code; extend displayed suffixes to distinguish different full codes across navigation. Problems include unallocated payments, closed partial funds, Telegram delivery failure and explicit offline/watcher error. Public status endpoint returns only documented minimal fields.
- Frontend states: IDLE, CONFIRM, WAITING, PAID (4-second celebration for newly observed transition only), PROBLEM, OFFLINE. On new connection first snapshot must hydrate current state without replaying old celebration; already-paid state should still be inspectable/recognizable as settled (static PAID/result allowed). Reconnect discards unconfirmed draft, preserves full-code selection if present, and reauthenticates with same unexpired token. Show errors rather than guessing.
- Frontend browser preview is explicitly labelled SDK simulation with on-page tap/scroll/exit controls wired to the mock native transport. A demo panel can call authenticated `POST /demo/transactions` with `{code,amount_nano:"500000000"}` to enqueue a raw simulated transfer; response/snapshot flags clearly mark mock. Also provide authenticated `/demo/messages` for the mock Telegram request/receipt log. These routes exist only in explicit default mock mode and cannot initiate real transfers. No auto-payment timer masquerading as chain evidence.
- Manager mock provision uses canonical `0:` + 64 `1` digits as a synthetic unowned receiver, known customer ID/chat ID 1001, seller ID 1, and explicit empty checkpoint. Payment details may be rendered for verification but must say SIMULATION / do not send funds. Never represent a public stranger's wallet as Till-owned.

Manager implements local CLI provision/pairing (hash-only DB storage, generated code displayed only by explicit local command), FastAPI composition, single-process polling/notification/broadcast and combined WebSocket/adapter/engine tests. No existing secrets are read. Live Telegram/wallet/device behavior remains unverified at final handback.

## Integrated runtime clarifications

- First-send Telegram identity comes from the engine's `telegram_chat_id`; `chat_id` is only a test-double compatibility fallback. Terminal edits explicitly clear the Pay keyboard.
- Mock `append_payment` accepts integer Unix seconds for `chain_time`. TON logical times are unsigned 64-bit identifiers, independent of signed 64-bit individual payment limits. Accepted received totals may exceed signed 64-bit and are serialized exactly.
- Mock chain history and mock Telegram message state persist in adjacent `.mock-chain.json` and `.mock-telegram.json` sidecars. Preserve these alongside SQLite. History is persisted before applying a watcher checkpoint; missing history cannot reset an existing checkpoint. These are fabricated demo records, never live evidence.
- The local composition enables mock mode only, uses a 0.5-second poll interval, 600-second order TTL and hardcoded 500000000-nano charge. The environment example lists consumed settings; proposed voice/service credentials are inactive.
- Payment-page polling reloads server-rendered links and QR when an active remainder changes. Already terminal pages expose no Pay action.
- See [implementation evidence and manual gates](16-milestone-2-results.md).
