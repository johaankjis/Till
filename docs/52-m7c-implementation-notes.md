# 52. M7C implementation notes: merchant protocol additions and capable client

**Status:** M7C implemented in `backend/` and `g2-app/`. Committed locally; not pushed, merged or deployed. No schema, migration, trigger, watcher, reconciliation, payment-allocation, accounting, authentication or Telegram-delivery change. Nothing was run against a live server, ZimaOS, Toncenter, Telegram or the Mac simulator.

Spec: [docs49](49-m7b-m7d-implementation-plan.md) §2 (a)–(d), §3 M7C, §4. Screens: [docs48](48-m7a-native-merchant-design.md) 3, 4, 7, 8 (8B/8C). M7B client: [docs51](51-m7b-implementation-notes.md). Wire reference: [docs08](08-api-reference.md).

Owner-approved scope:
1. Selecting one of several registered customers.
2. Preset and custom charge amounts.
3. Server-validated charge drafts.
4. Paginated history across business days.
5. Read-only settlement and audit details.

## 1. What was built

| File | Change |
|---|---|
| `backend/app/main.py` | `prepare_charge {customer_id?, amount_nano?}`, `list_orders`, `get_order`; per-connection draft now stores `{draft_id, customer, amount}`; opaque history cursor; `snapshot.customers` + `snapshot.capabilities` in `Runtime.snapshot` (initial, broadcast and `request_snapshot` all go through it). |
| `backend/app/orders.py` | Read-only engine methods: `customer_roster`, `roster_customer`, `list_orders_page`, `order_detail` (constants `ROSTER_LIMIT=50`, `HISTORY_PAGE_DEFAULT=10`, `HISTORY_PAGE_MAX=20`). `create_order` is untouched and remains the only order-creation path. |
| `backend/app/provision.py` | `DEMO_CUSTOMERS` and `add_demo_customers` (mock-only roster). |
| `backend/app/demo_fixtures.py` (new) | `python -m app.demo_fixtures --database <path>` (see §5). |
| `backend/tests/test_m7c_merchant_protocol.py` (new) | 90 tests (§6). |
| `g2-app/src/types.ts` | `PrepareChargeCommand`, `list_orders` / `get_order` commands, `OrdersPageMessage`, `OrderDetailMessage`, `OrderReconciliation`, `snapshot.capabilities`. |
| `g2-app/src/ws-client.ts` | Strict parsing of `orders_page` / `order_detail`, dispatched only after authentication (`onOrdersPage`, `onOrderDetail`). |
| `g2-app/src/flow-state.ts` | `hasBackendCapability`; `requestPrepareCharge(params?)` refuses params without the capability or when malformed; `requestOrdersPage`, `requestOrderDetail` (capability-gated, read-only). |
| `g2-app/src/merchant-model.ts` | `backendCapabilities()` replaces the compile-time `PARAMETERIZED_PREPARE_SUPPORTED`; history paging state; roster overflow row; `[Load Older]` row. |
| `g2-app/src/merchant-nav.ts` | Parameterised prepare from the hub selection; `[Load Older]`; `get_order` on detail open; `handleOrdersPage` / `handleOrderDetail` with stale-response rejection. |
| `g2-app/src/merchant-lens.ts` | "Server: 0.5 GRAM only" notes only without the capability; `+N more: see companion`; cross-day `MM-DD` labels; 8B/8C provenance on detail page 2. |
| `g2-app/src/main.ts` | WS wiring; companion shows the capability list, the full roster (usernames only) and the detail's audit times. |
| `g2-app/tests/m7c-capability.test.ts` (new), `m7b-safety.property.test.ts`, `backend.integration.test.ts` | §6. |

## 2. Protocol reference

All commands keep the existing authentication: the first frame authenticates, there are no tokens in URLs, and every command re-checks the session. Errors use the existing `{"type":"error","message":...}` frame with **fixed** text; input is never echoed.

### (a) `prepare_charge {customer_id?, amount_nano?}`

