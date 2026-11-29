# 49. M7B–M7D implementation plan and proposed backend additions

**Status:** M7A design deliverable, pending owner approval. Nothing here is implemented. The manager (Claude Opus 5.5) rewrote it on 2026-11-26 after reviewing Argon's first draft against the code. The draft cited functions, fields, endpoints and limits that do not exist (for example `list_customers_for_seller`, `OrderService`, `/health` watcher fields, `X-Seller-Token`, a 60 s grace window and 6-character codes). Every "today" statement below was checked against the integration baseline `95a2aa3` (runtime `fe29b70`).

Design source: [docs48](48-m7a-native-merchant-design.md). Gestures: [docs47](47-m7a-gesture-capability-matrix.md). Acceptance: [docs50](50-m7a-simulator-acceptance-checklist.md).

## 1. What exists today

| Area | Verified behaviour | Source |
|---|---|---|
| WebSocket commands | `listen_start`, `listen_stop`, `prepare_charge`, `confirm {draft_id}`, `cancel {code}`, `discard_draft`, `request_snapshot` / `request_total`. Anything else returns `error "Unsupported command"`. The first frame authenticates with the session token; tokens never appear in URLs. | `backend/app/main.py:583-647`; `g2-app/src/ws-client.ts:5,369` |
| `prepare_charge` | Takes no parameters. Live mode requires **exactly one** registered customer with a username; simulation uses `alex`. Always proposes **0.5 GRAM**. Stores one per-connection draft id (`secrets.token_urlsafe`). Refused unless the watcher is healthy. | `main.py:595-610` |
| `confirm` | Idempotent by `draft_id`: if an order already exists for that draft it creates nothing, otherwise it creates the order for the stored draft or the voice proposal. Refused unless the watcher is healthy. | `main.py:611-633`; `orders.create_order` `orders.py:585` |
| Snapshot | `type`, `server_time`, `business_date`, `timezone`, `today{count,total_nano}`, `open_orders`, `recent_terminal_orders` (current Asia/Dubai day), `problems`, `simulation`. The runtime adds `watcher{status,last_checked_at}`, `mode`, `voice{live_configured}`. | `orders.py:1201-1283`; `main.py:175-181` |
| Order fields | `code`, `display_ref`, `seller_id`, `customer_id`, `customer`, `amount_nano`, `received_nano` (effective credit, including v5 corrections), `remaining_nano`, `extra_nano`, `status`, `created_at`, `expires_at`, `paid_at`, `cancelled_at`, `terminal_at`, telegram fields | `orders.py:450-472` |
| Reconciliation provenance | `_delayed_confirmation(code)` and `_allocation_correction(code)` exist, but only the Telegram outbox uses them | `orders.py:1303-1321`, `orders.py:1298-1299` |
| Limits | Codes are `TILL-` + 12 characters, shown as `…` + the last 6. TTL is 600 s. Maximum order is 20 GRAM. The R2 delayed-confirmation grace is 24 h. | `schema.sql:45-48`; `orders.py:104-108`; `voice_contracts.py:9`; docs42 |
| Lens text budget | 28 characters per normal line; 34 for a line holding only a handle. Glyph widths are uncalibrated. | `g2-app/src/lens-view-model.ts:56-62` |

**Consequence.** Choosing a customer, choosing an amount, and browsing history across days all need backend additions. Everything else in docs48 can be built in the frontend alone.

## 2. Proposed backend additions (M7C)

These are additive and backward-compatible. They change no schema, trigger, watcher, reconciliation or accounting path. The engine's `create_order` stays the only way to create an order.

**(a) `prepare_charge {customer_id?, amount_nano?}`**
- **No parameters:** exactly today's behaviour.
- **With parameters:**
  - `customer_id` must be registered with this seller in `seller_customers` and have a non-empty username;
  - `amount_nano` must be a decimal string with `0 < amount ≤ MAX_ORDER_NANO`.
  - A missing parameter falls back to today's default for that field only. A present but invalid one is an `error`, never a silent fallback.
- **Draft handling:**
  - The server stores the resolved `{draft_id, customer_id, username, amount_nano}` as the connection's draft and replies with the existing `confirm` frame.
  - `confirm` creates exactly the stored terms; the client cannot change terms at confirm time.
  - A new `prepare_charge`, a `discard_draft` or a `listen_start` replaces or discards the previous draft, as today.
