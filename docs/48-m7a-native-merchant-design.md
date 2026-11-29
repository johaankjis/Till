# M7A Native Merchant Interaction Design (`576×288` Monochrome Lens)

## 1. Design Principles & Non-Negotiable Constraints

1. **Optical-First Glanceability (`<= 2` Seconds per Screen):**
   - Every screen uses Till's 3-region `TextContainerProperty` layout on the `576×288` monochrome green display (`16` greyscale levels, `textColor` `0..4`), as defined in [`g2-app/src/lens-view-model.ts:94-137`](../g2-app/src/lens-view-model.ts#L94-L137).
   - **Calibrated Text Budgets (`g2-app/src/lens-view-model.ts:56-62`, pending Mac simulator glyph calibration per [`docs/50-m7a-simulator-acceptance-checklist.md`](50-m7a-simulator-acceptance-checklist.md)):**
     - The Even G2 firmware font is a fixed proportional LVGL font whose glyph widths are NOT calibrated. All character budgets below are **pending Mac simulator glyph calibration (`docs/50-m7a-simulator-acceptance-checklist.md`)**.
     - `LENS_SINGLE_LINE_BUDGET = 28` characters per normal line (`status`, `primary`, and `footer`).
     - `LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS = 34` characters, exclusively for a dedicated handle-only line holding only an optional focus prefix + `@` + a Telegram handle of up to 32 characters (never sharing that line with amounts, order codes, or other text).
     - **Dedicated Handle & Exact Amount Rules:**
       - Every customer handle (`@<username>`) sits on its own dedicated line (`<= 34` characters including prefix) and never shares that line.
       - Every exact GRAM amount sits on its own dedicated line (`<= 28` characters) and is never rounded or truncated.
   - **Region Line Limits (`status` 1 / `primary` 2 / `footer` 2):**
     - `status` (`containerID = 1`, `32,20,512,36`, brightness `2`, `isEventCapture = 0`): max **1 line**, `<= 28` ASCII characters, `<= 120` UTF-8 bytes.
     - `primary` (`containerID = 2`, `24,68,528,88`, `paddingLength = 8`, brightness `4`, `isEventCapture = 1`): max **2 lines**, `<= 28` ASCII characters per normal line (or `<= 34` characters on a dedicated handle-only line), `<= 220` UTF-8 bytes. Receives all `textEvent` (`CLICK_EVENT`, `SCROLL_TOP_EVENT`, `SCROLL_BOTTOM_EVENT`).
     - `footer` (`containerID = 3`, `32,168,512,76`, brightness `2`, `isEventCapture = 0`): max **2 lines**, `<= 28` ASCII characters per line, `<= 220` UTF-8 bytes.
   - All single-frame mutations stay strictly `<= 500` UTF-8 bytes per container (well below the 999-byte firmware cap `LENS_TEXT_MAX_BYTES = 999` in `g2-app/src/lens-view-model.ts:53`) so updates execute in-place via `textContainerUpgrade` without full-page rebuild flicker.
   - `rebuildPageContainer` is executed **only** when transitioning into or out of the bordered `confirm-card` variant (`5A Explicit Charge Confirmation`, `5C Stale / Blocked Draft`, or `6C Cancel Order Confirmation`, where `primary` adds `borderWidth: 1, borderColor: 5, borderRadius: 8` per `g2-app/src/lens-view-model.ts:71-75` and `g2-app/src/sdk-bridge.ts:518-568`).

2. **Hardware Gesture Invariants:**
   - **Primary Core Gestures (`Up` / `Down` / `Click` / `DoubleClick`):** Every merchant workflow—creating a charge, choosing a customer, picking an amount preset or custom amount stepper, confirming a charge, monitoring/cancelling open orders, inspecting history/details, viewing daily summary, and viewing settings/diagnostics—is 100% operable using **only**:
     - `SCROLL_TOP_EVENT` (`1`, swipe forward / simulator `"up"`): move focus up / increment stepper value.
     - `SCROLL_BOTTOM_EVENT` (`2`, swipe backward / simulator `"down"`): move focus down / decrement stepper value.
     - `CLICK_EVENT` (`0` / `undefined` inside `textEvent` or `sysEvent`, resolved via `eventTypeOf` in `g2-app/src/probe.ts:58-61`): activate focused row or advance step.
     - `DOUBLE_CLICK_EVENT` (`3`): **unconditional OS exit** via `bridge.shutDownPageContainer(1)` on every screen and modal state (`g2-app/src/sdk-bridge.ts:848-859`). Double-tap is **never** intercepted for in-app Back.
   - **Explicit In-App `[< Back]` & `[< Home]` Rows:** Because `DOUBLE_CLICK_EVENT` belongs to Even Hub OS exit, every subscreen provides an explicit, focusable `[< Back]` (or `[Discard Draft (Safe)]`) row reachable via `Up`/`Down` + `Click`.
   - **Optional Gated Accelerators (`LongPress` / `Menu`):**
     - `LONG_PRESS_EVENT` (`9`) is treated strictly as an optional feature-gated, non-destructive shortcut (currently ignored in `g2-app/src/sdk-bridge.ts:837-844` pending simulator/hardware validation) that invokes the same non-destructive `Back / Discard Draft` transition as clicking `[< Back]`. `LONG_PRESS_RELEASE_EVENT` (`10`) is unconditionally ignored.
     - `MenuContainerProperty` (`menuObject`) is treated strictly as an optional feature-gated top-level jump bar (currently ignored in `g2-app/src/sdk-bridge.ts:810-812`). It is **never** required and **never** performs a financial write (`prepare_charge`, `confirm`, `cancel`).

3. **Intentional Charge & Cancellation Safety:**
   - **Safe Default Focus on Every Confirmation Screen:** No gesture may create, confirm, or cancel anything without an explicit confirmation screen whose default focus is the safe choice:
     - Entering `5A Explicit Charge Confirmation` (`CONFIRM_CHARGE`) defaults focus to **`1/2 > [Discard Draft (Safe)]`**, requiring an explicit `Down` + `Click` on `[Send Request]` to dispatch `{type: "confirm", draft_id}`.
     - Entering `6C Cancel Order Confirmation` (`CANCEL_CONFIRM`) defaults focus to **`1/2 > [Keep Order (Safe)]`**, requiring an explicit `Down` + `Click` on `[Cancel ...XXXXXX]` to dispatch `{type: "cancel", code}` (`backend/app/main.py:634-638`).
   - **Delivery Identity Guard (`committedConfirmDeliveryIdentity`):** Before transmitting `{type: "confirm", draft_id}`, `g2-app/src/sdk-bridge.ts:505-506, 539-540` verifies that `committedConfirmDeliveryIdentity === targetView.confirmDeliveryIdentity` and that neither the exact amount nor the `@username` handle was truncated or substituted (`confirmationBlocked === false` in `g2-app/src/lens-view-model.ts:236`).
   - **Single-Flight Lock (`prepareInFlight` / `confirmInFlight`):** Repeated `Click` events while a request is in flight are dropped at the state-machine boundary (`g2-app/src/lens-view-model.ts:275-276`).
   - **Safe Background WebSocket Reconciliation:** Incoming `snapshot` frames (`backend/app/main.py:175-181`, `backend/app/orders.py:1273-1283`) update the background store (`open_orders`, `recent_terminal_orders`, `today`, `problems`) **without** stealing the seller's active screen or resetting focus row index during `NEW_CHARGE_*` or `HISTORY_*` navigation. Focus is keyed by immutable entity ID (`customer_id`, `preset_nano`, `order.code`).