```jsonl
{"type":"prepare_charge"}
{"type":"prepare_charge","customer_id":1002,"amount_nano":"1500000000"}
{"type":"prepare_charge","amount_nano":"2000000000"}
{"type":"confirm","draft_id":"Qm3k...","amount_nano":"1500000000","asset":"GRAM","customer":"maria_coffee_roasters","alternatives":[]}
{"type":"error","message":"Invalid customer"}
{"type":"error","message":"Invalid amount"}
```

**No parameters.** Byte-for-byte the pre-M7C behaviour:
- Simulation offers `alex`/1001 at `500000000`.
- Live mode requires exactly one registered customer with a username.
- A repeated parameterless request re-offers the same default draft id.
- If the stored draft came from a parameterised request, a parameterless request replaces it with a fresh default draft (new id).

**With parameters.** Each field is validated on its own; a missing field falls back to today's default for that field only.
- `customer_id` must be a JSON integer (not a bool), `0 < id < 2^63`, registered to this seller in `seller_customers`, and with a non-null username. The DB is used in simulation mode too; the hardcoded `alex` is only the default when the field is absent.
- `amount_nano` must be a canonical decimal string (`[1-9][0-9]*`), `<= MAX_ORDER_NANO` (20 GRAM).
- An explicit `null`, a wrong type, `0`, a negative value, a value over the maximum, a leading zero, a sign, whitespace, an exponent or a fraction → `error`.

**Draft handling.**
- An invalid parameter clears any previous draft: the connection is left with no usable draft.
- Every valid parameterised request issues a new `draft_id`.
- The server stores `{draft_id, customer_id, username, amount_nano}` and replies with the existing `confirm` frame carrying the server-resolved values.
- `confirm {draft_id}` passes exactly the stored terms to `engine.create_order`. Extra fields on `confirm` are ignored. It stays idempotent by `draft_id`, also from a new connection.
- `discard_draft`, `listen_start` and a new `prepare_charge` replace or discard the draft, as before.
- The watcher-must-be-healthy refusal is unchanged; it is checked before validation. The voice proposal path is unchanged. There is no draft expiry.

### (b) `snapshot.customers` and `snapshot.capabilities`

```json
"customers":[{"customer_id":1001,"username":"alex"},{"customer_id":1003,"username":"bob"},
             {"customer_id":1002,"username":"maria_coffee_roasters"},
             {"customer_id":1004,"username":"merchant_vip_customer_dubai_2026"}],
"capabilities":["prepare_params","customers","list_orders","get_order"]
```

The roster is seller-scoped, has non-null usernames only, is ordered by username and is limited to 50 entries. It carries only `customer_id` and `username`: no chat id, name or other personal field. Both fields are added in `Runtime.snapshot`, so every snapshot carries them.

### (c) `list_orders {before?, limit?}` → `orders_page`

```jsonl
{"type":"list_orders","limit":20}
{"type":"orders_page","before":null,"orders":[{"code":"TILL-...","display_ref":"…6R8X2M","seller_id":1,"customer_id":1002,"customer":"maria_coffee_roasters","amount_nano":"1500000000","received_nano":"1500000000","remaining_nano":"0","extra_nano":"0","status":"paid","created_at":"...","expires_at":"...","paid_at":"...","cancelled_at":null,"terminal_at":"...","telegram_sync_pending":false,"telegram_error":null}],"next_before":"MjAyNi0xMS0yM1QwODowMDowMFp8VElMTC0..."}
{"type":"list_orders","before":"MjAyNi0xMS0yM1QwODowMDowMFp8VElMTC0...","limit":20}
```

- Read-only and seller-scoped. Newest first across all business days, ordered by `(created_at DESC, code DESC)`.
- `next_before` is an opaque cursor over `(created_at, code)` of the page's last row, or `null` on the last page.
- `before` echoes the request cursor (`null` for the first page) so a client can match replies.
- `limit` defaults to 10 and is clamped to 1..20. A non-integer (or bool) limit → `error "Invalid page request"`.
- A cursor that this server could not have issued → `error "Invalid cursor"`. The check is strict: the base64url round-trip, timestamp shape and order-code shape must all hold.
- Orders use the `_serialize_order` shape **without** `telegram_chat_id` / `telegram_message_id`.
- Due expiries are applied on read, exactly as `snapshot` and `get_order` already do.
- Works while the watcher is unhealthy.

