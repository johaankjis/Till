# M7A Native Merchant Interaction Design (`576×288` Monochrome Lens)

## 1. Design Principles & Non-Negotiable Constraints

1. **Optical-First Glanceability (`<= 2` Seconds per Screen):**
   - Every screen uses Till's proven 3-region `TextContainerProperty` layout on the `576×288` monochrome green display (`16` greyscale levels, `textColor` `0..4`).
   - Region budgets:
     - `status` (`containerID = 1`, `32,20,512,36`, brightness `2`, `isEventCapture = 0`): max **1 line**, `<= 44` ASCII columns, `<= 120` UTF-8 bytes.
     - `primary` (`containerID = 2`, `24,68,528,88`, `paddingLength = 8`, brightness `4`, `isEventCapture = 1`): max **2 lines**, `<= 42` ASCII columns per line, `<= 220` UTF-8 bytes. Receives all `textEvent` (`CLICK_EVENT`, `SCROLL_TOP_EVENT`, `SCROLL_BOTTOM_EVENT`).
     - `footer` (`containerID = 3`, `32,168,512,76`, brightness `2`, `isEventCapture = 0`): max **2 lines**, `<= 44` ASCII columns per line, `<= 220` UTF-8 bytes.
   - All single-frame mutations stay strictly `<= 500` UTF-8 bytes per container so updates execute in-place via `textContainerUpgrade` without full-page rebuild flicker.
   - `rebuildPageContainer` is executed **only** when transitioning into or out of the bordered `confirm-card` variant (`5A Explicit Charge Confirmation` or `6B Cancel Order Confirmation`, where `primary` adds `borderWidth: 1, borderColor: 5, borderRdaius: 8`).

2. **Hardware Gesture Invariants:**
   - **Primary Core Gestures (`Up` / `Down` / `Click` / `DoubleClick`):** Every merchant workflow—creating a charge, choosing a customer, picking an amount preset or custom amount, confirming a charge, monitoring/cancelling open orders, inspecting history/details, viewing daily summary, and viewing settings/diagnostics—is 100% operable using **only**:
     - `SCROLL_TOP_EVENT` (`1`, swipe forward / simulator `"up"`): move focus up / increment stepper value.
     - `SCROLL_BOTTOM_EVENT` (`2`, swipe backward / simulator `"down"`): move focus down / decrement stepper value.
     - `CLICK_EVENT` (`0` / `undefined` inside `textEvent` or `sysEvent`): activate focused row or advance step.
     - `DOUBLE_CLICK_EVENT` (`3`): **unconditional OS exit** via `bridge.shutDownPageContainer(1)` on every screen and modal state. Double-tap is **never** intercepted for in-app Back.
   - **Explicit In-App `[< Back]` & `[⌂ Home]` Rows:** Because `DOUBLE_CLICK_EVENT` belongs to Even Hub OS exit, every subscreen provides an explicit, focusable `[< Back]` (or `[Cancel Draft]`) row reachable via `Up`/`Down` + `Click`.
   - **Optional Gated Accelerators (`LongPress` / `Menu`):**
     - `LONG_PRESS_EVENT` (`9`) is treated strictly as an optional feature-gated shortcut (`?longpress=1`, post-M7D hardware validation) that invokes the same non-destructive `Back / Cancel Draft` transition as clicking `[< Back]`. `LONG_PRESS_RELEASE_EVENT` (`10`) is unconditionally ignored.
     - `MenuContainerProperty` (`menuObject`) is treated strictly as an optional feature-gated top-level jump bar (`?nativeMenu=1`, post-M7D validation). It is **never** required and **never** performs a financial write (`prepare_charge`, `confirm`, `cancel_order`).

3. **Intentional Charge & Cancellation Safety:**
   - **No Blind Confirm:** Entering `5A Explicit Charge Confirmation` (`CONFIRM_READY`) always defaults focus to **`ACT: > [Confirm Charge]`** only after the seller explicitly selected the customer and amount on prior screens—or, for an asynchronous voice/push proposal (`voice.proposal`), defaults focus to **`ACT: > [Cancel Draft]`** if a local wizard was active, requiring an explicit `Up` + `Click` to confirm.
   - **Delivery Identity Guard (`committedConfirmDeliveryIdentity`):** Before transmitting `{type: "confirm", draft_id}`, the client verifies that the currently rendered `status|primary|footer` text in the lens matches `committedConfirmDeliveryIdentity` (`customer_id` + `customer_username` + `amount_nano` + `draft_id`) and that neither handle nor amount was truncated or substituted (`renderSafety.confirmEnabled === true`).
   - **Single-Flight Lock (`prepareInFlight` / `confirmInFlight` / `cancelInFlight`):** Repeated `Click` events while a request is in flight are dropped at the state-machine boundary.
   - **Safe Background WebSocket Reconciliation:** Incoming `snapshot`, `order`, `paid`, or `problem` events update the background store (`open_orders`, `recent_terminal_orders`, `today`, `problems`) **without** stealing the seller's active screen or resetting focus row index during `NEW_CHARGE_*` or `HISTORY_*` navigation. Focus is keyed by immutable entity ID (`customer_id`, `preset_nano`, `order.code`, `problem.key`), falling back to clamped index only if the focused entity disappears.

---

## 2. Navigation State Machine (Mermaid Diagram)