4. **Authentication, Pairing & WebSocket Protocol Contract (Current vs. PROPOSED M7C):**
   - **Pairing & Authentication (`g2-app/src/config.ts:42`, `g2-app/src/api.ts:7,75-95`, `g2-app/src/ws-client.ts:5,369-370`, `backend/app/live.py:201-202`):**
     - Session tokens never go in URLs and are never displayed on any glasses screen.
     - The operator issues a one-use **6-digit pairing code** with `python -m app.live pair --config <path>`. The seller pairs by entering that 6-digit pairing code in the companion UI (`POST /pair`).
     - Authenticated HTTP requests use `Authorization: Bearer <token>`. The WebSocket `/ws` connection sends `{"type": "authenticate", "token": "<token>"}` as its first outbound frame upon `onopen`.
   - **Current WebSocket Protocol (`backend/app/main.py:583-647`):**
     - Client → server today:
       - `listen_start`, `listen_stop` (voice; live microphone is gated off)
       - `prepare_charge` (takes NO parameters today; hardcoded `0.5 GRAM` = `500000000` nano; live mode requires exactly one registered customer with a username)
       - `confirm {draft_id}`
       - `cancel {code}` (the command name is `cancel`, NOT `cancel_order`)
       - `discard_draft`
       - `request_snapshot` / `request_total`
     - Server → client today: `snapshot`, `confirm {draft_id, amount_nano, asset, customer, alternatives}`, `error {message}`, plus voice frames (`listening`, `transcript`, `processing`, `voice_metrics`).
   - **Current Snapshot Shape (`backend/app/orders.py:1273-1283`, `backend/app/main.py:175-181`):**
     - Top-level fields: `type`, `server_time`, `business_date`, `timezone` (`"Asia/Dubai"`), `today {count, total_nano}`, `open_orders`, `recent_terminal_orders` (current `Asia/Dubai` business day only), `problems` (payment classifications `late` / `unknown_code` / `invalid_comment` / `predates_order` / `after_paid`, plus `partial_closed` and `delivery_error`), `simulation`, `watcher {status, last_checked_at}`, `mode`, `voice {live_configured}`.
     - Order fields from `_serialize_order` (`backend/app/orders.py:450-472`): `code`, `display_ref`, `seller_id`, `customer_id`, `customer` (username), `amount_nano`, `received_nano`, `remaining_nano`, `extra_nano`, `status`, `created_at`, `expires_at`, `paid_at`, `cancelled_at`, `terminal_at`, `telegram_chat_id`, `telegram_message_id`, `telegram_sync_pending`, `telegram_error`. Today's snapshot has NO `customers` list and NO `seller_profile`.
   - **Proposed M7C Protocol Additions (`docs/49-m7b-m7d-implementation-plan.md`, always labelled `PROPOSED (M7C)`):**
     - **(a) `PROPOSED (M7C)` `prepare_charge {customer_id, amount_nano}`:** Optional parameters; the no-parameter form keeps today's behaviour. The server validates that the customer is registered with this seller and has a username, and that `0 < amount <= 20 GRAM` (`voice_contracts.MAX_ORDER_NANO = 20_000_000_000` in `backend/app/voice_contracts.py:9`). It replies with the existing `confirm` frame.
     - **(b) `PROPOSED (M7C)` `snapshot.customers: [{customer_id, username}]`:** The seller's registered customers that have usernames.
     - **(c) `PROPOSED (M7C)` `list_orders {before?, limit?}` → `orders_page {orders, next_before}`:** Read-only history across business days.
     - **(d) `PROPOSED (M7C)` `get_order {code}` → `order_detail {order, reconciliation}`:** `reconciliation` is one of `standard` | `delayed_confirmation` | `allocation_correction`, plus its chain/observed/settled times.

---

## 2. Navigation State Machine (Mermaid Diagram)

The canonical Mermaid state diagram below is also saved as a standalone file at [`docs/design/m7a/navigation-state-machine.mmd`](design/m7a/navigation-state-machine.mmd).

```mermaid
stateDiagram-v2
    direction TB

    [*] --> BOOT_CONNECTING

    state "Safety & Guard Overrides" as GUARDS {
        BOOT_CONNECTING: 0A. Connecting / Handshake
        GUARD_UNPAIRED: 0B. Unpaired / Auth Error (4401)
        GUARD_ORIGIN: 0C. Origin Blocked (4403)
        GUARD_OFFLINE: 0D. Offline / Reconnecting
    }

    BOOT_CONNECTING --> HOME_DASHBOARD: authenticate -> snapshot
    BOOT_CONNECTING --> GUARD_UNPAIRED: WS 4401 / not paired in companion
    BOOT_CONNECTING --> GUARD_ORIGIN: WS 4403
    BOOT_CONNECTING --> GUARD_OFFLINE: WS close / timeout
    GUARD_OFFLINE --> HOME_DASHBOARD: auto-reconnect + snapshot
    GUARD_UNPAIRED --> BOOT_CONNECTING: Click [Retry Connect] after 6-digit pair

    state "1. Home Dashboard (HOME_DASHBOARD)" as HOME_DASHBOARD
    state "2. New Charge Hub (NEW_CHARGE_HUB)" as NEW_CHARGE_HUB
    state "3. Customer Selection (CUSTOMER_SELECT)" as CUSTOMER_SELECT
    state "4A. Amount Presets (AMOUNT_PRESET)" as AMOUNT_PRESET
    state "4B. Custom Amount Editor, coarse-to-fine (AMOUNT_CUSTOM)" as AMOUNT_CUSTOM
    state "5A. Explicit Charge Confirm (CONFIRM_CHARGE) [Bordered]" as CONFIRM_CHARGE
    state "5B. Stale / Blocked Draft (CONFIRM_BLOCKED)" as CONFIRM_BLOCKED
    state "6A. Waiting / Active Queue (ACTIVE_ORDER_QUEUE)" as ACTIVE_ORDER_QUEUE
    state "6B. Cancel Order Confirm (CANCEL_CONFIRM) [Bordered]" as CANCEL_CONFIRM
    state "6C. Paid Celebration (PAID_CELEBRATION)" as PAID_CELEBRATION
    state "7. Transaction History (HISTORY_LIST)" as HISTORY_LIST
    state "8. Transaction Detail (HISTORY_DETAIL)" as HISTORY_DETAIL
    state "9. Daily Summary (DAILY_SUMMARY)" as DAILY_SUMMARY
    state "10. Settings & System Status (SETTINGS_STATUS)" as SETTINGS_STATUS
    state "11. Voice Shortcut Gate (VOICE_SHORTCUT)" as VOICE_SHORTCUT

    HOME_DASHBOARD --> NEW_CHARGE_HUB: Click [1 + New Charge]
    HOME_DASHBOARD --> ACTIVE_ORDER_QUEUE: Click [2 Queue / Alerts]
    HOME_DASHBOARD --> HISTORY_LIST: Click [3 History]
    HOME_DASHBOARD --> DAILY_SUMMARY: Click [4 Today Summary]
    HOME_DASHBOARD --> SETTINGS_STATUS: Click [5 System Status]
    HOME_DASHBOARD --> VOICE_SHORTCUT: Click [6 Voice Shortcut]

    NEW_CHARGE_HUB --> CUSTOMER_SELECT: Click [Select Customer]
    NEW_CHARGE_HUB --> AMOUNT_PRESET: Click [Select Amount]
    NEW_CHARGE_HUB --> CONFIRM_CHARGE: Click [Prepare Draft] -> prepare_charge -> confirm msg
    NEW_CHARGE_HUB --> HOME_DASHBOARD: Click [< Back Home]

    CUSTOMER_SELECT --> NEW_CHARGE_HUB: Click [@customer] (sets draft customer)
    CUSTOMER_SELECT --> NEW_CHARGE_HUB: Click [< Back]

    AMOUNT_PRESET --> NEW_CHARGE_HUB: Click [0.5 / 1 / 2 / 5 / 10 GRAM]
    AMOUNT_PRESET --> AMOUNT_CUSTOM: Click [Custom Stepper...]
    AMOUNT_PRESET --> NEW_CHARGE_HUB: Click [< Back]

    AMOUNT_CUSTOM --> AMOUNT_CUSTOM: editing - Up/Down snap value (5 / 1 / 0.1 GRAM grid, clamped 0.1-20)
    AMOUNT_CUSTOM --> AMOUNT_CUSTOM: editing - Click COARSE -> WHOLE -> TENTHS -> locked (focus [Use X GRAM])
    AMOUNT_CUSTOM --> AMOUNT_CUSTOM: locked - Click [Edit Again] (restart at COARSE)
    AMOUNT_CUSTOM --> NEW_CHARGE_HUB: locked - Click [Use X GRAM] (saves exact nano, focus Prepare)
    AMOUNT_CUSTOM --> AMOUNT_PRESET: locked - Click [< Back to Presets] (no save)

    CONFIRM_CHARGE --> ACTIVE_ORDER_QUEUE: Click [Send Request] -> confirm {draft_id}
    CONFIRM_CHARGE --> CONFIRM_BLOCKED: WS drop / identity unsafe
    CONFIRM_CHARGE --> NEW_CHARGE_HUB: Click [Discard Draft] -> discard_draft
    CONFIRM_BLOCKED --> NEW_CHARGE_HUB: Click [Re-Prepare Draft]

    ACTIVE_ORDER_QUEUE --> CANCEL_CONFIRM: Click [Cancel ...XXXXXX]
    ACTIVE_ORDER_QUEUE --> HISTORY_DETAIL: Click [Inspect ...XXXXXX]
    ACTIVE_ORDER_QUEUE --> NEW_CHARGE_HUB: Click [+ New Charge]
    ACTIVE_ORDER_QUEUE --> HOME_DASHBOARD: Click [< Back Home]
    ACTIVE_ORDER_QUEUE --> PAID_CELEBRATION: snapshot transition -> paid

    CANCEL_CONFIRM --> ACTIVE_ORDER_QUEUE: Click [Keep Order (Safe)] or [Cancel ...XXXXXX] (cancel {code})

    PAID_CELEBRATION --> HOME_DASHBOARD: Click [Done] or 4s auto-advance (if Queue=0)
    PAID_CELEBRATION --> ACTIVE_ORDER_QUEUE: Click [Next Open Order] (if Queue>0)

    HISTORY_LIST --> HISTORY_DETAIL: Click [Order Row ...XXXXXX] -> PROPOSED (M7C) get_order {code}
    HISTORY_LIST --> HOME_DASHBOARD: Click [< Back Home]

    HISTORY_DETAIL --> HISTORY_LIST: Click [< Back to List]
    HISTORY_DETAIL --> NEW_CHARGE_HUB: Click [Repeat Charge]

    DAILY_SUMMARY --> HISTORY_LIST: Click [View Today Orders]
    DAILY_SUMMARY --> HOME_DASHBOARD: Click [< Back Home]

    SETTINGS_STATUS --> HOME_DASHBOARD: Click [< Back Home]

    VOICE_SHORTCUT --> CONFIRM_CHARGE: Simulated / Gated Voice Proposal
    VOICE_SHORTCUT --> HOME_DASHBOARD: Click [< Back Home]
```