### (d) `get_order {code}` → `order_detail`

```jsonl
{"type":"get_order","code":"TILL-T6VY9DN42UHQ"}
{"type":"order_detail","order":{...same shape as orders_page...},"reconciliation":{"kind":"allocation_correction","chain_time":"2026-11-25T20:04:16Z","observed_at":"2026-11-25T22:15:38Z","corrected_at":"2026-11-26T10:00:00Z"}}
{"type":"order_detail","order":{...},"reconciliation":{"kind":"delayed_confirmation","chain_time":"2026-11-25T20:04:16Z","processed_at":"2026-11-25T21:05:00Z"}}
{"type":"order_detail","order":{...},"reconciliation":{"kind":"standard"}}
{"type":"error","message":"Unknown order"}
```

- Seller-scoped. An unknown, malformed or other seller's code → `error "Unknown order"`.
- Precedence: a schema-v5 allocation correction wins, because it is what settled the order. Otherwise the latest schema-v4 delayed confirmation is used, including a `partial` outcome that left the order expired. Otherwise the kind is `standard`.
- Display only. No command can create, approve or apply a correction. Unknown commands such as `apply_allocation_correction` still return `Unsupported command` (tested).
- Works while the watcher is unhealthy.

## 3. Capability negotiation and mixed-version behaviour

The client reads `snapshot.capabilities` from the **current** snapshot on every decision; it is never cached across connections.

| Server | Client behaviour |
|---|---|
| M7C (`capabilities` includes the four flags) | Hub sends `prepare_charge {customer_id?, amount_nano}`: the customer is omitted when none is chosen, so the server applies its default. The customer list comes from `snapshot.customers`; the lens shows at most 20 plus a non-actionable `+N more: see companion` row, and the companion lists the whole roster. History offers `[Load Older]` (`list_orders`, user-initiated). Detail sends `get_order` on open and shows provenance on page 2. The "Server: 0.5 GRAM only" notes are gone. |
| Pre-M7C, e.g. the deployed fe29b70 (no marker) | Exactly M7B: parameterless `prepare_charge`, honest single-customer, 0.5 GRAM and today-only states, no `[Load Older]`, detail from snapshot data. `list_orders`, `get_order` and prepare parameters are never sent. The store also refuses them without the marker. |
| Roster but no marker | Customer list from the roster (M7B behaviour), parameterless prepare; any server-term difference blocks in 5C. |
| Reconnect to a downgraded server | The next snapshot has no marker, so the client reverts to the M7B behaviour immediately. |

**Defence in depth.** `evaluateConfirmTerms` is unchanged. The confirm card always shows the server's `amount_nano` and `customer`. If either differs from the hub selection, the card goes to 5C (`SERVER TERMS DIFFER`) with `[Send Request]` removed, with or without the capability.

**Stale responses.**
- `orders_page` is accepted only while history paging is active and a `list_orders` is outstanding with the same `before`. Leaving history drops loaded pages and the outstanding request, and a disconnect clears it. An unanswered request can be re-sent from `[Load Older]`.
- `order_detail` is applied only to the detail on screen for the same code.
- The exact refusals `Unknown order`, `Invalid cursor` and `Invalid page request` end the matching outstanding read. Other errors are uncorrelated and leave it.

**M7B invariants (all still tested).**
- Confirmation: the confirm card focuses Discard first. Only an explicit Down then Click on `[Send Request]` sends `confirm`.
- Cancellation: the cancel card focuses Keep first, and `cancel` is sent only from that card.
- Double tap is the native exit. Long press, menu and microphone stay gated off.
- Text: no truncation, within the 28/34-character budgets, with companion parity.
- Snapshot updates never move focus (history focus is anchored by order code). Page arrival moves focus only from `[Load Older]` to the first newly loaded row.