- **No draft expiry.** That would be a separate decision, so none is added.

**(b) `snapshot.customers: [{customer_id, username}]`**
- The seller's registered customers that have usernames, ordered by username.
- No Telegram chat ids, names or other personal fields.
- Bounded to 50 entries. The lens shows at most 20 and directs the seller to the companion beyond that.

**(c) `list_orders {before?, limit?}` → `orders_page {orders, next_before}`**
- Read-only, seller-scoped history across business days, newest first.
- The cursor is the opaque `(created_at, code)` of the last row.
- `limit` is clamped to 1..20. Orders use the existing `_serialize_order` shape, with the Telegram chat and message ids removed.

**(d) `get_order {code}` → `order_detail {order, reconciliation}`**
- Seller-scoped. An unknown code or another seller's order returns `error "Unknown order"`.
- `reconciliation` takes one of these values:
  - `{"kind": "standard"}`;
  - `{"kind": "delayed_confirmation", chain_time, processed_at}` from schema v4;
  - `{"kind": "allocation_correction", chain_time, observed_at, corrected_at}` from schema v5.
- Display only. No command can create, approve or apply a correction; those stay offline operator actions (docs43–44).

Every new command keeps today's authentication, and keeps the "watcher must be healthy" refusal for anything that can lead to an order. Read-only commands (c) and (d) also work while the watcher is unhealthy.

## 3. Staged roadmap

Each stage needs the owner's approval before it starts. It runs in an isolated worktree, is reviewed and integrated by the manager, and is committed locally only. Pushing, merging and deploying are separate approvals.

**M7B — frontend state machine and lens rendering (`g2-app/` only; worker: Claude Opus 5.5)**
1. Screen state machine for the 11 docs48 experiences plus guard states, in `flow-state.ts`.
   - Focus is anchored to stable ids: customer id, preset value, order code.
   - Double tap stays OS exit on every screen; long press and the native menu stay behind off-by-default flags.
2. Lens formatter in `lens-view-model.ts`.
   - Enforce 28 / 34-character lines and the 1/2/2 region line limits, with zero truncation on the confirmation screen. Anything that cannot fit is blocked.
3. Works against the current backend.
   - Without (a)/(b), customer and amount choice show "single customer / 0.5 GRAM only" and history shows today only.
   - Without (c)/(d), detail uses snapshot data. Nothing is synthesised from guesses.
4. Tests: every screen × gesture transition; no navigation path reaches `confirm` without the confirmation screen; snapshot updates don't move focus; longest handle and amount on the confirmation screen.

**M7C — backend additions (a)–(d) (`backend/app/main.py`, `backend/tests/`; worker: Claude Opus 5.5)**
1. Implement (a)–(d) exactly as above, plus the matching `ws-client.ts` wiring.
2. Tests:
   - parameterless compatibility;
   - customer and amount validation;
   - membership and cross-seller isolation;
   - `confirm` creates exactly the prepared terms and stays idempotent per draft;
   - history pagination;
   - reconciliation kinds on the real v4/v5 fixtures (docs42–44);
   - no chat ids exposed;
   - the full regression suite.
3. Deployment, if approved, follows the existing staged ZimaOS runbook pattern with no schema migration.

**M7D — simulator acceptance and live regression (operator on Mac; manager prepares scripts)**
1. docs50 checklist on `evenhub-simulator@0.9.5`, including glyph calibration of the 28/34 budgets.
2. Optional, separately approved probes for long press and the native menu.
3. One approved live testnet charge using a non-default customer or amount, confirming the order terms, Telegram delivery, automatic settlement and totals.

## 4. Invariants carried through every stage

- Navigation never creates, confirms or cancels anything. Orders come only from `confirm` on the confirmation screen; cancellation comes only from the cancel-confirmation screen, whose default focus is "Keep order".
- Explicit customer and amount confirmation is preserved.
- Double tap remains native OS exit.
- No unsupported gesture is bound. Long press and the native menu stay gated until probed.
- The live microphone stays gated off.
- No changes to payment accounting, reconciliation, schema or watcher behaviour.
- No credentials in URLs or logs.
- Physical G2 behaviour remains unverified until hardware is available.