---

## 3. Screen-by-Screen Specification & Pure ASCII Wireframes (`576×288`)

Each wireframe below depicts the 3-region character grid with region line limits `status` = 1, `primary` = 2, `footer` = 2:
- Every normal line in `status`, `primary`, and `footer` is **`<= 28` ASCII characters** (`LENS_SINGLE_LINE_BUDGET = 28`, `g2-app/src/lens-view-model.ts:56`).
- Every customer handle sits on its own dedicated line of **`<= 34` ASCII characters** including prefix (`LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS = 34`, `g2-app/src/lens-view-model.ts:62`) and never shares that line.
- Every exact GRAM amount sits on its own dedicated line (`<= 28` ASCII characters).
- Order codes are `TILL-` + 12 characters from `CODE_ALPHABET` (`backend/app/orders.py:87-90`). `display_ref` (`…` + last 6 chars, extended on collision) is rendered as ASCII `...XXXXXX` on the lens (`g2-app/src/codes.ts:16-37`).
- All budgets are **pending Mac simulator glyph calibration (`docs/50-m7a-simulator-acceptance-checklist.md`)**.

### 3.1 Experience 1: Home Dashboard (`HOME_DASHBOARD`)

- **Purpose:** Merchant's primary landing screen at the counter. Shows live connection status, open-order count, problem/alert count (`underpaid` orders + `snapshot.problems`), today's `Asia/Dubai` paid count (`snapshot.today.count`), and a 6-item vertical action ring navigated by `Up`/`Down` + `Click`.
- **Action Ring Items (`homeFocusIndex` `0..5`):**
  1. `[+ New Charge]` (Default focus `0` when no `underpaid` or problem alert is pending)
  2. `[Active Queue (N)]` (Default focus `1` when an `underpaid` or `pending` order or problem requires counter attention)
  3. `[History]`
  4. `[Today Summary]`
  5. `[System Status]`
  6. `[Voice Shortcut]`

#### Variant 1A: Idle / Ready Counter (No Open Orders, Clean Health)
```text
+----------------------------+
| [TILL] LIVE | TODAY: 4 OK  | <- status (25/28 chars)
+----------------------------+
| READY | LAST ...V8M3K2 PAID| <- primary L1 (27/28 chars)
| 1 GRAM                     | <- primary L2 (6/28 chars, exact amount on own line)
+----------------------------+
| 1/6 > [+ New Charge]       | <- footer L1 (20/28 chars)
| Next: [History] | Tap:Open | <- footer L2 (26/28 chars)
+----------------------------+
```

#### Variant 1B: Active Counter with Open Order & Attention Alert (`UNDERPAID`)
```text
+----------------------------+
| [TILL] !1 ALERT | 2 OPEN   | <- status (24/28 chars)
+----------------------------+
| ! ...Q7N4P9 UNDERPAID      | <- primary L1 (21/28 chars)
| 0.6 / 1 GRAM               | <- primary L2 (12/28 chars, exact amount on own line)
+----------------------------+
| 2/6 > [Active Queue (2)]   | <- footer L1 (24/28 chars)
| Next: [+ New Charge]       | <- footer L2 (20/28 chars)
+----------------------------+
```

---

### 3.2 Experience 2: New Charge Hub (`NEW_CHARGE_HUB`)

- **Purpose:** Lets the merchant review or change the draft `Customer` (from **PROPOSED (M7C)** `snapshot.customers: [{customer_id, username}]`) and `Amount` before triggering **PROPOSED (M7C)** `prepare_charge {customer_id, amount_nano}` (or no-parameter `prepare_charge` today when only one customer is registered and 0.5 GRAM demo mode is used).
- **Dedicated Line Layout:** `primary` line 1 holds only the handle `@<username>` (`<= 34` chars); `primary` line 2 holds only the exact amount (`<amount> GRAM`, `<= 28` chars).
- **Action Ring Items (`hubFocusIndex` `0..3`):**
  1. `[Prepare Draft ->]` (Default focus `0` when both `draftCustomer` and `draftAmountNano` are valid)
  2. `[Customer]` (Default focus `1` when multiple customers exist and none is selected yet)
  3. `[Amount]`
  4. `[< Back Home]`

```text
+----------------------------+
| NEW CHARGE      STEP 1 OF 2| <- status (27/28 chars)
+----------------------------+
| @alex_dubai                | <- primary L1 (11/34 chars, handle-only line)
| 1 GRAM                     | <- primary L2 (6/28 chars, exact amount on own line)
+----------------------------+
| 1/4 > [Prepare Draft ->]   | <- footer L1 (24/28 chars)
| Next: [Customer] | [< Back]| <- footer L2 (27/28 chars)
+----------------------------+
```

---

### 3.3 Experience 3: Customer Selection (`CUSTOMER_SELECT`)

- **Purpose:** Scrollable list of the seller's registered Telegram customers that have usernames, populated from **PROPOSED (M7C)** `snapshot.customers: [{customer_id, username}]`. Customers join the seller's roster through the Telegram bot.
- **Dedicated Handle-Only Line Rule:** Every customer handle is rendered on its own dedicated line (`<= 34` characters including prefix, never sharing that line with amounts or metadata). For 32-character maximum-length Telegram usernames, `primary` line 1 renders `@<32_char_username>` (`33` characters `<= 34` `LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS`, pending Mac simulator glyph calibration per `docs/50-m7a-simulator-acceptance-checklist.md`) while `footer` line 1 shows `> [Select Customer]`.

#### Variant 3A: Standard Registered Customer List
```text
+----------------------------+
| SELECT CUSTOMER       (1/4)| <- status (27/28 chars)
+----------------------------+
| > @alex_dubai              | <- primary L1 (13/34 chars, handle-only line)
|   @maria_coffee_roasters   | <- primary L2 (24/34 chars, handle-only line)
+----------------------------+
| > [Select Customer]        | <- footer L1 (19/28 chars)
| Down: Next | [< Back]      | <- footer L2 (21/28 chars)
+----------------------------+
```

#### Variant 3B: Maximum-Length 32-Character Telegram Handle (Handle-Only Line)
```text
+----------------------------+
| SELECT CUSTOMER       (3/4)| <- status (27/28 chars)
+----------------------------+
| @merchant_vip_customer_dubai_2026 | <- primary L1 (33/34 chars, handle-only line)
| Down: [< Back]             | <- primary L2 (14/28 chars)
+----------------------------+
| > [Select Customer]        | <- footer L1 (19/28 chars)
| Down: [< Back] | Tap:Use   | <- footer L2 (24/28 chars)
+----------------------------+
```

#### Variant 3C: Empty Customer Roster (`snapshot.customers.length === 0`)
```text
+----------------------------+
| SELECT CUSTOMER     0 FOUND| <- status (27/28 chars)
+----------------------------+
| NO CUSTOMERS JOINED YET    | <- primary L1 (23/28 chars)
| Join via Till Telegram bot | <- primary L2 (26/28 chars)
+----------------------------+
| 1/2 > [Refresh Snapshot]   | <- footer L1 (24/28 chars)
| Down: [< Back Home]        | <- footer L2 (19/28 chars)
+----------------------------+
```

---

### 3.4 Experience 4: Amount Presets & Custom Amount Stepper (`AMOUNT_PRESET` & `AMOUNT_CUSTOM`)