## 4. Lens wording (docs48)

- **Customer select:** handle-only lines, including the 32-character `@merchant_vip_customer_dubai_2026` (`>@…` keeps a one-character focus marker).
- **History rows:** today's orders show `HH:MM`; other business days show `MM-DD`, e.g. `...222222 PAID 11-25`.
- **`[Load Older]` primary:** `OLDER ORDERS` / `Tap: load all days`, then `LOADING OLDER ORDERS` / `Waiting for server...`.
- **Detail page 2:**
  - 8C: `TILL-XXXXXXXXXXXX P2/2` / amount / `delayed_confirmation (24h)`.
  - 8B: `ORDER ...XXXXXX | CORR P2/2` / amount / `allocation_correction (v5)`.
  - Standard settlement keeps the timing line (`PAID at 14:22`, or `PAID at 11-23` for another day).
  - Pending: `Audit: loading...`. Refused or disconnected: `Audit: see companion`.
  - The companion shows the chain, observed and processed or corrected times.

## 5. Mock demo fixtures

```bash
cd backend
python -m app.cli provision --database ./till.db        # mock seller, alex
python -m app.demo_fixtures --database ./till.db        # + bob, maria_coffee_roasters, merchant_vip_customer_dubai_2026
```

- **Ids.** Synthetic Telegram and chat ids 1002–1004.
- **Idempotent.** Re-running prints the same roster.
- **Creates nothing else.** No order, payment, session or other record is created.
- **Refuses before any write** unless the file exists and is the provisioned mock seller (synthetic unowned receiver plus its checkpoint). The pre-check opens the file `mode=ro&immutable=1`, so a refused database, including its `-wal`/`-shm`, stays byte-identical. `provision.require_mock_seller` then runs again on the engine. A testnet-demo database, including the genuine docs42 incident database, is refused (tested).
- **No order fabrication.** No endpoint fabricates orders. Past-day orders for paging tests are created in tests only, with an injected `ManualClock`.

## 6. Test evidence (this worktree)

**Backend:** `.venv/bin/python -m pytest -q` → **1143 passed**, 87 subtests (baseline 1053; 90 new in `test_m7c_merchant_protocol.py`). The new tests cover:
- the parameterless frame in simulation and live (exactly-one rule);
- membership and cross-seller isolation, plus a member without a username;
- 13 invalid-customer and 21 invalid-amount values, each asserting the fixed error, no echo and no usable draft (both after a default and after a parameterised draft);
- exact terms on `confirm`, ignored extra fields, idempotency per draft across connections;
- replacement by prepare, discard and `listen_start`, and the unchanged voice path;
- roster shape, order, the 50 limit and no chat ids;
- paging across three Dubai business days, same-second ties, clamping, cursor validation and seller isolation;
- `get_order` standard, unknown, malformed and other seller, and that nothing can be changed;
- v4 kinds on the **genuine** docs42 R2 replay and a partial delayed confirmation, and the v5 kind on the docs43 Stage 2 fixture with a synthetic approval (reads write nothing);
- reads with an unhealthy watcher while prepare and confirm are refused;
- fixture idempotency and refusals (testnet, genuine incident DB, missing, foreign, unprovisioned, engine-level guard);
- the operator CLI command list stays pinned.

**Frontend:** `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npx vitest run` → **221 passed, 0 skipped**, 15 files (baseline 183). The 38 new tests:
- `m7c-capability.test.ts` (34):
  - capability on/off and mixed version: no marker, roster only, downgrade on reconnect, store guards;
  - preset, stepper and maximum amounts with a 32-character handle reaching `prepare_charge` exactly;
  - differing server terms block;
  - Repeat Charge;
  - a roster over 20;
  - paging with stale, duplicate and late pages, a refusal, a re-send, a disconnect and an empty today;
  - detail 8B/8C/standard/unknown, a late detail, queue inspect and a paged order;
  - strict frame parsing and auth-gated dispatch;
  - budgets on every capable screen.