The canonical Mermaid state diagram below is also saved as a standalone file at [`docs/design/m7a/navigation-state-machine.mmd`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/docs/design/m7a/navigation-state-machine.mmd).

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

    BOOT_CONNECTING --> HOME_DASHBOARD: snapshot received
    BOOT_CONNECTING --> GUARD_UNPAIRED: WS 4401 / missing token
    BOOT_CONNECTING --> GUARD_ORIGIN: WS 4403
    BOOT_CONNECTING --> GUARD_OFFLINE: WS close / timeout
    GUARD_OFFLINE --> HOME_DASHBOARD: auto-reconnect + snapshot
    GUARD_UNPAIRED --> BOOT_CONNECTING: Click [Retry Connect]

    state "1. Home Dashboard (HOME_DASHBOARD)" as HOME_DASHBOARD
    state "2. New Charge Hub (NEW_CHARGE_HUB)" as NEW_CHARGE_HUB
    state "3. Customer Selection (CUSTOMER_SELECT)" as CUSTOMER_SELECT
    state "4A. Amount Presets (AMOUNT_PRESET)" as AMOUNT_PRESET
    state "4B. Custom Amount Stepper (AMOUNT_CUSTOM)" as AMOUNT_CUSTOM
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
    NEW_CHARGE_HUB --> CONFIRM_CHARGE: Click [Prepare Draft] -> confirm msg
    NEW_CHARGE_HUB --> HOME_DASHBOARD: Click [< Back Home]

    CUSTOMER_SELECT --> NEW_CHARGE_HUB: Click [@customer] (sets draft customer)
    CUSTOMER_SELECT --> NEW_CHARGE_HUB: Click [< Back]

    AMOUNT_PRESET --> NEW_CHARGE_HUB: Click [0.5 / 1 / 2 / 5 / 10 GRAM]
    AMOUNT_PRESET --> AMOUNT_CUSTOM: Click [Custom Stepper...]
    AMOUNT_PRESET --> NEW_CHARGE_HUB: Click [< Back]

    AMOUNT_CUSTOM --> NEW_CHARGE_HUB: Click [Use X.XX GRAM]
    AMOUNT_CUSTOM --> AMOUNT_PRESET: Click [< Back to Presets]

    CONFIRM_CHARGE --> ACTIVE_ORDER_QUEUE: Click [Confirm Charge] -> order created
    CONFIRM_CHARGE --> CONFIRM_BLOCKED: Draft TTL expired / identity unsafe
    CONFIRM_CHARGE --> NEW_CHARGE_HUB: Click [Edit / Cancel Draft]
    CONFIRM_BLOCKED --> NEW_CHARGE_HUB: Click [Re-Prepare Draft]

    ACTIVE_ORDER_QUEUE --> CANCEL_CONFIRM: Click [Cancel #CODE]
    ACTIVE_ORDER_QUEUE --> HISTORY_DETAIL: Click [Inspect #CODE]
    ACTIVE_ORDER_QUEUE --> NEW_CHARGE_HUB: Click [+ New Charge]
    ACTIVE_ORDER_QUEUE --> HOME_DASHBOARD: Click [< Back Home]
    ACTIVE_ORDER_QUEUE --> PAID_CELEBRATION: paid event (full / overpaid)

    CANCEL_CONFIRM --> ACTIVE_ORDER_QUEUE: Click [Keep Waiting] or [Confirm Cancel]

    PAID_CELEBRATION --> HOME_DASHBOARD: Click [Done] or 4s auto-advance (if Queue=0)
    PAID_CELEBRATION --> ACTIVE_ORDER_QUEUE: Click [Next Open Order] (if Queue>0)

    HISTORY_LIST --> HISTORY_DETAIL: Click [Order Row #CODE]
    HISTORY_LIST --> HOME_DASHBOARD: Click [< Back Home]

    HISTORY_DETAIL --> HISTORY_LIST: Click [< Back to List]
    HISTORY_DETAIL --> NEW_CHARGE_HUB: Click [Repeat Customer/Amt]

    DAILY_SUMMARY --> HISTORY_LIST: Click [View Today Orders]
    DAILY_SUMMARY --> HOME_DASHBOARD: Click [< Back Home]

    SETTINGS_STATUS --> HOME_DASHBOARD: Click [< Back Home]

    VOICE_SHORTCUT --> CONFIRM_CHARGE: Simulated / Gated Voice Proposal
    VOICE_SHORTCUT --> HOME_DASHBOARD: Click [< Back Home]
```

---

## 3. Screen-by-Screen Specification & Pure ASCII Wireframes (`576×288`)

Each wireframe below depicts the exact 3-region character grid (`status` = 1 line max 44 chars; `primary` = 2 lines max 42 chars; `footer` = 2 lines max 44 chars). Focused interactive items are prefixed with `>` and enclosed in `[...]`. Scrollable menus show the position indicator `(i/N)` in `status` or `footer` and display the active focused action on `footer` line 1 (`ACT: > [...]`) with the next/adjacent option or gesture hint on `footer` line 2.

### 3.1 Experience 1: Home Dashboard (`HOME_DASHBOARD`)

- **Purpose:** Merchant's primary landing screen at the counter. Shows live connection/watcher badge, open-order count, alert count (`UNDERPAID` / `EXPIRED` / `UNCLAIMED`), today's effective GRAM total (including schema v4 delayed confirmations and schema v5 allocation corrections), and a 6-item vertical action ring navigated by `Up`/`Down` + `Click`.
- **Action Ring Items (`homeFocusIndex` `0..5`):**
  1. `[+ New Charge]` (Default focus `0` when no `UNDERPAID` alert is pending)
  2. `[Active Queue (N)]` (Default focus `1` when an `UNDERPAID` or `AWAITING_PAYMENT` order requires immediate counter attention)
  3. `[History (M)]`
  4. `[Today Summary]`
  5. `[System Status]`
  6. `[Voice Shortcut]`

#### Variant 1A: Idle / Ready Counter (No Open Orders, Clean Health)
```text
+--------------------------------------------+
| TILL ● LIVE              TODAY 3.5G (4 OK) |  <- status (ID 1, bright 2)
+--------------------------------------------+
| READY FOR CHARGE                           |  <- primary (ID 2, bright 4, capture=1)
| Last: #V8M3K2 1 GRAM PAID (@customer_a)    |
+--------------------------------------------+
| ACT (1/6): > [+ New Charge]                |  <- footer (ID 3, bright 2)
| Next: [History (4)]  •  Swipe:Menu Tap:Go  |
+--------------------------------------------+
```

#### Variant 1B: Active Counter with Open Order & Attention Alert (`UNDERPAID`)
```text
+--------------------------------------------+
| TILL ● LIVE  !1 ALERT    TODAY 3.5G (4 OK) |  <- status
+--------------------------------------------+
| ! #Q7N4P9 UNDERPAID 0.6/1 GRAM (@cust_b)   |  <- primary
| Need 0.4 GRAM  •  Queue: 2 open            |
+--------------------------------------------+
| ACT (2/6): > [Active Queue (2 / 1 Alert)]  |  <- footer
| Next: [+ New Charge] •  Swipe:Menu Tap:Go  |
+--------------------------------------------+
```

---

### 3.2 Experience 2: New Charge Hub (`NEW_CHARGE_HUB`)

- **Purpose:** Lets the merchant review or change the draft `Customer` and `Amount` before triggering `{type: "prepare_charge"}`. Remembers the most recently selected customer (or defaults to the single registered customer when `customers.length === 1`) and defaults amount to `1 GRAM` (configurable preset), cutting repeat counter sales to **2 taps** (`[+ New Charge]` -> `[Prepare Draft]` -> `[Confirm Charge]`).
- **Action Ring Items (`hubFocusIndex` `0..3`):**
  1. `[Prepare Draft ->]` (Default focus `0` when both `draftCustomer` and `draftAmountNano` are valid)
  2. `[Customer: @handle]` (Default focus `1` when multiple customers exist and none selected yet)
  3. `[Amount: X.XX GRAM]`
  4. `[< Back Home]`

```text
+--------------------------------------------+
| NEW CHARGE DRAFT               STEP 1 OF 2 |  <- status
+--------------------------------------------+
| TO: @alex_dubai                            |  <- primary
| AMT: 1 GRAM                                |
+--------------------------------------------+
| ACT (1/4): > [Prepare Draft ->]            |  <- footer
| Next: [Customer: @alex_dubai] • Swipe/Tap  |
+--------------------------------------------+
```

---

### 3.3 Experience 3: Customer Selection (`CUSTOMER_SELECT`)

- **Purpose:** Scrollable list of seller-registered Telegram customers (`seller_customers` joined via `/start join_<slug>`).
- **Ordering:** Most-recently-charged customers first, then alphabetical by `@username`, followed by `[< Back to New Charge]` at index `N`.
- **Long-Handle Rule:** In the picker list (`CUSTOMER_SELECT`), handles up to `28` characters render in full on `primary` line 1 (`> @...`). Handles `29..32` characters (Telegram's 32-char maximum) render in full on `primary` line 1 (`<= 42` chars easily fits `@` + 32 chars = 33 chars!). Thus **no registered Telegram `@username` ever requires truncation on a dedicated line**. If a customer has no current Telegram `@username` (`username == null`), the row renders `ID#1042 (No @username - Blocked)` and clicking it shows an inline notice explaining that a public `@username` is required before preparing a charge.

#### Variant 3A: Standard Registered Customer List
```text
+--------------------------------------------+
| SELECT CUSTOMER                      (1/4) |  <- status
+--------------------------------------------+
| > @alex_dubai                   (Last: 1G) |  <- primary
|   @maria_coffee_roasters        (Last: 2G) |
+--------------------------------------------+
| ACT: > [Use @alex_dubai]                   |  <- footer
| Down: @maria_coffee_roasters  • [< Back]   |
+--------------------------------------------+
```

#### Variant 3B: Maximum-Length 32-Character Telegram Handle (Full, Untruncated)
```text
+--------------------------------------------+
| SELECT CUSTOMER                      (3/4) |  <- status
+--------------------------------------------+
| > @merchant_vip_customer_dubai_2026        |  <- primary (33 chars: fits 42-col budget)
|   Last order: 5 GRAM PAID                  |
+--------------------------------------------+
| ACT: > [Use @merchant_vip_customer_dubai_2026] | <- footer (44 chars exact)
| Down: [< Back to New Charge]  • Swipe/Tap  |
+--------------------------------------------+
```

#### Variant 3C: Empty Customer Roster (`customers.length === 0`)
```text
+--------------------------------------------+
| SELECT CUSTOMER                    0 FOUND |  <- status
+--------------------------------------------+
| NO CUSTOMERS JOINED YET                    |  <- primary
| Buyer sends /start join_<slug> to Till Bot |
+--------------------------------------------+
| ACT (1/2): > [Refresh Customer List]       |  <- footer
| Next: [< Back Home]  •  Swipe/Tap          |
+--------------------------------------------+
```

---

### 3.4 Experience 4: Amount Presets & Custom Amount Stepper (`AMOUNT_PRESET` & `AMOUNT_CUSTOM`)

- **Purpose:** Fast preset selection for common counter prices plus a precision increment/decrement stepper for arbitrary amounts within backend bounds (`1` nano up to `20 GRAM` = `20_000_000_000` nano).
- **Preset Ring (`AMOUNT_PRESET`, `0..6`):**
  - `0`: `[0.5 GRAM]` (`500000000` nano — M2 legacy demo parity)
  - `1`: `[1 GRAM]` (`1000000000` nano — M6 live validation default)
  - `2`: `[2 GRAM]` (`2000000000` nano)
  - `3`: `[5 GRAM]` (`5000000000` nano)
  - `4`: `[10 GRAM]` (`10000000000` nano)
  - `5`: `[Custom Amount Stepper...]`
  - `6`: `[< Back to New Charge]`
- **Custom Amount Stepper (`AMOUNT_CUSTOM`):**
  - Uses a **2-mode gesture pattern** so `Up`/`Down`/`Click` suffice without a keyboard:
    - **Browse Mode (`stepperEditLocked = false`):** `Up`/`Down` moves focus across:
      1. `[Adjust + / - (Step: 0.5 GRAM)]`
      2. `[Cycle Step Size: 0.1G | 0.5G | 1G | 5G]`
      3. `[Use Amount: X.X GRAM ->]`
      4. `[< Back to Presets]`
    - **Value Adjust Mode (`stepperEditLocked = true`, entered by clicking row 1):**
      - `Up` (`SCROLL_TOP_EVENT`): `+step` (clamped to `20 GRAM` max).
      - `Down` (`SCROLL_BOTTOM_EVENT`): `-step` (clamped to `0.1 GRAM` min).
      - `Click` (`CLICK_EVENT`): locks value and jumps focus directly to `[Use Amount: X.X GRAM ->]`.

#### Variant 4A: Amount Preset Selector (`AMOUNT_PRESET`)
```text
+--------------------------------------------+
| SELECT AMOUNT      TO @alex_dubai    (2/7) |  <- status
+--------------------------------------------+
| > 1 GRAM                        (Standard) |  <- primary
|   2 GRAM  •  5 GRAM  •  10 GRAM  • Custom  |
+--------------------------------------------+
| ACT: > [Select 1 GRAM]                     |  <- footer
| Up: 0.5 GRAM  •  Down: 2 GRAM / Custom     |
+--------------------------------------------+
```

#### Variant 4B: Custom Amount Stepper — Value Adjust Mode (`AMOUNT_CUSTOM`)
```text
+--------------------------------------------+
| CUSTOM AMOUNT      STEP: 0.5 GRAM   [EDIT] |  <- status
+--------------------------------------------+
| AMOUNT: 3.5 GRAM                           |  <- primary
| Bounds: 0.1 .. 20 GRAM  (To: @alex_dubai)  |
+--------------------------------------------+
| UP: +0.5 GRAM        DOWN: -0.5 GRAM       |  <- footer
| TAP: > [Lock 3.5 GRAM & Continue]          |
+--------------------------------------------+
```

---

### 3.5 Experience 5: Explicit Charge Confirmation (`CONFIRM_CHARGE` & `CONFIRM_BLOCKED`)

- **Purpose:** High-friction financial gate before creating a live order and dispatching a Telegram payment deep-link invoice to the customer.
- **Visual Distinction:** Uses the `confirm-card` container style (`primary` has `borderWidth: 1, borderColor: 5, borderRdaius: 8`), triggered via a single `rebuildPageContainer` on entry and cleared on exit.
- **Exact Display Contract:**
  - `primary` line 1 shows the **exact, untruncated** amount (`CHARGE <amount> GRAM`).
  - `primary` line 2 shows the **exact, untruncated** recipient handle (`TO @<username>`).
  - `status` shows `CONFIRM CHARGE`, the short draft token (`DFT#...`), and remaining draft validity (`TTL 118s`).
- **Action Ring (`confirmFocusIndex` `0..1`):**
  - `0`: `[Confirm & Send Invoice]` (Default focus when initiated from local `NEW_CHARGE_HUB`; disabled/replaced if `renderSafety.confirmEnabled === false` or `confirmInFlight === true`)
  - `1`: `[Cancel / Edit Draft]` (Default focus when a remote/voice proposal arrives while the seller was viewing another screen)

#### Variant 5A: Standard Explicit Confirmation (`confirm-card` Bordered)
```text
+--------------------------------------------+
| CONFIRM CHARGE      DFT#c91a      TTL 118s |  <- status
+============================================+
| CHARGE 1 GRAM                              |  <- primary (bordered: width=1, color=5, r=8)
| TO @alex_dubai                             |
+============================================+
| ACT (1/2): > [Confirm & Send Invoice]      |  <- footer
| Down: [Cancel / Edit Draft]  •  Tap:Send   |
+--------------------------------------------+
```

#### Variant 5B: Extreme Amount & Long 32-Character Handle Confirmation (Full, Untruncated)
```text
+--------------------------------------------+
| CONFIRM CHARGE      DFT#f402      TTL 114s |  <- status
+============================================+
| CHARGE 19.999999999 GRAM                   |  <- primary (24 chars <= 42 cols: exact!)
| TO @merchant_vip_customer_dubai_2026       |  <- primary (36 chars <= 42 cols: exact!)
+============================================+
| ACT (1/2): > [Confirm & Send Invoice]      |  <- footer
| Down: [Cancel / Edit Draft]  •  Tap:Send   |
+--------------------------------------------+
```

#### Variant 5C: Blocked / Stale Draft (`CONFIRM_BLOCKED`)
- Triggered if the draft expires (`TTL 0s`), the WebSocket disconnects before confirmation, or `assessConfirmRenderSafety` detects missing/ambiguous customer or amount identity. `[Confirm & Send Invoice]` is **removed** from the action ring so no tap can dispatch a charge.
```text
+--------------------------------------------+
| ! DRAFT EXPIRED OR BLOCKED        DFT#c91a |  <- status
+============================================+
| CANNOT CONFIRM: DRAFT EXPIRED (120S TTL)   |  <- primary (bordered)
| 1 GRAM to @alex_dubai was NOT sent         |
+============================================+
| ACT (1/2): > [Re-Prepare Fresh Draft]      |  <- footer
| Down: [< Back Home]  •  No charge created  |
+--------------------------------------------+
```

---

### 3.6 Experience 6: Waiting / Progress, Active Queue & Cancel Order (`ACTIVE_ORDER_QUEUE`, `CANCEL_CONFIRM`, `PAID_CELEBRATION`)

- **Purpose:** Real-time monitoring of created orders (`AWAITING_PAYMENT`, `UNDERPAID`) and attention alerts (`EXPIRED`, `UNCLAIMED_PAYMENT`), with non-destructive switching across multiple concurrent open orders and a 2-step confirmation guard before cancelling an open order.
- **Queue Navigation (`ACTIVE_ORDER_QUEUE`):**
  - If `open_orders.length + problems.length > 0`, `primary` displays the currently selected queue item (`queueIndex` `1..K`).
  - `footer` provides an action ring for the active item:
    1. `[Next Item in Queue (i/K)]` (shown when `K > 1`)
    2. `[+ New Charge]` (allows starting another customer's order while an existing order waits on-chain)
    3. `[Inspect Details #CODE]`
    4. `[Cancel Order #CODE...]` (only for `AWAITING_PAYMENT` or `UNDERPAID`; opens `6B Cancel Order Confirm`)
    5. `[< Back Home]`

#### Variant 6A: Waiting for On-Chain Payment (`AWAITING_PAYMENT`)
```text
+--------------------------------------------+
| WAITING (1/1 OPEN)   ● WATCHER OK  11:42s  |  <- status
+--------------------------------------------+
| #K4M8P2  1 GRAM              @alex_dubai   |  <- primary
| Invoice sent in Telegram  •  0 / 1 GRAM    |
+--------------------------------------------+
| ACT (1/4): > [+ New Charge]                |  <- footer
| Down: [Cancel Order #K4M8P2...] • [< Home] |
+--------------------------------------------+
```

#### Variant 6B: Partial Payment Received (`UNDERPAID`) — Deficit & Remaining Window
```text
+--------------------------------------------+
| ! UNDERPAID (1/2)    ● WATCHER OK  08:15s  |  <- status
+--------------------------------------------+
| ! #Q7N4P9  GOT 0.6 OF 1 GRAM  @cust_b      |  <- primary
| STILL NEED 0.4 GRAM  (Same memo #Q7N4P9)   |
+--------------------------------------------+
| ACT (1/5): > [Inspect Details #Q7N4P9]     |  <- footer
| Down: [Next Queue Item (2/2)] • [Cancel..] |
+--------------------------------------------+
```

#### Variant 6C: Explicit Cancel Order Confirmation (`CANCEL_CONFIRM`, Bordered)
- **Safety Rule:** Focus **always** defaults to `ACT (1/2): > [Keep Waiting (Do Not Cancel)]` so an accidental double-click/tap burst cannot cancel an active invoice whose payment may already be in flight on TON.
```text
+--------------------------------------------+
| CANCEL OPEN ORDER?     #K4M8P2     11:20s  |  <- status
+============================================+
| CANCEL #K4M8P2 (1 GRAM @alex_dubai)?       |  <- primary (bordered)
| Late on-chain transfers go to audit/review |
+============================================+
| ACT (1/2): > [Keep Waiting (Safe)]         |  <- footer
| Down: [Confirm Cancel #K4M8P2]  • Swipe    |
+--------------------------------------------+
```

#### Variant 6D: Payment Confirmed Celebration (`PAID_CELEBRATION`)
- Triggered when `{type: "paid"}` arrives for a tracked order. Displays for 4 seconds or until the merchant taps `[Done / Home]` (or `[Next Open Order]` if another order remains open).
```text
+--------------------------------------------+
| ✓ PAYMENT CONFIRMED      TODAY 4.5G (5 OK) |  <- status
+--------------------------------------------+
| ✓ PAID 1 GRAM                   #K4M8P2    |  <- primary
| From @alex_dubai  (1.0 / 1 GRAM settled)   |
+--------------------------------------------+
| ACT (1/2): > [Done -> Home Dashboard]      |  <- footer
| Down: [+ New Charge]  •  Tap to dismiss    |
+--------------------------------------------+
```

---

### 3.7 Experience 7: Transaction History (`HISTORY_LIST`)

- **Purpose:** Scrollable chronological log of all active, settled (`PAID`), `UNDERPAID`, `EXPIRED`, and `CANCELLED` orders, including audit-trail markers for schema v4 delayed confirmations (`[LATE-OK]`) and schema v5 audited late-payment allocation corrections (`[CORR-OK]`).
- **Filter Tabs (Top of Ring or Cycle Row):**
  - Row `0`: `[Filter: ALL (12) | PAID (9) | ALERTS (3)]` — `Click` cycles filter mode in-place.
  - Rows `1..M`: Order summary rows `#CODE  <STATUS>  <EFFECTIVE>/<EXPECTED>G  @customer`.
  - Row `M+1`: `[Load Older Orders...]` (when `has_more === true` via cursor pagination).
  - Row `M+2`: `[< Back Home]`.

#### Variant 7A: Standard History List with Audit Badges
```text
+--------------------------------------------+
| HISTORY (ALL: 12)                    (2/14)|  <- status
+--------------------------------------------+
| > #K4M8P2 PAID 1G         @alex_dubai 14:22|  <- primary
|   #W8R2T5 PAID* 1G [CORR] @omar_tea   13:05|
+--------------------------------------------+
| ACT: > [Inspect #K4M8P2]                   |  <- footer
| Up: [Filter: ALL] • Down: #W8R2T5 [CORR]   |
+--------------------------------------------+
```

#### Variant 7B: Empty History State
```text
+--------------------------------------------+
| HISTORY (ALL: 0)                     EMPTY |  <- status
+--------------------------------------------+
| NO TRANSACTIONS RECORDED YET               |  <- primary
| Create a charge to send your first invoice |
+--------------------------------------------+
| ACT (1/2): > [+ New Charge]                |  <- footer
| Down: [< Back Home]  •  Swipe/Tap          |
+--------------------------------------------+
```

---

### 3.8 Experience 8: Transaction Detail (`HISTORY_DETAIL`)

- **Purpose:** Full lens inspection of a single order (`#CODE`), including collision-extended `12`-character reference codes (`7F3K9Q2M6R8X`), expected vs. effective received GRAM, customer `@username`, timestamps (`Asia/Dubai` `HH:MM:SS`), and explicit explanation of how the order was settled (standard in-window transfer, schema v4 `delayed_confirmations` grace credit, schema v5 `allocation_corrections` audited reallocation, or remaining `UNDERPAID` deficit).
- **Detail Pages (`detailPageIndex` `0..1`, cycled via `Up`/`Down` or `[Next Page (1/2)]`):**
  - **Page 1 (Financial & Customer Summary):** Reference code, status badge, effective/expected GRAM, customer handle, created/settled timestamps.
  - **Page 2 (On-Chain & Audit Provenance):** Settlement path (`Standard`, `v4 Grace Window`, `v5 Audited Correction #ID`, or `Unclaimed / Late`), tx hash short prefix (`tx:9f4a..c81e`), chain time vs. observed time.

#### Variant 8A: Standard Settled Order (`PAID`)
```text
+--------------------------------------------+
| ORDER #K4M8P2             PAID • PAGE 1/2  |  <- status
+--------------------------------------------+
| 1 GRAM RECEIVED (1.0 / 1 GRAM)             |  <- primary
| From @alex_dubai  •  Paid 14:22:09 GST     |
+--------------------------------------------+
| ACT (1/3): > [Page 2: On-Chain & Audit]    |  <- footer
| Down: [Repeat 1G to @alex_dubai] • [< List]|
+--------------------------------------------+
```

#### Variant 8B: Schema v5 Audited Allocation Correction (`PAID [CORR-v5]`)
- **Accounting Integrity Note:** When a late on-chain transfer was reconciled via an append-only `allocation_corrections` row (schema v5, [`docs/43-late-payment-allocation-correction-proposal.md`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/docs/43-late-payment-allocation-correction-proposal.md)), the detail view surfaces both the effective credit (`1 GRAM`) and the immutable audit badge (`AUDITED CORR #AC-01`) so the merchant understands why an initially expired order is now credited.
```text
+--------------------------------------------+
| ORDER #W8R2T5       PAID [CORR] • PAGE 2/2 |  <- status
+--------------------------------------------+
| SETTLED VIA AUDITED CORRECTION (SCHEMA V5) |  <- primary
| 1 GRAM late tx credited • Paid 13:05:44    |
+--------------------------------------------+
| ACT (1/3): > [< Back to History List]      |  <- footer
| Down: [Page 1: Customer Summary] • [Home]  |
+--------------------------------------------+
```

#### Variant 8C: Schema v4 Grace-Window Delayed Confirmation (`PAID [GRACE-v4]`)
```text
+--------------------------------------------+
| ORDER #M3P9X1      PAID [GRACE] • PAGE 2/2 |  <- status
+--------------------------------------------+
| SETTLED IN 60S EXPIRY GRACE (SCHEMA V4)    |  <- primary
| Chain time <= expiry+60s • Obs 12:41:03    |
+--------------------------------------------+
| ACT (1/3): > [< Back to History List]      |  <- footer
| Down: [Page 1: Customer Summary] • [Home]  |
+--------------------------------------------+
```

#### Variant 8D: Collision-Extended 12-Character Order Reference (`12` Uppercase Alphanumeric)
```text
+--------------------------------------------+
| ORDER #7F3K9Q2M6R8X    EXPIRED • PAGE 1/2  |  <- status
+--------------------------------------------+
| 0 / 2.5 GRAM RECEIVED (EXPIRED 15M TTL)    |  <- primary
| Buyer: @maria_coffee_roasters  •  11:15:00 |
+--------------------------------------------+
| ACT (1/3): > [Repeat 2.5G to @maria_...]   |  <- footer
| Down: [< Back to History List]  •  [Home]  |
+--------------------------------------------+
```

---

### 3.9 Experience 9: Daily Summary (`DAILY_SUMMARY`)

- **Purpose:** At-a-glance shift reconciliation for the current `Asia/Dubai` business day (`00:00:00+04:00` boundary), broken down into:
  - Total effective GRAM credited today (`today.total_received_paid_nano`, which includes standard payments + schema v4 delayed confirmations + schema v5 allocation corrections whose `paid_at` falls in today's `Asia/Dubai` window).
  - Count of `PAID` orders (`today.paid_orders_count`).
  - Breakdown of standard vs. reconciled (`v4 grace` + `v5 correction`) settlements and any open/unresolved alerts (`UNDERPAID`, `EXPIRED`, `UNCLAIMED`).

```text
+--------------------------------------------+
| TODAY SUMMARY (ASIA/DUBAI)      2026-03-31 |  <- status
+--------------------------------------------+
| TOTAL CREDITED: 6.5 GRAM  (7 PAID ORDERS)  |  <- primary
| Std: 6 (5.5G) • Audited/Grace: 1 (1G) • !0 |
+--------------------------------------------+
| ACT (1/3): > [View Today's Orders]         |  <- footer
| Down: [+ New Charge]  •  [< Back Home]     |
+--------------------------------------------+
```

---

### 3.10 Experience 10: Settings & System Status (`SETTINGS_STATUS`)

- **Purpose:** Hardware, transport, and backend watcher diagnostics for counter troubleshooting without opening the phone or browser console.
- **Diagnostic Pages (`settingsPageIndex` `0..1`):**
  - **Page 1 (Connectivity & Watcher Health):** WebSocket state (`CONNECTED` / `OFFLINE`), TON Watcher status (`ok` / `catching_up` / `provider_lagging` / `error`), last checkpoint age (`lag: 2s`), registered customer count, and seller slug (`join_<slug>`).
  - **Page 2 (Device & Gate Capabilities):** Runtime mode (`EvenHub Bridge` vs. `Preview`), SDK version (`0.0.16`), active gesture gates (`Core 4-Gesture`, `LongPress: OFF`, `NativeMenu: OFF`, `NativeMic: GATED-OFF`), and OS exit reminder (`Double-Tap Temple = Exit to Even OS`).

#### Variant 10A: Healthy System Status (Page 1/2)
```text
+--------------------------------------------+
| SYSTEM STATUS                  PAGE 1 OF 2 |  <- status
+--------------------------------------------+
| WS: CONNECTED  •  TON WATCHER: OK (LAG 2S) |  <- primary
| Customers: 4 joined  •  Bot: join_tillcafe |
+--------------------------------------------+
| ACT (1/3): > [Page 2: Device & Gates]      |  <- footer
| Down: [Force Snapshot Sync] • [< Back Home]|
+--------------------------------------------+
```

#### Variant 10B: Degraded TON Provider / Watcher Catching Up (`provider_lagging` / `catching_up`)
```text
+--------------------------------------------+
| ! SYSTEM STATUS: WATCHER LAG   PAGE 1 OF 2 |  <- status
+--------------------------------------------+
| WS: CONNECTED  •  WATCHER: CATCHING_UP 38S |  <- primary
| New charges paused if provider is unhealthy|
+--------------------------------------------+
| ACT (1/3): > [Retry Health / Sync Now]     |  <- footer
| Down: [Page 2: Device & Gates] • [< Home]  |
+--------------------------------------------+
```

#### Variant 10C: Device & Feature-Gate Diagnostics (Page 2/2)
```text
+--------------------------------------------+
| DEVICE & GATES                 PAGE 2 OF 2 |  <- status
+--------------------------------------------+
| BRIDGE: EVEN_HUB 0.0.16  •  576x288 MONO   |  <- primary
| Gates: Core4=ON LongPress=OFF Mic=GATED    |
+--------------------------------------------+
| ACT (1/2): > [< Back Home]                 |  <- footer
| Down: [Page 1: Connectivity] (2xTap=OS Exit|
+--------------------------------------------+
```

---

### 3.11 Experience 11: Future Voice Shortcut (`VOICE_SHORTCUT`)

- **Purpose:** Preserves Till's voice-to-charge architecture (`"Charge @alex 1 GRAM"`) as an explicit, isolated entry point while honoring the M5C hardware gate (`nativeMicGateEnabled` defaults to `false` until PCM `audioEvent` passes the live proof gate in `g2-app/src/probe.ts`).
- **Behavior:**
  - When `nativeMicGateEnabled === false` (default in M7A–M7C): Explains clearly that native G2 microphone streaming is gated off and directs the seller to `[+ New Charge]` (2-tap preset flow), while providing an explicit `[Simulate Voice Proposal (Dev/Demo)]` row only when `demoMode` or `?voiceSim=1` is enabled.
  - When `nativeMicGateEnabled === true` (future hardware-verified gate): Clicking `[Hold/Tap to Speak Charge]` opens `bridge.audioControl(true)`, streams `16 kHz` PCM to the backend voice intent parser, and routes the resulting proposal directly into `5A Explicit Charge Confirmation` (`CONFIRM_CHARGE`) with focus on `[Confirm & Send Invoice]`.

```text
+--------------------------------------------+
| VOICE SHORTCUT              MIC: GATED OFF |  <- status
+--------------------------------------------+
| NATIVE G2 MIC STREAMING IS GATED (M5C)     |  <- primary
| Use [+ New Charge] for 2-tap counter sales |
+--------------------------------------------+
| ACT (1/2): > [Go to + New Charge]          |  <- footer
| Down: [< Back Home]  •  Swipe/Tap          |
+--------------------------------------------+
```

---

### 3.12 Transport & Authentication Guard Screens (`0A`–`0D`)

#### 0A: Initial Handshake (`BOOT_CONNECTING`)
```text
+--------------------------------------------+
| TILL • CONNECTING...               WS INIT |  <- status
+--------------------------------------------+
| CONNECTING TO TILL MERCHANT BACKEND        |  <- primary
| Loading seller snapshot & active orders... |
+--------------------------------------------+
| ACT: > [Cancel / Retry Handshake]          |  <- footer
| Double-Tap Temple: Exit to Even Hub OS     |
+--------------------------------------------+
```

#### 0B: Unpaired / Session Token Invalid (`GUARD_UNPAIRED`, WS Close `4401`)
```text
+--------------------------------------------+
| ! SESSION AUTH REQUIRED          CODE 4401 |  <- status
+--------------------------------------------+
| GLASSES NOT PAIRED OR TOKEN EXPIRED        |  <- primary
| Pair lens URL with ?token=<seller_token>   |
+--------------------------------------------+
| ACT: > [Retry Connection]                  |  <- footer
| Double-Tap Temple: Exit to Even Hub OS     |
+--------------------------------------------+
```

#### 0C: Origin Rejected (`GUARD_ORIGIN`, WS Close `4403`)
```text
+--------------------------------------------+
| ! ORIGIN BLOCKED                 CODE 4403 |  <- status
+--------------------------------------------+
| WEBVIEW ORIGIN NOT IN ALLOWED_ORIGINS      |  <- primary
| Check backend TILL_ALLOWED_ORIGINS config  |
+--------------------------------------------+
| ACT: > [Retry Connection]                  |  <- footer
| Double-Tap Temple: Exit to Even Hub OS     |
+--------------------------------------------+
```

#### 0D: Offline / Reconnecting During Active Shift (`GUARD_OFFLINE`)
- If the WebSocket drops mid-shift, any active `CONFIRM_CHARGE` draft is immediately disarmed (`CONFIRM_BLOCKED`) so the seller cannot tap confirm on a dead socket. Cached read-only screens (`ACTIVE_ORDER_QUEUE`, `HISTORY_LIST`, `DAILY_SUMMARY`) remain viewable with an `! OFFLINE` banner in `status`.
```text
+--------------------------------------------+
| ! TILL OFFLINE (RETRY IN 2S)   CACHED VIEW |  <- status
+--------------------------------------------+
| CONNECTION LOST — AUTO-RECONNECTING        |  <- primary
| New charges paused until WS reconnects     |
+--------------------------------------------+
| ACT (1/2): > [Reconnect Now]               |  <- footer
| Down: [View Cached History/Queue]          |
+--------------------------------------------+
```

---

## 4. Complete Screen-by-Screen Gesture Mapping Table

Every screen defines deterministic behavior for the 4 baseline hardware gestures (`Up`, `Down`, `Click`, `DoubleClick`) plus the 2 optional feature-gated accelerators (`LongPress` via `?longpress=1`, `Menu` via `?nativeMenu=1`), default focus row, Back/Home navigation path, and safe interruption behavior.

| Screen ID & Name | `Up` (`SCROLL_TOP_EVENT = 1`) | `Down` (`SCROLL_BOTTOM_EVENT = 2`) | `Click` (`CLICK_EVENT = 0` / `undefined`) | `DoubleClick` (`DOUBLE_CLICK_EVENT = 3`) | Optional `LongPress` (`LONG_PRESS_EVENT = 9`, Gated) | Optional `Menu` (`menuItemClickEvent`, Gated) | Default Focused Row on Entry | In-App `Back` / `Home` Path | Safe Interruption Behavior (WS Push / Disconnect / Background) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`0A`–`0D` Guard States** (`BOOT`, `UNPAIRED`, `ORIGIN`, `OFFLINE`) | Cycles `[Retry]` / `[View Cached Queue]` (in `0D`). | Cycles `[Retry]` / `[View Cached Queue]` (in `0D`). | Triggers immediate WS reconnect attempt or opens read-only cached view. | Calls `shutDownPageContainer(1)` (OS exit). | No-op (or returns to `0D` root from cached view). | Disabled during auth/boot guards. | `[Retry Connection]` | Reconnect restores `HOME_DASHBOARD`. | Incoming WS `snapshot` auto-transitions to `HOME_DASHBOARD` (or `ACTIVE_ORDER_QUEUE` if an order was open). |
| **`1` Home Dashboard** (`HOME_DASHBOARD`) | Moves `homeFocusIndex` `(i - 1 + 6) % 6`. | Moves `homeFocusIndex` `(i + 1) % 6`. | Opens focused destination (`NEW_CHARGE_HUB`, `ACTIVE_ORDER_QUEUE`, `HISTORY_LIST`, `DAILY_SUMMARY`, `SETTINGS_STATUS`, `VOICE_SHORTCUT`). | Calls `shutDownPageContainer(1)` (OS exit). | No-op at root (already on Home). | Jumps to `Home(1)`, `New Charge(2)`, `Queue(3)`, `History(4)`, `Summary(5)`, `Status(6)`. | `[+ New Charge]` (index `0`), or `[Active Queue]` (index `1`) if an `UNDERPAID` alert is active. | Already at root (`HOME_DASHBOARD`). | Live `snapshot`/`order`/`problem` updates `status` & `primary` counters in-place via `textContainerUpgrade` without resetting `homeFocusIndex`. |
| **`2` New Charge Hub** (`NEW_CHARGE_HUB`) | Moves `hubFocusIndex` `(i - 1 + 4) % 4`. | Moves `hubFocusIndex` `(i + 1) % 4`. | `0`: Sends `{type:"prepare_charge", customer_id, amount_nano}` (sets `prepareInFlight=true`). `1`: Opens `CUSTOMER_SELECT`. `2`: Opens `AMOUNT_PRESET`. `3`: Returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `HOME_DASHBOARD` (clears unsent local draft). | Jumps to selected top-level screen (discards unsent local selection). | `[Prepare Draft ->]` (index `0`) when customer & amount are valid; `[Customer: ...]` (index `1`) if customer unset. | Row `3`: `[< Back Home]`. | Background `snapshot`/`paid` updates top-right or background store only; never mutates `draftCustomer` or `draftAmountNano`. If WS drops, `[Prepare Draft ->]` shows `[! Offline - Reconnect]`. |
| **`3` Customer Selection** (`CUSTOMER_SELECT`) | Moves `customerFocusIdx` up by 1 (wrapping across `N` customers + `[< Back]`). | Moves `customerFocusIdx` down by 1 (wrapping across `N` customers + `[< Back]`). | On customer row: sets `draftCustomer = row`, returns to `NEW_CHARGE_HUB` with focus on `[Amount]` (if unset) or `[Prepare Draft ->]`. On `[< Back]`: returns to `NEW_CHARGE_HUB` unchanged. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `NEW_CHARGE_HUB` without changing `draftCustomer`. | Disabled inside sub-pickers (or jumps to top-level screen after discarding draft). | Currently selected `draftCustomer` (by `customer_id`), or index `0` (most recent customer). | Last row `N`: `[< Back to New Charge]`. | Focus is anchored by `customer_id`; if a new customer joins mid-scroll via WS `snapshot`, the focused `customer_id` stays highlighted. |
| **`4A` Amount Presets** (`AMOUNT_PRESET`) | Moves `presetFocusIdx` `(i - 1 + 7) % 7`. | Moves `presetFocusIdx` `(i + 1) % 7`. | On preset (`0.5`, `1`, `2`, `5`, `10` GRAM): sets `draftAmountNano`, returns to `NEW_CHARGE_HUB` with focus on `[Prepare Draft ->]`. On `[Custom Amount Stepper...]`: opens `AMOUNT_CUSTOM`. On `[< Back]`: returns to `NEW_CHARGE_HUB`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `NEW_CHARGE_HUB` without changing `draftAmountNano`. | Disabled inside sub-pickers. | Currently active preset matching `draftAmountNano` (default `[1 GRAM]`, index `1`). | Row `6`: `[< Back to New Charge]`. | Background WS updates never alter `presetFocusIdx` or `draftAmountNano`. |
| **`4B` Custom Amount Stepper** (`AMOUNT_CUSTOM`) | **If `stepperEditLocked`:** increments `customNano` by `stepNano` (max `20G`). **Else:** moves focus up across 4 rows. | **If `stepperEditLocked`:** decrements `customNano` by `stepNano` (min `0.1G`). **Else:** moves focus down across 4 rows. | **If `stepperEditLocked`:** unlocks edit mode and focuses `[Use Amount X.XG ->]`. **Else:** Row `0` enters `stepperEditLocked=true`; Row `1` cycles step (`0.1G`/`0.5G`/`1G`/`5G`); Row `2` saves `draftAmountNano` & returns to `NEW_CHARGE_HUB`; Row `3` returns to `AMOUNT_PRESET`. | Calls `shutDownPageContainer(1)` (OS exit). | If `stepperEditLocked`: exits edit mode. Else: returns to `AMOUNT_PRESET` without saving. | Disabled inside sub-pickers. | Row `0` in `stepperEditLocked = true` mode (ready for immediate `Up`/`Down` value adjustment). | Row `3`: `[< Back to Presets]`. | Pure local state; immune to background WS snapshots. |
| **`5A` Explicit Charge Confirm** (`CONFIRM_CHARGE`, Bordered) | Toggles `confirmFocusIndex` between `0` (`[Confirm & Send Invoice]`) and `1` (`[Cancel / Edit Draft]`). | Toggles `confirmFocusIndex` between `0` and `1`. | **Row `0`:** Verifies `committedConfirmDeliveryIdentity`, `confirmEnabled===true`, `!confirmInFlight`, `TTL > 0`; sends `{type:"confirm", draft_id}` and locks `confirmInFlight=true`. **Row `1`:** Cancels draft locally, returns to `NEW_CHARGE_HUB`. | Calls `shutDownPageContainer(1)` (OS exit; draft is **not** confirmed). | Cancels draft and returns to `NEW_CHARGE_HUB` (never confirms). | **Blocked while in `CONFIRM_CHARGE`** so menu events cannot interfere with confirmation state. | Row `0` (`[Confirm & Send Invoice]`) for seller-initiated flow; Row `1` (`[Cancel / Edit Draft]`) for unsolicited remote/voice proposals. | Row `1`: `[Cancel / Edit Draft]` -> `NEW_CHARGE_HUB` -> `[< Back Home]`. | **Critical Safety:** If WS disconnects, draft TTL expires (`120s`), or container delivery fails, immediately transitions to `5B CONFIRM_BLOCKED` and removes `[Confirm]`. Background `snapshot` updates do not overwrite the confirmation card. |
| **`5B` Stale / Blocked Draft** (`CONFIRM_BLOCKED`, Bordered) | Toggles between `[Re-Prepare Fresh Draft]` (`0`) and `[< Back Home]` (`1`). | Toggles between `0` and `1`. | Row `0`: Returns to `NEW_CHARGE_HUB` to issue a fresh `prepare_charge`. Row `1`: Returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `NEW_CHARGE_HUB`. | Blocked until user exits modal. | Row `0`: `[Re-Prepare Fresh Draft]`. | Row `1`: `[< Back Home]`. | Zero financial action possible from this state. |
| **`6A` Waiting / Active Queue** (`ACTIVE_ORDER_QUEUE`) | Moves `queueActionIdx` up across available actions for current order. | Moves `queueActionIdx` down across available actions for current order. | Executes focused action: `[Next Queue Item]`, `[+ New Charge]`, `[Inspect Details #CODE]`, `[Cancel Order #CODE...]`, or `[< Back Home]`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `HOME_DASHBOARD`. | Jumps to top-level screen. | `[+ New Charge]` (for `AWAITING_PAYMENT`) or `[Inspect Details #CODE]` (for `UNDERPAID` / alert). | Last row: `[< Back Home]`. | Focus is anchored by `activeOrderCode`. When `{type:"paid"}` arrives for `activeOrderCode`, transitions to `6C PAID_CELEBRATION`. Countdown timer updates `status` every second only when visible. |
| **`6B` Cancel Order Confirm** (`CANCEL_CONFIRM`, Bordered) | Toggles `cancelFocusIdx` between `0` (`[Keep Waiting (Safe)]`) and `1` (`[Confirm Cancel #CODE]`). | Toggles `cancelFocusIdx` between `0` and `1`. | **Row `0`:** Returns to `ACTIVE_ORDER_QUEUE` without cancelling. **Row `1`:** Sends `{type:"cancel_order", code}` (sets `cancelInFlight=true`) and returns to `ACTIVE_ORDER_QUEUE`. | Calls `shutDownPageContainer(1)` (OS exit; order is **not** cancelled). | Returns to `ACTIVE_ORDER_QUEUE` without cancelling. | Blocked inside confirmation modal. | **Row `0`: `[Keep Waiting (Safe)]`** (prevents accidental cancellation). | Row `0`: `[Keep Waiting (Safe)]`. | If order transitions to `PAID` on-chain while `CANCEL_CONFIRM` is open, modal auto-dismisses into `6C PAID_CELEBRATION` and suppresses cancellation. |
| **`6C` Paid Celebration** (`PAID_CELEBRATION`) | Toggles between `[Done -> Home]` (`0`) and `[+ New Charge]` (`1`). | Toggles between `0` and `1`. | Dismisses celebration to `HOME_DASHBOARD` (or `ACTIVE_ORDER_QUEUE` if other orders remain open) or `NEW_CHARGE_HUB`. | Calls `shutDownPageContainer(1)` (OS exit). | Dismisses to `HOME_DASHBOARD`. | Jumps to top-level screen. | Row `0`: `[Done -> Home Dashboard]` (or `[Next Open Order]` if `open_orders.length > 0`). | Row `0` (or automatic timeout after 4s when queue is empty). | Subsequent `paid` events queue behind the active celebration banner. |
| **`7` Transaction History** (`HISTORY_LIST`) | Moves `historyFocusIdx` up (`Filter` -> orders -> `Load More` -> `[< Back Home]`). | Moves `historyFocusIdx` down. | On `[Filter: ...]`: cycles `ALL` / `PAID` / `ALERTS`. On order row: opens `HISTORY_DETAIL` for `order.code`. On `[Load Older...]`: fetches next cursor page. On `[< Back Home]`: returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `HOME_DASHBOARD`. | Jumps to top-level screen. | First order row (index `1`), or `[+ New Charge]` if history is empty. | Last row: `[< Back Home]`. | Anchor by `focusedOrderCode`; newly settled orders prepend above without shifting the seller's active selection off their focused `order.code`. |
| **`8` Transaction Detail** (`HISTORY_DETAIL`) | Moves `detailFocusIdx` up (`[Page 1/2 Toggle]`, `[Repeat Customer/Amt]`, `[< Back to History List]`, `[< Back Home]`). | Moves `detailFocusIdx` down. | Row `0`: Toggles Page 1 (Summary) / Page 2 (On-Chain & v4/v5 Audit). Row `1`: Pre-fills `NEW_CHARGE_HUB` with order's customer & amount (does **not** auto-confirm). Row `2`: Returns to `HISTORY_LIST`. Row `3`: Returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `HISTORY_LIST`. | Jumps to top-level screen. | Row `0`: `[Page 2: On-Chain & Audit]` (on Page 1) or `[< Back to History List]` (on Page 2). | Row `2`: `[< Back to History List]` / Row `3`: `[< Back Home]`. | If the inspected order transitions (`AWAITING_PAYMENT` -> `UNDERPAID` / `PAID` / `CORR-v5`), detail view refreshes in-place via `textContainerUpgrade`. |
| **`9` Daily Summary** (`DAILY_SUMMARY`) | Moves `summaryFocusIdx` `(i - 1 + 3) % 3`. | Moves `summaryFocusIdx` `(i + 1) % 3`. | Row `0`: Opens `HISTORY_LIST` filtered to today's `PAID` orders. Row `1`: Opens `NEW_CHARGE_HUB`. Row `2`: Returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `HOME_DASHBOARD`. | Jumps to top-level screen. | Row `0`: `[View Today's Orders]`. | Row `2`: `[< Back Home]`. | Live `snapshot`/`paid` events update today's GRAM total and counts in-place. |
| **`10` Settings & System Status** (`SETTINGS_STATUS`) | Moves `settingsFocusIdx` up across actions. | Moves `settingsFocusIdx` down across actions. | Row `0`: Toggles Page 1 (Connectivity/Watcher) / Page 2 (Device/Gates). Row `1`: Sends `{type:"ping"}` / forces snapshot refresh. Row `2`: Returns to `HOME_DASHBOARD`. | Calls `shutDownPageContainer(1)` (OS exit). | Returns to `HOME_DASHBOARD`. | Jumps to top-level screen. | Row `0`: `[Page 2: Device & Gates]` (or `[Retry Health / Sync Now]` when degraded). | Last row: `[< Back Home]`. | Live health / WS status changes refresh in-place. |
| **`11` Voice Shortcut** (`VOICE_SHORTCUT`) | Moves `voiceFocusIdx` up. | Moves `voiceFocusIdx` down. | When mic gated off: Row `0` opens `NEW_CHARGE_HUB`; Row `1` returns to `HOME_DASHBOARD` (optional dev-only `[Simulate Voice Proposal]` when `?voiceSim=1`). | Calls `shutDownPageContainer(1)` (OS exit). | Stops mic capture (if active) and returns to `HOME_DASHBOARD`. | Jumps to top-level screen. | Row `0`: `[Go to + New Charge]`. | Last row: `[< Back Home]`. | If app loses focus or WS disconnects while mic is open, calls `audioControl(false)` immediately. |

---

## 5. Typography, Truncation & Render-Safety Contract

1. **Zero-Truncation Financial Identity Rule (`CONFIRM_CHARGE` & `CANCEL_CONFIRM`):**
   - On `5A Explicit Charge Confirmation`, `primary` line 1 (`CHARGE <amount> GRAM`) and `primary` line 2 (`TO @<username>`) **never** truncate the amount or the customer `@username`.
   - Maximum length proof within the `42`-column `primary` budget:
     - Longest legal amount below `20 GRAM` cap: `19.999999999` (`12` chars) -> `CHARGE 19.999999999 GRAM` = **`24` ASCII chars** (`<= 42`).
     - Longest legal Telegram username: `32` characters -> `TO @` + `32` chars = **`36` ASCII chars** (`<= 42`).
     - Therefore, **every valid Telegram `@username` (`1..32` chars) and every valid GRAM amount (`1` nano to `20 GRAM`) fits on its dedicated `primary` line in `CONFIRM_CHARGE` without ellipsis or truncation.**
   - `assessConfirmRenderSafety()` remains enforced as a hard runtime assertion: if any future layout change or malformed payload would cause `amount_nano` or `@username` to wrap, clip, or substitute a placeholder (`unknown`, `...`), `confirmEnabled` is set to `false` and the screen transitions to `5B CONFIRM_BLOCKED`.

2. **List & Queue Compaction Rules (Non-Confirmation Screens Only):**
   - On multi-column list rows (`HISTORY_LIST`, `ACTIVE_ORDER_QUEUE`, `HOME_DASHBOARD` last-order summary) where `#CODE`, status, amount, and `@username` share a single 42-char line:
     - `#CODE` (`6` chars, or `12` chars on collision) and `<amount>G` are **never** truncated.
     - If a `12`-character collision code (`#7F3K9Q2M6R8X`) or a `20+` character `@username` exceeds the remaining horizontal space on a combined summary line, the handle is middle-abbreviated on the list row (e.g., `@merchant_vip...2026`), and clicking `[Inspect #CODE]` (or focusing the customer in `CUSTOMER_SELECT`) displays the full, untruncated 32-character `@username` on its own line.

3. **Static Wireframe Artifact Reference:**
   - An interactive, self-contained HTML wireframe gallery rendering all 11 merchant experiences and all guard/edge-case variants at `576×288` logical dimensions is available at [`docs/design/m7a/wireframes.html`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/docs/design/m7a/wireframes.html).
   - **Important Calibration Boundary:** `docs/design/m7a/wireframes.html` is a **static browser design artifact** for reviewing information architecture, line/byte budgets, and gesture transitions. It is **not** native simulator verification and **not** a calibrated optical proxy for Even Hub's proprietary font metrics or 16-level micro-OLED waveguide luminance.