- **Purpose:** Fast preset selection for common counter prices plus a discrete increment/decrement stepper for custom amounts within backend bounds (`0 < amount <= 20 GRAM`, `voice_contracts.MAX_ORDER_NANO = 20000000000` in `backend/app/voice_contracts.py:9`), since there is no on-glasses text entry. (Custom amounts can also be entered in the companion app.)
- **Preset Ring (`AMOUNT_PRESET`, `0..6`):**
  - `0`: `[0.5 GRAM]` (`500000000` nano — today's `prepare_charge` default)
  - `1`: `[1 GRAM]` (`1000000000` nano)
  - `2`: `[2 GRAM]` (`2000000000` nano)
  - `3`: `[5 GRAM]` (`5000000000` nano)
  - `4`: `[10 GRAM]` (`10000000000` nano)
  - `5`: `[Custom Stepper...]`
  - `6`: `[< Back]`
- **Custom Amount Editor (`AMOUNT_CUSTOM`), coarse-to-fine (M7D; docs/53 §2.2, docs/54).** There is no Step row and no persisted step choice.
  - **Opening** enters edit mode at the current selection (floored to tenths, clamped to `0.1..20 GRAM`) or `1.0 GRAM`, **always in the COARSE stage**.
  - **Editing stages.** `Up` moves to the next multiple of the stage step above the value, `Down` to the previous multiple below it; the result is clamped to `0.1..20 GRAM` and never wraps. Below the first multiple, `Down` lands on the `0.1 GRAM` minimum (COARSE `4 -> 0.1`).
    - **COARSE (5 GRAM):** `1 -> 5 -> 10 -> 15 -> 20`; `7.3` Down `-> 5`.
    - **WHOLE (1 GRAM):** `7.3` Up `-> 8`, Down `-> 7`.
    - **TENTHS (0.1 GRAM):** `+/- 0.1`.
  - **Click while editing** advances COARSE -> WHOLE -> TENTHS -> **done**. Done locks the value and focuses `[Use X GRAM]`.
  - **Locked rows:** `[Use X GRAM]` (saves exactly the shown nano amount, returns to `NEW_CHARGE_HUB` on `[Prepare Draft ->]`), `[Edit Again]` (restarts at COARSE from the current value), `[< Back to Presets]` (no save).
  - **Indication:** the status line names the stage step (`CUSTOM | STEP 5 GRAM`); footer L1 previews where Up/Down go; footer L2 says what the next click does (`Click: finer (1 GRAM)`, `Click: finer (0.1 GRAM)`, `Click: done`). At a limit, primary L2 shows `Max 20 GRAM` / `Min 0.1 GRAM`.

#### Variant 4A: Amount Preset Selector (`AMOUNT_PRESET`)
```text
+----------------------------+
| SELECT AMOUNT         (2/7)| <- status (27/28 chars)
+----------------------------+
| > 1 GRAM                   | <- primary L1 (8/28 chars, exact amount on own line)
|   2 GRAM                   | <- primary L2 (8/28 chars, exact amount on own line)
+----------------------------+
| > [Select 1 GRAM]          | <- footer L1 (17/28 chars)
| Up: 0.5G | Down: 2G/Custom | <- footer L2 (26/28 chars)
+----------------------------+
```

#### Variant 4B: Custom Amount Editor — Editing, COARSE stage (`AMOUNT_CUSTOM`)
```text
+----------------------------+
| CUSTOM | STEP 5 GRAM       | <- status (20/28 chars; STEP 1 GRAM / STEP 0.1 GRAM later)
+----------------------------+
| 7.3 GRAM                   | <- primary L1 (8/28 chars, exact amount on own line)
| Range: 0.1 to 20 GRAM      | <- primary L2 (21/28; `Max 20 GRAM` / `Min 0.1 GRAM` at a limit)
+----------------------------+
| Up: 10 | Down: 5 GRAM      | <- footer L1 (21/28 chars, where Up / Down go)
| Click: finer (1 GRAM)      | <- footer L2 (21/28; then `Click: finer (0.1 GRAM)`, `Click: done`)
+----------------------------+
```

#### Variant 4B (locked): Custom Amount Editor — after `Click: done`
```text
+----------------------------+
| CUSTOM AMOUNT | LOCKED     | <- status (22/28 chars)
+----------------------------+
| 7.5 GRAM                   | <- primary L1 (8/28 chars)
| Range: 0.1 to 20 GRAM      | <- primary L2 (pre-M7C backend: `Server: 0.5 GRAM only`)
+----------------------------+
| 1/3 > [Use 7.5 GRAM]       | <- footer L1 (20/28 chars)
| Down: [Edit Again]         | <- footer L2 (18/28 chars)
+----------------------------+
```

---

### 3.5 Experience 5: Explicit Charge Confirmation (`CONFIRM_CHARGE` & `CONFIRM_BLOCKED`)

- **Purpose:** High-friction financial gate after the server replies with `confirm {draft_id, amount_nano, asset, customer, alternatives}` (`backend/app/main.py:609-610`), before creating a persisted order.
- **Visual Distinction:** Uses the `confirm-card` container style (`primary` has `borderWidth: 1, borderColor: 5, borderRadius: 8` per `g2-app/src/lens-view-model.ts:71-75`), triggered via a single `rebuildPageContainer` on entry and cleared on exit (`g2-app/src/sdk-bridge.ts:518-568`).
- **Exact Display Contract:**
  - `primary` line 1 shows **only** the exact, untruncated amount (`<amount> GRAM`, `<= 28` chars). Even the longest 9-decimal amount under the `20 GRAM` cap (`19.999999999 GRAM`) is `17` characters (`<= 28`, pending Mac simulator glyph calibration per `docs/50-m7a-simulator-acceptance-checklist.md`).
  - `primary` line 2 shows **only** the recipient handle (`@<username>`, `<= 34` chars on its own line, never sharing that line). Even a 32-character maximum Telegram username (`@` + 32 chars) is `33` characters (`<= 34`, pending Mac simulator glyph calibration per `docs/50-m7a-simulator-acceptance-checklist.md`).
- **Safe Default Focus Rule:**
  - Default focus on entry is the safe choice **`1/2 > [Discard Draft (Safe)]`** (row `0`), which sends `{type: "discard_draft"}` (`backend/app/main.py:639-643`).
  - To create the order, the seller must explicitly scroll `Down` to **`[Send Request]`** (row `1`) and tap `Click`, which verifies `committedConfirmDeliveryIdentity` and sends `{type: "confirm", draft_id}` (`backend/app/main.py:611-633`).

#### Variant 5A: Standard Explicit Confirmation (`confirm-card` Bordered)
```text
+----------------------------+
| CONFIRM CHARGE   DFT:c91a  | <- status (25/28 chars)
+============================+
| 1 GRAM                     | <- primary L1 (6/28 chars, exact amount on own line)
| @alex_dubai                | <- primary L2 (11/34 chars, handle-only line)
+============================+
| 1/2 > [Discard Draft (Safe)]| <- footer L1 (28/28 chars, safe default focus)
| Down: [Send Request]       | <- footer L2 (20/28 chars)
+----------------------------+
```

#### Variant 5B: Extreme 9-Decimal Amount & 32-Character Handle Confirmation
```text
+----------------------------+
| CONFIRM CHARGE   DFT:f402  | <- status (25/28 chars)
+============================+
| 19.999999999 GRAM          | <- primary L1 (17/28 chars, exact amount on own line)
| @merchant_vip_customer_dubai_2026 | <- primary L2 (33/34 chars, handle-only line)
+============================+
| 1/2 > [Discard Draft (Safe)]| <- footer L1 (28/28 chars, safe default focus)
| Down: [Send Request]       | <- footer L2 (20/28 chars)
+----------------------------+
```

#### Variant 5C: Blocked / Disconnected Draft (`CONFIRM_BLOCKED`)
- Triggered if the WebSocket disconnects before confirmation or if `confirmationBlocked === true` (`g2-app/src/lens-view-model.ts:236`) detects missing/ambiguous customer or amount identity. `[Send Request]` is **removed** from the action ring so no tap can dispatch `{type: "confirm"}`.
```text
+----------------------------+
| ! CONFIRM BLOCKED  DFT:c91a| <- status (27/28 chars)
+============================+
| CANNOT CONFIRM DRAFT       | <- primary L1 (20/28 chars)
| 1 GRAM                     | <- primary L2 (6/28 chars, exact amount on own line)
+============================+
| 1/2 > [Re-Prepare Draft]   | <- footer L1 (24/28 chars)
| Down: [< Back Home]        | <- footer L2 (19/28 chars)
+----------------------------+
```

---

### 3.6 Experience 6: Waiting / Progress, Active Queue & Cancel Order (`ACTIVE_ORDER_QUEUE`, `CANCEL_CONFIRM`, `PAID_CELEBRATION`)

- **Purpose:** Real-time monitoring of created orders (`pending`, `underpaid` with `DEFAULT_TTL_SECONDS = 600` s in `backend/app/orders.py:104, 110`) and `snapshot.problems` (`late`, `unknown_code`, `invalid_comment`, `predates_order`, `after_paid`, `partial_closed`, `delivery_error` in `backend/app/orders.py:1244-1271`), with non-destructive switching across multiple concurrent open orders and an explicit confirmation screen before cancelling an open order.
- **Dedicated Line Layout:** `status` shows queue index, ASCII `display_ref` (`...XXXXXX`), and remaining TTL countdown (`580s`). `primary` line 1 shows **only** the exact amount (`0 / 1 GRAM` or `0.6 / 1 GRAM`); `primary` line 2 shows **only** `@<username>` on its own handle-only line.

#### Variant 6A: Waiting for On-Chain Payment (`pending`, 600s TTL)
```text
+----------------------------+
| WAITING 1/1 | ...K4M8P2 580s| <- status (28/28 chars)
+----------------------------+
| 0 / 1 GRAM                 | <- primary L1 (10/28 chars, exact amount on own line)
| @alex_dubai                | <- primary L2 (11/34 chars, handle-only line)
+----------------------------+
| 1/4 > [+ New Charge]       | <- footer L1 (20/28 chars)
| Down: [Cancel ...K4M8P2]   | <- footer L2 (24/28 chars)
+----------------------------+
```

#### Variant 6B: Partial Payment Received (`underpaid`)
```text
+----------------------------+
| ! UNDERPAID 1/2 | ...Q7N4P9| <- status (27/28 chars)
+----------------------------+
| 0.6 / 1 GRAM               | <- primary L1 (12/28 chars, exact amount on own line)
| @cust_b                    | <- primary L2 (7/34 chars, handle-only line)
+----------------------------+
| 1/5 > [Inspect ...Q7N4P9]  | <- footer L1 (25/28 chars)
| Down: [Next (2/2)] | [Home]| <- footer L2 (27/28 chars)
+----------------------------+
```

#### Variant 6C: Explicit Cancel Order Confirmation (`CANCEL_CONFIRM`, Bordered)
- **Safety Rule:** Default focus **always** starts on **`1/2 > [Keep Order (Safe)]`** (row `0`). The seller must explicitly scroll `Down` to **`[Cancel ...K4M8P2]`** (row `1`) and tap `Click` to send `{type: "cancel", code: "<full_code>"}` (`backend/app/main.py:634-638`; command name is `cancel`, NOT `cancel_order`).
```text
+----------------------------+
| CANCEL ...K4M8P2?     560s | <- status (26/28 chars)
+============================+
| 1 GRAM                     | <- primary L1 (6/28 chars, exact amount on own line)
| @alex_dubai                | <- primary L2 (11/34 chars, handle-only line)
+============================+
| 1/2 > [Keep Order (Safe)]  | <- footer L1 (25/28 chars, safe default focus)
| Down: [Cancel ...K4M8P2]   | <- footer L2 (24/28 chars)
+----------------------------+
```

#### Variant 6D: Payment Confirmed Celebration (`PAID_CELEBRATION`)
- Triggered when an open order transitions to `status: "paid"` in an authoritative `snapshot`. Displays for 4 seconds (`DEFAULT_CELEBRATION_DURATION_MS = 4000` in `g2-app/src/flow-state.ts:57`) or until the merchant taps `[Done -> Home]`.
```text
+----------------------------+
| [OK] PAID | ...K4M8P2      | <- status (21/28 chars)
+----------------------------+
| 1 GRAM                     | <- primary L1 (6/28 chars, exact amount on own line)
| @alex_dubai                | <- primary L2 (11/34 chars, handle-only line)
+----------------------------+
| 1/2 > [Done -> Home]       | <- footer L1 (20/28 chars)
| Down: [+ New Charge]       | <- footer L2 (20/28 chars)
+----------------------------+
```

---

### 3.7 Experience 7: Transaction History (`HISTORY_LIST`)

- **Purpose:** Scrollable chronological log of active (`open_orders`) and terminal (`recent_terminal_orders` for the current `Asia/Dubai` business day in today's `snapshot`, plus cross-day pagination via **PROPOSED (M7C)** `list_orders {before?, limit?}` → `orders_page {orders, next_before}`).
- **Dedicated Amount Line Layout:** For the currently focused order in the history list, `primary` line 1 shows the ASCII `display_ref` (`...XXXXXX`), status (`PAID`, `EXPIRED`, `CANCELLED`, `UNDERPAID`), and `Asia/Dubai` time (`HH:MM`); `primary` line 2 shows **only** the exact amount (`<amount> GRAM`, `<= 28` chars). Tapping `Click` opens `8. Transaction Detail` (`HISTORY_DETAIL`) to show `@<username>` on its own handle-only line and reconciliation provenance.

#### Variant 7A: Standard History List
```text
+----------------------------+
| HISTORY (ALL: 12)    (2/14)| <- status (27/28 chars)
+----------------------------+
| ...K4M8P2 PAID 14:22       | <- primary L1 (20/28 chars)
| 1 GRAM                     | <- primary L2 (6/28 chars, exact amount on own line)
+----------------------------+
| > [Inspect ...K4M8P2]      | <- footer L1 (21/28 chars)
| Down: ...W8R2T5 | [< Home] | <- footer L2 (26/28 chars)
+----------------------------+
```

#### Variant 7B: Empty History State
```text
+----------------------------+
| HISTORY (ALL: 0)      EMPTY| <- status (27/28 chars)
+----------------------------+
| NO TRANSACTIONS YET        | <- primary L1 (19/28 chars)
| Create your first charge   | <- primary L2 (24/28 chars)
+----------------------------+
| 1/2 > [+ New Charge]       | <- footer L1 (20/28 chars)
| Down: [< Back Home]        | <- footer L2 (19/28 chars)
+----------------------------+
```

---

### 3.8 Experience 8: Transaction Detail (`HISTORY_DETAIL`)

- **Purpose:** Full lens inspection of a single order (`code` / `display_ref`), populated from the snapshot order fields (`_serialize_order` in `backend/app/orders.py:450-472`) and enriched with **PROPOSED (M7C)** `get_order {code}` → `order_detail {order, reconciliation}` where `reconciliation` is one of `standard` | `delayed_confirmation` | `allocation_correction` plus chain/observed/settled times.
- **Domain & Accounting Facts (`backend/app/orders.py:41-58, 87-108`, `backend/app/db.py:34`):**
  - Order codes are `TILL-` + 12 characters from `CODE_ALPHABET`. `display_ref` is `…` + the last 6 characters, rendered as ASCII `...XXXXXX` on the lens. Page 2 can also display the full 17-character code `TILL-XXXXXXXXXXXX` (`17 <= 28` chars).
  - The M6D-R2 (`schema v4`) delayed-confirmation reconciliation grace (`RECONCILIATION_GRACE_SECONDS` in `backend/app/db.py:34`, `backend/app/orders.py:103`) is **24 h (`86400` s)**, not 60 s.
  - Schema v5 (`allocation_corrections`, `docs/43`) allocation corrections are **OFFLINE operator actions** (`OrderEngine.apply_allocation_correction`). **No glasses screen may create, approve, or apply a correction; screens only display them read-only.**

#### Variant 8A: Page 1/2 — Customer & Exact Amount Summary (`PAID`)
```text
+----------------------------+
| ORDER ...K4M8P2   PAID P1/2| <- status (27/28 chars)
+----------------------------+
| 1 / 1 GRAM                 | <- primary L1 (10/28 chars, exact amount on own line)
| @alex_dubai                | <- primary L2 (11/34 chars, handle-only line)
+----------------------------+
| 1/3 > [Page 2: Audit Info] | <- footer L1 (26/28 chars)
| Down: [Repeat] | [< List]  | <- footer L2 (25/28 chars)
+----------------------------+
```

#### Variant 8B: Page 2/2 — Schema v5 Offline Allocation Correction (Read-Only Display)
```text
+----------------------------+
| ORDER ...W8R2T5   CORR P2/2| <- status (27/28 chars)
+----------------------------+
| 1 GRAM                     | <- primary L1 (6/28 chars, exact amount on own line)
| allocation_correction (v5) | <- primary L2 (26/28 chars)
+----------------------------+
| 1/3 > [< Back to List]     | <- footer L1 (22/28 chars)
| Down: [Page 1] | [< Home]  | <- footer L2 (25/28 chars)
+----------------------------+
```

#### Variant 8C: Page 2/2 — Schema v4 24h Delayed Confirmation & Full 17-Char Order Code
```text
+----------------------------+
| TILL-7F3K9Q2M6R8X      P2/2| <- status (27/28 chars, full TILL- + 12-char code)
+----------------------------+
| 2.5 GRAM                   | <- primary L1 (8/28 chars, exact amount on own line)
| delayed_confirmation (24h) | <- primary L2 (26/28 chars, 24h = 86400s R2 grace)
+----------------------------+
| 1/3 > [< Back to List]     | <- footer L1 (22/28 chars)
| Down: [Page 1] | [< Home]  | <- footer L2 (25/28 chars)
+----------------------------+
```

---

### 3.9 Experience 9: Daily Summary (`DAILY_SUMMARY`)

- **Purpose:** At-a-glance shift summary for the current `Asia/Dubai` business day (`snapshot.business_date`, `snapshot.timezone === "Asia/Dubai"`, `backend/app/orders.py:114, 1276-1278`), using `snapshot.today.total_nano` and `snapshot.today.count` (`backend/app/orders.py:1278`, which includes effective paid credit across standard payments, schema v4 delayed confirmations, and schema v5 offline allocation corrections settled today) plus `snapshot.problems.length`.

```text
+----------------------------+
| TODAY ASIA/DUBAI 2026-03-31| <- status (27/28 chars)
+----------------------------+
| 6.5 GRAM                   | <- primary L1 (8/28 chars, exact amount on own line)
| 7 PAID | 0 PROBLEMS        | <- primary L2 (19/28 chars)
+----------------------------+
| 1/3 > [View Today Orders]  | <- footer L1 (25/28 chars)
| Down: [+ New] | [< Home]   | <- footer L2 (24/28 chars)
+----------------------------+
```

---

### 3.10 Experience 10: Settings & System Status (`SETTINGS_STATUS`)

- **Purpose:** Read-only pairing status, WebSocket state, TON watcher health (`snapshot.watcher.status`, `snapshot.watcher.last_checked_at` from `backend/app/main.py:177`), and feature-gate diagnostics.
- **Strict Authentication & Pairing Privacy Rule (`g2-app/src/lens-view-model.ts:27`, `g2-app/src/config.ts:42`, `g2-app/src/api.ts:7`):**
  - Settings **never** displays session tokens, pairing codes, or credentials in URLs.
  - Settings shows only the `PAIRED` or `UNPAIRED` status. When paired it says `"Session active"`; only the unpaired/expired guard (0B) gives the re-pair instruction (where the seller enters a one-use 6-digit pairing code issued by the operator via `python -m app.live pair`).
  - Refreshing status sends `{type: "request_snapshot"}` (`backend/app/main.py:644-645`; there is no `ping` command).

#### Variant 10A: Healthy System Status (Page 1/2)
```text
+----------------------------+
| SYSTEM STATUS          P1/2| <- status (27/28 chars)
+----------------------------+
| PAIRED | WATCHER: HEALTHY  | <- primary L1 (25/28 chars)
| Session active             | <- primary L2 (14/28 chars)
+----------------------------+
| 1/3 > [Page 2: Gates]      | <- footer L1 (21/28 chars)
| Down: [Sync] | [< Home]    | <- footer L2 (23/28 chars)
+----------------------------+
```

#### Variant 10B: Degraded TON Watcher (`catching_up` / `unhealthy`)
```text
+----------------------------+
| ! WATCHER CATCHING UP  P1/2| <- status (27/28 chars)
+----------------------------+
| PAIRED | WATCHER: LAGGING  | <- primary L1 (25/28 chars)
| Charges paused until ready | <- primary L2 (26/28 chars)
+----------------------------+
| 1/3 > [Request Snapshot]   | <- footer L1 (24/28 chars)
| Down: [Page 2] | [< Home]  | <- footer L2 (25/28 chars)
+----------------------------+
```

#### Variant 10C: Device & Feature-Gate Diagnostics (Page 2/2)
```text
+----------------------------+
| DEVICE & GATES         P2/2| <- status (27/28 chars)
+----------------------------+
| SDK 0.0.16 | 576x288 MONO  | <- primary L1 (25/28 chars)
| LongPress:OFF | Mic:GATED  | <- primary L2 (25/28 chars)
+----------------------------+
| 1/2 > [< Back Home]        | <- footer L1 (19/28 chars)
| Down: [Page 1] | 2xTap:Exit| <- footer L2 (27/28 chars)
+----------------------------+
```

---

### 3.11 Experience 11: Future Voice Shortcut (`VOICE_SHORTCUT`)

- **Purpose:** Preserves Till's voice-to-charge flow (`listen_start` / `listen_stop` in `backend/app/main.py:583-594`) as an isolated entry point while keeping live microphone gates **OFF** by default (`snapshot.voice.live_configured === false` in `backend/app/main.py:180`, and native mic gate disabled in `g2-app/src/sdk-bridge.ts:816-826`).

```text
+----------------------------+
| VOICE SHORTCUT   MIC: GATED| <- status (27/28 chars)
+----------------------------+
| LIVE MIC GATED OFF (M5C)   | <- primary L1 (24/28 chars)
| Use [+ New Charge] preset  | <- primary L2 (25/28 chars)
+----------------------------+
| 1/2 > [Go to + New Charge] | <- footer L1 (26/28 chars)
| Down: [< Back Home]        | <- footer L2 (19/28 chars)
+----------------------------+
```

---

### 3.12 Transport & Authentication Guard Screens (`0A`–`0D`)

#### 0A: Initial Handshake (`BOOT_CONNECTING`)
```text
+----------------------------+
| [TILL] CONNECTING...       | <- status (20/28 chars)
+----------------------------+
| CONNECTING TO TILL BACKEND | <- primary L1 (26/28 chars)
| Authenticating session...  | <- primary L2 (25/28 chars)
+----------------------------+
| > [Retry Handshake]        | <- footer L1 (19/28 chars)
| 2xTap Temple: Exit to OS   | <- footer L2 (24/28 chars)
+----------------------------+
```

#### 0B: Unpaired / Session Token Invalid (`GUARD_UNPAIRED`, WS Close `4401`)
- Shows unpaired status and instructs the seller to re-pair in the companion app using a 6-digit pairing code (`python -m app.live pair`). Never displays a session token or pairing code.
```text
+----------------------------+
| ! UNPAIRED        CODE 4401| <- status (27/28 chars)
+----------------------------+
| NOT PAIRED OR AUTH EXPIRED | <- primary L1 (26/28 chars)
| Re-pair in companion app   | <- primary L2 (24/28 chars)
+----------------------------+
| > [Retry Connection]       | <- footer L1 (20/28 chars)
| 2xTap Temple: Exit to OS   | <- footer L2 (24/28 chars)
+----------------------------+
```

#### 0C: Origin Rejected (`GUARD_ORIGIN`, WS Close `4403`)
```text
+----------------------------+
| ! ORIGIN BLOCKED  CODE 4403| <- status (27/28 chars)
+----------------------------+
| WEBVIEW ORIGIN NOT ALLOWED | <- primary L1 (26/28 chars)
| Check allowed origins cfg  | <- primary L2 (25/28 chars)
+----------------------------+
| > [Retry Connection]       | <- footer L1 (20/28 chars)
| 2xTap Temple: Exit to OS   | <- footer L2 (24/28 chars)
+----------------------------+
```

#### 0D: Offline / Reconnecting During Active Shift (`GUARD_OFFLINE`)
- If the WebSocket drops mid-shift, any active `CONFIRM_CHARGE` draft is immediately disarmed (`CONFIRM_BLOCKED`) so the seller cannot tap confirm on a dead socket.
```text
+----------------------------+
| ! UNPAIRED OR OFFLINE      | <- status (21/28 chars)
+----------------------------+
| NOT PAIRED / DISCONNECTED  | <- primary L1 (25/28 chars)
| Re-pair in companion app   | <- primary L2 (24/28 chars)
+----------------------------+
| 1/2 > [Retry Connection]   | <- footer L1 (24/28 chars)
| Down: [Cached Queue]       | <- footer L2 (20/28 chars)
+----------------------------+
```

---

## 4. Complete Screen-by-Screen Gesture Mapping Table

Every screen defines deterministic behavior for the 4 baseline hardware gestures (`Up`, `Down`, `Click`, `DoubleClick`) plus the 2 optional feature-gated accelerators (`LongPress`, `Menu`), default focus row, Back/Home navigation path, and safe interruption behavior.

| Screen ID & Name | `Up` (`SCROLL_TOP_EVENT = 1`) | `Down` (`SCROLL_BOTTOM_EVENT = 2`) | `Click` (`CLICK_EVENT = 0` / `undefined`) | `DoubleClick` (`DOUBLE_CLICK_EVENT = 3`) | Optional `LongPress` (`LONG_PRESS_EVENT = 9`, Gated) | Optional `Menu` (`menuItemClickEvent`, Gated) | Default Focused Row on Entry | In-App `Back` / `Home` Path | Safe Interruption Behavior (WS Push / Disconnect / Background) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`0A`–`0D` Guard States** (`BOOT`, `UNPAIRED`, `ORIGIN`, `OFFLINE`) | Cycles `[Retry Connection]` / `[Cached Queue]` (in `0D`). | Cycles `[Retry Connection]` / `[Cached Queue]` (in `0D`). | Triggers immediate WS reconnect (`authenticate` first frame) or opens read-only cached view. | Calls `shutDownPageContainer(1)` (OS exit). | No-op (or returns to `0D` root from cached view). | Disabled during auth/boot guards. | `[Retry Connection]` | Reconnect restores `HOME_DASHBOARD`. | Incoming WS `snapshot` auto-transitions to `HOME_DASHBOARD`. |
| **`1` Home Dashboard** (`HOME_DASHBOARD`) | Moves `homeFocusIndex` `(i - 1 + 6) % 6`. | Moves `homeFocusIndex` `(i + 1) % 6`. | Opens focused destination (`NEW_CHARGE_HUB`, `ACTIVE_ORDER_QUEUE`, `HISTORY_LIST`, `DAILY_SUMMARY`, `SETTINGS_STATUS`, `VOICE_SHORTCUT`). | Calls `shutDownPageContainer(1)` (OS exit). | No-op at root (already on Home). | Jumps to `Home(1)`, `New Charge(2)`, `Queue(3)`, `History(4)`, `Summary(5)`, `Status(6)`. | `[+ New Charge]` (index `0`), or `[Active Queue]` (index `1`) if an `underpaid` or problem alert is active. | Already at root (`HOME_DASHBOARD`). | Live `snapshot` updates `status` & `primary` counters in-place via `textContainerUpgrade` without resetting `homeFocusIndex`. |
| **`2` New Charge Hub** (`NEW_CHARGE_HUB`) | Moves `hubFocusIndex` `(i - 1 + 4) % 4`. | Moves `hubFocusIndex` `(i + 1) % 4`. | `0`: Sends **PROPOSED (M7C)** `{type:"prepare_charge", customer_id, amount_nano}` (or parameterless `{type:"prepare_charge"}` today; sets `prepareInFlight=true`). `1`: Opens `CUSTOMER_SELECT`. `2`: Opens `AMOUNT_PRESET`. `3`: Returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `HOME_DASHBOARD` (clears unsent local draft). | Jumps to selected top-level screen (discards unsent local selection). | `[Prepare Draft ->]` (index `0`) when customer & amount are valid; `[Customer]` (index `1`) if customer unset. | Row `3`: `[< Back Home]`. | Background `snapshot` updates background store only; never mutates `draftCustomer` or `draftAmountNano`. |
| **`3` Customer Selection** (`CUSTOMER_SELECT`) | Moves `customerFocusIdx` up by 1 across **PROPOSED (M7C)** `snapshot.customers` + `[< Back]`. | Moves `customerFocusIdx` down by 1 across `snapshot.customers` + `[< Back]`. | On customer row: sets `draftCustomer = row`, returns to `NEW_CHARGE_HUB`. On `[< Back]`: returns to `NEW_CHARGE_HUB` unchanged.On empty state `[Refresh Snapshot]`: sends `{type:"request_snapshot"}`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `NEW_CHARGE_HUB` without changing `draftCustomer`. | Disabled inside sub-pickers. | Currently selected `draftCustomer` (by `customer_id`), or index `0`. | Last row `N`: `[< Back]`. | Focus is anchored by `customer_id`; if a new customer joins mid-scroll via WS `snapshot`, the focused `customer_id` stays highlighted. |
| **`4A` Amount Presets** (`AMOUNT_PRESET`) | Moves `presetFocusIdx` `(i - 1 + 7) % 7`. | Moves `presetFocusIdx` `(i + 1) % 7`. | On preset (`0.5`, `1`, `2`, `5`, `10` GRAM): sets `draftAmountNano`, returns to `NEW_CHARGE_HUB` with focus on `[Prepare Draft ->]`. On `[Custom Stepper...]`: opens `AMOUNT_CUSTOM`. On `[< Back]`: returns to `NEW_CHARGE_HUB`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `NEW_CHARGE_HUB` without changing `draftAmountNano`. | Disabled inside sub-pickers. | Currently active preset matching `draftAmountNano` (default `[1 GRAM]`, index `1`). | Row `6`: `[< Back]`. | Background WS updates never alter `presetFocusIdx` or `draftAmountNano`. |
| **`4B` Custom Amount Editor** (`AMOUNT_CUSTOM`, M7D coarse-to-fine) | **Editing:** snaps up to the next multiple of the stage step (COARSE 5 / WHOLE 1 / TENTHS 0.1 GRAM), clamped at `20 GRAM` (`voice_contracts.MAX_ORDER_NANO`); at the limit primary L2 shows `Max 20 GRAM`. **Locked:** moves focus up across 3 rows (wraps). | **Editing:** snaps down to the previous multiple, clamped at `0.1 GRAM` (below the first multiple it lands on `0.1`); at the limit primary L2 shows `Min 0.1 GRAM`. Never wraps. **Locked:** moves focus down across 3 rows. | **Editing:** COARSE -> WHOLE -> TENTHS -> done; done locks the value and focuses `[Use X GRAM]`. **Locked:** Row `0` `[Use X GRAM]` saves exactly the shown nano into the selection & returns to `NEW_CHARGE_HUB` (`[Prepare Draft ->]`); Row `1` `[Edit Again]` restarts at COARSE from the current value; Row `2` returns to `AMOUNT_PRESET` without saving. | Calls `shutDownPageContainer(1)` (OS exit). | **Editing:** leaves edit mode keeping the value, focus `[Edit Again]`. **Locked:** returns to `AMOUNT_PRESET` without saving. | Disabled inside sub-pickers. | Editing, COARSE stage, at the selection (or `1.0 GRAM`); after done: `[Use X GRAM]`. | Locked row `2`: `[< Back to Presets]`. | Pure local state; immune to background WS snapshots. The selected customer is never changed. |
| **`5A` Explicit Charge Confirm** (`CONFIRM_CHARGE`, Bordered) | Toggles `confirmFocusIndex` between `0` (`[Discard Draft (Safe)]`) and `1` (`[Send Request]`). | Toggles `confirmFocusIndex` between `0` and `1`. | **Row `0` (Safe Default):** Sends `{type:"discard_draft"}` and returns to `NEW_CHARGE_HUB`. **Row `1`:** Verifies `committedConfirmDeliveryIdentity`, `confirmationBlocked===false`, `!confirmInFlight`; sends `{type:"confirm", draft_id}` and locks `confirmInFlight=true`. | Sends `discard_draft` and calls `shutDownPageContainer(1)` (OS exit; draft is **not** confirmed). | Sends `{type:"discard_draft"}` and returns to `NEW_CHARGE_HUB` (never confirms). | **Blocked while in `CONFIRM_CHARGE`**. | **Row `0` (`[Discard Draft (Safe)]`)** — safe default choice on every confirmation screen. | Row `0`: `[Discard Draft (Safe)]` -> `NEW_CHARGE_HUB`. | **Critical Safety:** If WS disconnects or container delivery fails, immediately transitions to `5C CONFIRM_BLOCKED` and removes `[Send Request]`. |
| **`5C` Stale / Blocked Draft** (`CONFIRM_BLOCKED`, Bordered) | Toggles between `[Re-Prepare Draft]` (`0`) and `[< Back Home]` (`1`). | Toggles between `0` and `1`. | Row `0`: Sends `{type:"discard_draft"}` and returns to `NEW_CHARGE_HUB`. Row `1`: Returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `NEW_CHARGE_HUB`. | Blocked until user exits modal. | Row `0`: `[Re-Prepare Draft]`. | Row `1`: `[< Back Home]`. | Zero financial action possible from this state. |
| **`6A` Waiting / Active Queue** (`ACTIVE_ORDER_QUEUE`) | Moves `queueActionIdx` up across available actions for current order. | Moves `queueActionIdx` down across available actions for current order. | Executes focused action: `[Next (i/K)]`, `[+ New Charge]`, `[Inspect ...XXXXXX]`, `[Cancel ...XXXXXX]` (opens `6C CANCEL_CONFIRM`), or `[< Back Home]`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `HOME_DASHBOARD`. | Jumps to top-level screen. | `[+ New Charge]` (for `pending`) or `[Inspect ...XXXXXX]` (for `underpaid` / problem). | Last row: `[< Back Home]`. | Focus is anchored by `selectedOrderCode`. When `snapshot` reports order transitioned to `paid`, transitions to `6D PAID_CELEBRATION`. |
| **`6C` Cancel Order Confirm** (`CANCEL_CONFIRM`, Bordered) | Toggles `cancelFocusIdx` between `0` (`[Keep Order (Safe)]`) and `1` (`[Cancel ...XXXXXX]`). | Toggles `cancelFocusIdx` between `0` and `1`. | **Row `0` (Safe Default):** Returns to `ACTIVE_ORDER_QUEUE` without cancelling. **Row `1`:** Sends `{type:"cancel", code}` (`backend/app/main.py:634-638`, NOT `cancel_order`) and returns to `ACTIVE_ORDER_QUEUE`. | Calls `shutDownPageContainer(1)` (OS exit; order is **not** cancelled). | Returns to `ACTIVE_ORDER_QUEUE` without cancelling. | Blocked inside confirmation modal. | **Row `0`: `[Keep Order (Safe)]`** (safe default prevents accidental cancellation). | Row `0`: `[Keep Order (Safe)]`. | If order transitions to `paid` in `snapshot` while `CANCEL_CONFIRM` is open, modal auto-dismisses into `6D PAID_CELEBRATION` and suppresses cancellation. |
| **`6D` Paid Celebration** (`PAID_CELEBRATION`) | Toggles between `[Done -> Home]` (`0`) and `[+ New Charge]` (`1`). | Toggles between `0` and `1`. | Dismisses celebration to `HOME_DASHBOARD` (or `ACTIVE_ORDER_QUEUE` if other orders remain open) or `NEW_CHARGE_HUB`. | Calls `shutDownPageContainer(1)` (OS exit). | Dismisses to `HOME_DASHBOARD`. | Jumps to top-level screen. | Row `0`: `[Done -> Home]`. | Row `0` (or automatic timeout after 4s when queue is empty). | Subsequent newly paid transitions queue behind the active celebration banner. |
| **`7` Transaction History** (`HISTORY_LIST`) | Moves `historyFocusIdx` up (`Filter` -> orders -> `[Load Older]` -> `[< Back Home]`). | Moves `historyFocusIdx` down. | On `[Filter: ...]`: cycles `ALL` / `PAID` / `ALERTS`. On order row: sends **PROPOSED (M7C)** `{type:"get_order", code}` and opens `HISTORY_DETAIL`. On `[Load Older]`: sends **PROPOSED (M7C)** `{type:"list_orders", before, limit}`. On `[< Back Home]`: returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `HOME_DASHBOARD`. | Jumps to top-level screen. | First order row (index `1`), or `[+ New Charge]` if history is empty. | Last row: `[< Back Home]`. | Anchor by `focusedOrderCode`; newly settled orders prepend above without shifting the seller's active selection off their focused `order.code`. |
| **`8` Transaction Detail** (`HISTORY_DETAIL`) | Moves `detailFocusIdx` up (`[Page 1/2 Toggle]`, `[Repeat Charge]`, `[< Back to List]`, `[< Back Home]`). | Moves `detailFocusIdx` down. | Row `0`: Toggles Page 1 (Amount & `@customer`) / Page 2 (Full `TILL-` code & **PROPOSED (M7C)** `order_detail.reconciliation`: `standard`, `delayed_confirmation` 24h grace, or read-only `allocation_correction` v5). Row `1`: Pre-fills `NEW_CHARGE_HUB` (does **not** auto-confirm). Row `2`: Returns to `HISTORY_LIST`. Row `3`: Returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `HISTORY_LIST`. | Jumps to top-level screen. | Row `0`: `[Page 2: Audit Info]` (on Page 1) or `[< Back to List]` (on Page 2). | Row `2`: `[< Back to List]` / Row `3`: `[< Back Home]`. | Read-only inspection; no glasses action can create, approve, or apply an offline schema v5 allocation correction. |
| **`9` Daily Summary** (`DAILY_SUMMARY`) | Moves `summaryFocusIdx` `(i - 1 + 3) % 3`. | Moves `summaryFocusIdx` `(i + 1) % 3`. | Row `0`: Opens `HISTORY_LIST` for today's `Asia/Dubai` orders. Row `1`: Opens `NEW_CHARGE_HUB`. Row `2`: Returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `HOME_DASHBOARD`. | Jumps to top-level screen. | Row `0`: `[View Today Orders]`. | Row `2`: `[< Back Home]`. | Live `snapshot` updates `today.total_nano` and `today.count` in-place. |
| **`10` Settings & System Status** (`SETTINGS_STATUS`) | Moves `settingsFocusIdx` up across actions. | Moves `settingsFocusIdx` down across actions. | Row `0`: Toggles Page 1 (Paired status & `watcher.status`) / Page 2 (Device/Gates). Row `1`: Sends `{type:"request_snapshot"}` (`backend/app/main.py:644-645`). Row `2`: Returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `HOME_DASHBOARD`. | Jumps to top-level screen. | Row `0`: `[Page 2: Gates]` (or `[Request Snapshot]` when degraded). | Last row: `[< Back Home]`. | Never displays tokens or pairing codes; shows `PAIRED` + `"Session active"`; re-pair wording only on the 0B guard. |
| **`11` Voice Shortcut** (`VOICE_SHORTCUT`) | Moves `voiceFocusIdx` up. | Moves `voiceFocusIdx` down. | When mic gated off: Row `0` opens `NEW_CHARGE_HUB`; Row `1` returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Stops mic capture (if active) and returns to `HOME_DASHBOARD`. | Jumps to top-level screen. | Row `0`: `[Go to + New Charge]`. | Last row: `[< Back Home]`. | Live microphone gates remain OFF (`snapshot.voice.live_configured === false`). |

---

## 5. Typography, Truncation & Render-Safety Contract

1. **Calibrated Line Budgets (`g2-app/src/lens-view-model.ts:56-62`, pending Mac simulator glyph calibration per `docs/50-m7a-simulator-acceptance-checklist.md`):**
   - **Normal lines (`status`, `primary`, `footer`):** `<= 28` ASCII characters (`LENS_SINGLE_LINE_BUDGET = 28`).
   - **Handle-only lines (`primary`):** `<= 34` ASCII characters (`LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS = 34`), holding only an optional focus prefix + `@` + a Telegram handle of `1..32` characters, and never sharing that line with any other field.
   - **Exact amounts on their own line:** Every exact GRAM amount (up to `19.999999999 GRAM` = `17` chars, or `20 GRAM` max per `voice_contracts.MAX_ORDER_NANO` in `backend/app/voice_contracts.py:9`) is rendered on its own dedicated line (`<= 28` chars) with zero rounding or truncation.
   - **No 42/44-column assumptions:** Because the Even G2 firmware uses a fixed proportional LVGL font whose glyph widths are NOT calibrated, all text budgets are strictly bounded to `28` (normal) and `34` (handle-only) characters, **pending Mac simulator glyph calibration (`docs/50-m7a-simulator-acceptance-checklist.md`)**.

2. **Zero-Truncation Financial Identity Rule (`CONFIRM_CHARGE` & `CANCEL_CONFIRM`):**
   - On `5A/5B Explicit Charge Confirmation` (`CONFIRM_CHARGE`) and `6C Cancel Order Confirmation` (`CANCEL_CONFIRM`), `primary` line 1 shows only the exact amount (`<amount> GRAM`, `<= 28` chars) and `primary` line 2 shows only `@<username>` (`<= 34` chars).
   - If any malformed payload or unrenderable customer identity (`validateCustomerIdentity` in `g2-app/src/lens-view-model.ts`) would cause `amount_nano` or `@username` to exceed its budget or substitute a placeholder, `confirmationBlocked` is set to `true` and the screen transitions to `5C CONFIRM_BLOCKED` with `[Send Request]` removed.

3. **Static Wireframe Artifact & Automated Budget Checker:**
   - The self-contained HTML wireframe gallery at [`docs/design/m7a/wireframes.html`](design/m7a/wireframes.html) includes an embedded budget checker (`auditScreenBudgets` / `computeGlobalStats`) that flags any normal line over `28` characters and any handle-only line over `34` characters across all 24 screen states.
   - **Calibration Boundary:** `docs/design/m7a/wireframes.html` is a static browser design artifact for reviewing information architecture, `28`/`34`-character budgets, and gesture transitions, **pending Mac simulator glyph calibration (`docs/50-m7a-simulator-acceptance-checklist.md`)**.