- `m7b-safety.property.test.ts` (+3):
  - 2000 seeded sequences × 60 steps against a capable fake backend. It serves mismatched and unrenderable terms, stale pages and wrong-code details. The checks: `confirm` only via Click on `[Send Request]` after Down; `cancel` only from the cancel card; `prepare_charge` params equal the hub selection; `list_orders` only from `[Load Older]`; `get_order` only from an order row or `inspect`; confirmed cards always match the selection.
  - 400 sequences against the pre-M7C backend never send M7C commands.
  - Double tap, long press and menu never emit financial or M7C commands.
- `backend.integration.test.ts` (+1): a real localhost mock backend with `app.demo_fixtures`. Native gestures pick `maria_coffee_roasters`, set 1.5 GRAM with the stepper, and confirm with Down+Click. The test then pays via `/demo/transactions`, verifies the paid order terms, pages `list_orders` (3 orders, newest first, no Telegram ids) and reads `get_order` (`standard`).

`npx tsc --noEmit`: clean. `npm run build`: succeeds.

## 7. Deviations from docs49 §2 (with reasons)

1. **Fixtures command name.** It is `python -m app.demo_fixtures`, not `python -m app.cli fixtures`. Two existing audit-guard tests (`test_m6b_audited_history`, `test_m43_late_allocation_correction`) pin the operator CLI's exact command list so that no record, profile, approve, skip or reset command can appear. A separate mock-only module keeps those guards intact.
2. **`orders_page.before`.** The reply echoes the request cursor so the client can reject stale pages without guessing. The value is the server's own validated cursor, never free text.
3. **`snapshot.capabilities`** also lists `"customers"`. The client treats the presence of `snapshot.customers` as roster support regardless.
4. **Explicit `null` parameters** are treated as present and invalid, not as missing. `null` is not a valid value, and silent fallback is forbidden. Omit the key to get the default.
5. **Reconciliation precedence.** If an order has both a delayed confirmation and an allocation correction (possible after a partial delayed confirmation), `allocation_correction` is reported, because it is what made the order paid. docs49 lists the kinds but not their precedence.
6. **`list_orders` default limit** is 10 when `limit` is absent. The lens always sends 20.

## 8. Known limits and unverified items

- Nothing has been checked on the Mac `evenhub-simulator@0.9.5` or on G2 hardware. The 28/34 budgets still await glyph calibration (docs50). M7D covers both.
- No live testnet charge with a non-default customer or amount has been made (M7D step 3, separately approved).
- The companion roster and audit lines are type-checked and built, but have not been exercised in a browser.
- `list_orders` has no `created_at` index. That is fine at demo scale; an index would be a schema change and is out of scope.
- Errors are uncorrelated frames. Only the exact refusal texts above end an outstanding read; a lost reply is recovered by re-pressing `[Load Older]` or reopening detail.
- `display_ref` in a history page is collision-safe within that page only; the snapshot's references are computed over the snapshot.

## 9. Closeout after Argon review of 9031ae2 (2026-11-26)
Argon (Antigravity, gemini-4-argon) approved `9031ae2` with three minor findings. The manager fixed all three:
1. **Companion wording.** The companion's flow line now says "server-validated prepare_charge with the chosen customer and amount" when the server advertises `prepare_params`. It keeps the parameterless wording otherwise (`main.ts`).
2. **Cross-page display refs.** Display refs are now computed collision-free over today's snapshot plus every loaded `orders_page` (`MerchantApp.withHistoryRefs`). Two codes on different pages that share their last six characters therefore get distinct, longer refs.
3. **Uncorrelated detail errors.** Any server error while Detail page 2 waits for `get_order` ends the wait with "Audit: see companion". The detail screen issues no other command.

Tests: `g2-app/tests/m7c-closeout.test.ts`. The collision test fails without fix 2.

Review note: Argon's pasted screen dump did not match the real renderer. Its wording and line lengths were not those the code produces. The manager regenerated the real text for every new M7C state. Max lengths: status 28, primary 34 (handle-only line), footer 28. No budget violations.
