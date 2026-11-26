# M7B–M7D Backend API Gap Analysis & Staged Implementation Plan

## 1. Current Baseline Audit (`fe29b70` Live Runtime / `95a2aa3` Integration)

Auditing [`backend/app/main.py`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/main.py), [`backend/app/orders.py`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/orders.py), [`backend/app/voice_connection.py`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/voice_connection.py), and [`g2-app/src/`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/g2-app/src) establishes the exact gap between the M6 single-flow app and the M7A full merchant workspace:

| Capability | Current Implementation (`fe29b70` / `95a2aa3`) | Gap for M7A Native Merchant Workspace |
| :--- | :--- | :--- |
| **Seller Customer Roster** | `db.list_customers_for_seller(seller["seller_id"])` exists in [`backend/app/orders.py:669-676`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/orders.py#L669-L676), returning `customer_id, username, chat_id, first_name, joined_at`. However, `snapshot` ([`orders.py:1276-1283`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/orders.py#L1276-L1283)) does **not** include a `customers` array, and no HTTP/WS endpoint exposes the seller's registered customers to the lens. | Glasses cannot render `3. Customer Selection` (`CUSTOMER_SELECT`) or pre-validate whether a registered buyer has a current public `@username` without a seller-scoped customer roster in `snapshot` (or `{type: "list_customers"}`). |
| **Charge Preparation (`prepare_charge`)** | In [`backend/app/main.py:595-610`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/main.py#L595-L610), `t == "prepare_charge"` accepts **no parameters**: in `testnet-demo` it fails unless `len(customers) == 1` (`"Prepare charge requires exactly 1 registered customer"`), stores only `draft = uuid.uuid4().hex[:12]` as a bare string, and hardcodes `amount_nano: "500000000"` (`0.5 GRAM`). | Glasses cannot prepare a charge for a chosen customer when `len(customers) > 1`, nor can they prepare `1 GRAM`, `2 GRAM`, `5 GRAM`, `10 GRAM`, or a custom stepper amount without sending `customer_id` / `customer` and `amount_nano`. |
| **Draft Confirmation (`confirm`)** | In [`backend/app/main.py:611-633`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/main.py#L611-L633), when `did == draft`, `confirm` re-queries `list_customers_for_seller`, again requires `len(customers) == 1`, and calls `create_order(..., amount_nano=500_000_000)` with a hardcoded integer literal (`0.5 GRAM`). Only the `voice.proposal(did)` branch uses a stored proposal dict with arbitrary `customer_id`, `amount_nano`, and `120s` TTL ([`voice_connection.py:424-441`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/voice_connection.py#L424-L441)). | `prepare_charge` must store a structured draft record (`{draft_id, seller_id, customer_id, customer_username, amount_nano, created_at, expires_at}`) with the same `120s` TTL and single-use/idempotency semantics as `voice.proposal`, and `confirm` must read `customer_id` and `amount_nano` from that structured draft. |
| **Transaction History & Audit Provenance** | `snapshot.recent_terminal_orders` ([`orders.py:1221-1255`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/orders.py#L1221-L1255)) only returns terminal orders from the **current `Asia/Dubai` business day** (`paid_at >= day_start` or `updated_at >= day_start`) and omits per-order reconciliation provenance (`delayed_confirmations` from schema v4 and `allocation_corrections` from schema v5), even though `_delayed_confirmation(code)` and `_allocation_correction(code)` already exist in [`orders.py:1298-1324`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/orders.py#L1298-L1324). | `7. Transaction History` and `8. Transaction Detail` need multi-day cursor-paginated history plus explicit audit metadata (`reconciliation_kind`, `effective_received_nano`, `tx_hash`, `chain_time`, `observed_at`, `corrected_at`) so the merchant can distinguish standard settlements from schema v4 grace confirmations and schema v5 audited allocation corrections. |
| **Seller / Watcher Metadata in `snapshot`** | `snapshot` includes `open_orders`, `recent_terminal_orders`, `problems`, and `today`, while `/health` ([`orders.py:1141-1187`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/orders.py#L1141-L1187)) exposes `watcher_status`, `last_checkpoint_age_seconds`, and `ton_provider_healthy` globally without seller `slug` (`join_<slug>`). | `10. Settings & System Status` needs `seller_profile` (`slug`, `display_name`, `bot_join_payload`) and live watcher health inside the authenticated WebSocket `snapshot` (or pollable `/health`). |

---

## 2. Backend Contract Specifications (For M7C Implementation)

> [!IMPORTANT]
> **Preservation of Financial & Audit Guarantees:**
> None of the M7C contract additions alter order code generation (`6`-char uppercase alphanumeric, extending to `12`-char on collision), TON amount bounds (`0 < amount_nano <= 20_000_000_000`), Telegram invoice deep-link delivery, watcher checkpointing, schema v4 `delayed_confirmations` (`60s` grace window), schema v5 `allocation_corrections` (append-only audited reallocation), or `Asia/Dubai` (`UTC+4`) daily summary boundaries.

### 2.1 Extended `snapshot` Payload (Backward-Compatible Additions)

Add three additive fields (`customers`, `seller_profile`, `watcher`) to `snapshot` in `OrderService.snapshot()` ([`backend/app/orders.py:1201-1283`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/orders.py#L1201-L1283)) and enrich each order summary in `open_orders` / `recent_terminal_orders` with reconciliation provenance:

```json
{
  "type": "snapshot",
  "seller_profile": {
    "seller_id": 1,
    "slug": "demo",
    "display_name": "Till Cafe",
    "bot_join_deep_link_arg": "join_demo"
  },
  "watcher": {
    "status": "ok",
    "ton_provider_healthy": true,
    "last_checkpoint_age_seconds": 2
  },
  "customers": [
    {
      "customer_id": 1001,
      "username": "@alex_dubai",
      "has_public_username": true,
      "joined_at": "2026-03-30T09:15:00+00:00",
      "last_order_at": "2026-03-31T10:22:09+00:00",
      "last_order_amount_nano": "1000000000",
      "last_order_status": "PAID"
    }
  ],
  "open_orders": [ /* existing OrderSummary + created_at, expires_at */ ],
  "recent_terminal_orders": [
    {
      "code": "W8R2T5",
      "status": "PAID",
      "expected_nano": "1000000000",
      "received_nano": "1000000000",
      "customer": "@omar_tea",
      "customer_id": 1002,
      "created_at": "2026-03-31T08:48:00+00:00",
      "paid_at": "2026-03-31T09:05:44+00:00",
      "reconciliation": {
        "kind": "audited_correction_v5",
        "badge": "CORR",
        "correction_id": 1,
        "reason": "Late on-chain payment after order expiry reconciled via audited correction",
        "tx_hash": "9f4a...c81e",
        "chain_time": "2026-03-31T09:04:12+00:00",
        "observed_at": "2026-03-31T09:04:19+00:00",
        "corrected_at": "2026-03-31T09:05:44+00:00"
      }
    }
  ],
  "problems": [ /* existing ProblemItem[] */ ],
  "today": {
    "timezone": "Asia/Dubai",
    "business_day_start": "2026-03-31T00:00:00+04:00",
    "paid_orders_count": 7,
    "total_received_paid_nano": "6500000000",
    "standard_paid_count": 6,
    "standard_paid_nano": "5500000000",
    "reconciled_paid_count": 1,
    "reconciled_paid_nano": "1000000000"
  }
}
```

- **Privacy & Security Rule:** `customers` never exposes raw Telegram `chat_id` or buyer phone/private identifiers to the lens WebView—only `customer_id` (internal integer PK), normalized `@username` (or `null` with `has_public_username: false`), `joined_at`, and last-order summary metadata for sorting.

### 2.2 Parameterized `prepare_charge` & Structured Draft Confirmation Contract

Extend the WebSocket `prepare_charge` handler ([`backend/app/main.py:595-610`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/main.py#L595-L610)) while preserving 100% backward compatibility with parameterless M2 calls:

- **Client -> Server Request:**
  ```json
  {
    "type": "prepare_charge",
    "customer_id": 1001,
    "customer": "@alex_dubai",
    "amount_nano": "1000000000",
    "client_draft_key": "m7-seq-42"
  }
  ```
- **Validation & Resolution Rules:**
  1. **Customer Resolution:**
     - If `customer_id` is provided: look up `(seller_id, customer_id)` in `seller_customers`. Reject with `{type: "error", message: "Customer is not registered for this seller"}` if not found.
     - Else if `customer` (`@username`) is provided: resolve via `resolve_customer_for_seller(seller_id, customer)` (case-insensitive, must be unique).
     - Else (legacy M2 fallback when neither `customer_id` nor `customer` is sent): require `len(customers) == 1` (or demo default `1001` in `mock` mode).
     - Verify the resolved customer currently has a non-empty Telegram `username` (`has_public_username == True`). If `username` is empty/null, reject with `{type: "error", message: "Selected customer does not have a current Telegram @username"}`.
  2. **Amount Resolution:**
     - If `amount_nano` is provided: parse as base-10 integer string; enforce `0 < int(amount_nano) <= 20_000_000_000` (`MAX_ORDER_AMOUNT_NANO`). Reject out-of-range or non-integer values with `{type: "error", message: "Amount must be between 1 nano and 20 GRAM"}`.
     - Else (legacy M2 fallback): default to `500_000_000` (`0.5 GRAM`).
  3. **TON Provider Health Pre-Check (`testnet-demo`):**
     - If `db.health()["ton_provider_healthy"] is False`, reject with `{type: "error", message: "TON provider is unhealthy; cannot prepare live charge"}` before arming a confirm card.
  4. **Structured Server Draft Storage & `120s` TTL:**
     - Store on the connection state (unifying `draft` and `voice.proposals` into a single `DraftProposal` structure):
       ```python
       draft_record = {
           "draft_id": uuid.uuid4().hex[:12],
           "seller_id": int(seller["seller_id"]),
           "customer_id": int(customer["customer_id"]),
           "customer_username": f"@{customer['username'].lstrip('@')}",
           "amount_nano": str(amount_nano_int),
           "created_at_epoch": time.time(),
           "expires_at_epoch": time.time() + 120.0,
           "consumed_order_code": None,
       }
       ```
- **Server -> Client Response:**
  ```json
  {
    "type": "confirm",
    "draft_id": "c91a4f801b2e",
    "amount_nano": "1000000000",
    "asset": "GRAM",
    "customer": "@alex_dubai",
    "customer_id": 1001,
    "expires_in_seconds": 120
  }
  ```
- **Idempotent & TTL-Guarded `confirm` Handler:**
  - When `{type: "confirm", draft_id}` arrives:
    - Look up `draft_id` in the connection's structured draft store (or `voice.proposal(draft_id)`).
    - If not found: emit `{type: "error", message: "Unknown or superseded draft_id"}`.
    - If `draft_record["consumed_order_code"] is not None`: ignore duplicate confirm (idempotent no-op) so a network retry never double-charges.
    - If `time.time() > draft_record["expires_at_epoch"]`: delete draft and emit `{type: "error", message: "Draft expired (120s TTL); please prepare charge again"}`.
    - Otherwise call `db.create_order(seller_id=draft_record["seller_id"], customer_id=draft_record["customer_id"], amount_nano=int(draft_record["amount_nano"]))`, mark `consumed_order_code = created["code"]`, and broadcast `{type: "order", ...}` + `snapshot`.

### 2.3 Read-Only Paginated History & Audit-Aware Order Detail Contract

To support `7. Transaction History` (`HISTORY_LIST`) across multiple business days and `8. Transaction Detail` (`HISTORY_DETAIL`) without bloating the initial WebSocket `snapshot`:

1. **WebSocket Action `{type: "list_orders", filter?: "ALL" | "PAID" | "ALERTS", limit?: number, before_created_at?: string, before_code?: string}`** (and matching HTTP `GET /seller/orders` authenticated by `X-Seller-Token` / `?token=`):
   - Queries `orders` for `seller_id = seller["seller_id"]` ordered by `created_at DESC, code DESC` with cursor `(before_created_at, before_code)` and `limit` clamped to `1..50` (default `20`).
   - Computes effective `received_nano` using the existing `_received_nano(conn, code)` helper ([`orders.py:617-633`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/backend/app/orders.py#L617-L633)), which already sums both standard `payments` (`allocated_to_order = 1`) and schema v5 `allocation_corrections` (`active = 1`).
   - Attaches `reconciliation`:
     - `"audited_correction_v5"` when `_allocation_correction(code)` is present (`badge: "CORR"`, `correction_id`, `reason`, `tx_hash`, `chain_time`, `observed_at`, `corrected_at`).
     - `"delayed_grace_v4"` when `_delayed_confirmation(code)` is present (`badge: "GRACE"`, `reason`, `tx_hash`, `chain_time`, `observed_at`, `resolved_at`).
     - `"standard"` otherwise (`badge: null`, primary payment `tx_hash`, `chain_time`, `observed_at`).
   - Returns `{type: "orders_page", filter, orders: [...], next_cursor: {before_created_at, before_code} | null}`.

2. **WebSocket Action `{type: "get_order_detail", code: "K4M8P2"}`** (and matching HTTP `GET /seller/orders/{code}`):
   - Enforces `seller_id == seller["seller_id"]` ownership check.
   - Returns `{type: "order_detail", order: { ...full summary, reconciliation, payments: [...] }}` with internal `raw_json` and Telegram `chat_id` stripped.

---

## 3. Staged Implementation Roadmap (`M7B` -> `M7C` -> `M7D`)

### Stage M7B: Frontend Multi-Screen State Machine & Preview Parity (`g2-app/` Only)

- **Scope & Ownership:** `g2-app/src/` and `g2-app/test/` only. **Zero backend edits.**
- **Deliverables:**
  1. **Extend `g2-app/src/types.ts`:**
     - Add `ScreenId` union (`HOME_DASHBOARD`, `NEW_CHARGE_HUB`, `CUSTOMER_SELECT`, `AMOUNT_PRESET`, `AMOUNT_CUSTOM`, `CONFIRM_CHARGE`, `CONFIRM_BLOCKED`, `ACTIVE_ORDER_QUEUE`, `CANCEL_CONFIRM`, `PAID_CELEBRATION`, `HISTORY_LIST`, `HISTORY_DETAIL`, `DAILY_SUMMARY`, `SETTINGS_STATUS`, `VOICE_SHORTCUT`, plus guard screens `BOOT_CONNECTING`, `GUARD_UNPAIRED`, `GUARD_ORIGIN`, `GUARD_OFFLINE`).
     - Add optional additive fields on `SnapshotMessage` (`customers?: SellerCustomerItem[]`, `seller_profile?: SellerProfile`, `watcher?: WatcherHealthSummary`) and `OrderSummary` (`created_at?: string`, `reconciliation?: OrderReconciliationMeta`) so the frontend compiles and runs against both the unmodified M6 backend (`fe29b70`) and the M7C backend.
  2. **Pure Navigation & Gesture Reducer (`g2-app/src/flow-state.ts`):**
     - Implement the complete screen-specific gesture table from [`docs/48-m7a-native-merchant-design.md`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/docs/48-m7a-native-merchant-design.md) Section 4.
     - Preserve immutable-ID focus anchoring (`focusedCustomerId`, `focusedPresetNano`, `focusedOrderCode`, `focusedProblemKey`) across background WebSocket `snapshot` merges.
     - Implement `AMOUNT_CUSTOM` 2-mode stepper (`stepperEditLocked` value adjust vs. row browse).
     - Enforce `DOUBLE_CLICK_EVENT = 3` -> `shutDownPageContainer(1)` across all 19 states.
     - Add feature flags (`?longpress=1`, `?nativeMenu=1`, `?voiceSim=1`) defaulting to `false`.
  3. **3-Region Lens View-Model Formatter (`g2-app/src/lens-view-model.ts`):**
     - Format all 11 merchant experiences + guard states into `{status, primary, footer, variant}` while enforcing line limits (`1 / 2 / 2`), column limits (`44 / 42 / 44`), byte limits (`120 / 220 / 220`, total `<= 500` UTF-8 bytes per container), and `assessConfirmRenderSafety()` zero-truncation validation for 32-char `@username` and 9-decimal GRAM amounts.
  4. **Graceful M6 Backend Fallback Mode:**
     - When connected to an M6 backend (`fe29b70`) whose `snapshot` lacks `customers[]`, synthesize the selectable customer roster from known `open_orders` + `recent_terminal_orders` handles (or single registered customer mode) and badge custom amounts as requiring M7C backend support if the server returns `500000000` on `prepare_charge`.
  5. **Automated Unit Tests (`g2-app/test/`):**
     - Exhaustive state-transition tests for every screen × gesture (`Up`, `Down`, `Click`, `DoubleClick`, gated `LongPress`, gated `Menu`), long-handle (`32`-char) / extreme-amount (`19.999999999 GRAM`) render safety tests, and background WS snapshot focus-preservation tests.

### Stage M7C: Backend Seller-Scoped Customer, Draft & Audit-History Contracts (`backend/` + `g2-app/` Integration)

- **Scope & Ownership:** `backend/app/main.py`, `backend/app/orders.py`, `backend/tests/`, and `g2-app/src/api.ts`.
- **Model / Review Policy:** Per [`docs/46-m7a-native-interaction-handoff.md`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/docs/46-m7a-native-interaction-handoff.md) Section 4, reserve `claude-opus-5-5` if core order/accounting engine paths are touched; keep M7C changes strictly in the WebSocket/HTTP presentation and draft-preparation layer without modifying schema v1–v5 accounting triggers or watcher allocation logic.
- **Deliverables:**
  1. Enrich `OrderService.snapshot()` with seller-scoped `customers[]` (redacting `chat_id`), `seller_profile`, `watcher` health summary, `today` standard vs. reconciled breakdown, and per-order `reconciliation` metadata (`standard`, `delayed_grace_v4`, `audited_correction_v5`).
  2. Upgrade WebSocket `prepare_charge` and `confirm` in `backend/app/main.py` to accept optional `{customer_id, customer, amount_nano}`, validate seller membership, public `@username`, amount bounds (`1..20_000_000_000` nano), and TON provider health, and store a structured `120s`-TTL single-use draft record used by `confirm`.
  3. Add `{type: "list_orders"}` and `{type: "get_order_detail"}` WebSocket messages (plus `GET /seller/orders` and `GET /seller/orders/{code}`) for cursor-paginated history and audit detail inspection.
  4. Wire `g2-app/src/api.ts` to pass `{customer_id, customer, amount_nano}` on `prepare_charge` and request paginated history / order details on demand.
  5. Add pytest suite `backend/tests/test_m7c_merchant_contracts.py` verifying backward compatibility with M2 parameterless `prepare_charge`, multi-customer parameterized `prepare_charge`, `120s` draft expiry, duplicate `confirm` idempotency, cross-seller isolation, and schema v4/v5 reconciliation provenance in history/detail payloads.

### Stage M7D: Mac `evenhub-simulator@0.9.5` Verification, Gesture Gate Probes & Live Testnet Regression

- **Scope & Ownership:** Verification runs on the Mac host (`@evenrealities/evenhub-simulator@0.9.5` + local/testnet runtime) following [`docs/50-m7a-simulator-acceptance-checklist.md`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/docs/50-m7a-simulator-acceptance-checklist.md).
- **Deliverables:**
  1. Execute the automated simulator verification suite against `evenhub-simulator --automation-port 9898` (`/api/status`, `/api/input`, `/api/screenshot/glasses`), capturing native `576×288` screenshots for all 11 merchant experiences and edge-case variants.
  2. Run the optional simulator/device probe for `LONG_PRESS_EVENT` (`9`) and `MenuContainerProperty` (`menuObject`) to record whether `sysEvent` / `menuItemClickEvent` round-trip cleanly without interfering with `primary` `textEvent` capture.
  3. Perform end-to-end live TON testnet validation (`testnet-demo`) confirming that multi-customer and preset/custom GRAM charges (`e.g., 1 GRAM`) selected in the native lens UI create the exact order, deliver the Telegram deep link, and settle to `PAID` on-chain.
