# M7A Native Simulator & Hardware Acceptance Checklist (For M7B–M7D)

## 1. Evidence & Calibration Boundary

1. **No False Native Claims from Static Artifacts:**
   - [`docs/design/m7a/wireframes.html`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/docs/design/m7a/wireframes.html) and browser `?preview=1` mode verify **state-machine logic, ASCII column/byte budgets, and DOM preview layout only**.
   - Neither static HTML nor browser `?preview=1` constitutes native `576×288` Even Hub verification.
2. **Simulator vs. Physical G2 Boundary:**
   - Passing Section 3 in `@evenrealities/evenhub-simulator@0.9.5` on the Mac host verifies **Even Hub SDK `0.0.16` protobuf serialization, container geometry (`1/2/3`), `textContainerUpgrade` in-place rendering, `rebuildPageContainer` border transitions, and `CLICK`/`SCROLL_TOP`/`SCROLL_BOTTOM`/`DOUBLE_CLICK` event routing**.
   - Physical Even Realities G2 hardware verification (Section 5) remains a separate gate for micro-OLED waveguide glare, temple swipe debounce, and live `audioEvent` PCM capture.

---

## 2. Automated Unit & Budget Gate (M7B/M7C Pre-Simulator Gate)

Before launching `evenhub-simulator@0.9.5`, all automated checks in `g2-app` and `backend` must pass:

- [ ] **U-01: Region Line, Column & UTF-8 Byte Budgets Across All 19 States:**
  - Every rendered frame (`0A`–`0D` guards + `1`–`11` merchant screens, including 32-char `@username`, `19.999999999 GRAM`, and `12`-char collision order codes `#7F3K9Q2M6R8X`) satisfies:
    - `status` (`ID 1`): `<= 1` line, `<= 44` columns, `<= 120` UTF-8 bytes.
    - `primary` (`ID 2`): `<= 2` lines, `<= 42` columns/line, `<= 220` UTF-8 bytes.
    - `footer` (`ID 3`): `<= 2` lines, `<= 44` columns/line, `<= 220` UTF-8 bytes.
    - Every container update payload is `<= 500` UTF-8 bytes (`textContainerUpgrade` safe).
- [ ] **U-02: Zero-Truncation Confirm Identity Guard (`assessConfirmRenderSafety`):**
  - On `5A Explicit Charge Confirmation` (`CONFIRM_CHARGE`), `primary` line 1 (`CHARGE <amount> GRAM`) and line 2 (`TO @<username>`) render the exact amount and exact 1..32 character `@username` with zero ellipsis or substitution.
  - Any synthetic overflow, missing `@username`, or mismatched `committedConfirmDeliveryIdentity` forces `confirmEnabled = false` and transitions to `5B CONFIRM_BLOCKED`.
- [ ] **U-03: Unconditional Double-Click OS Exit (`DOUBLE_CLICK_EVENT = 3`):**
  - Dispatching `DOUBLE_CLICK_EVENT` (`3`) from **every** screen (`HOME_DASHBOARD`, `NEW_CHARGE_HUB`, `CUSTOMER_SELECT`, `AMOUNT_PRESET`, `AMOUNT_CUSTOM`, `CONFIRM_CHARGE`, `CONFIRM_BLOCKED`, `ACTIVE_ORDER_QUEUE`, `CANCEL_CONFIRM`, `PAID_CELEBRATION`, `HISTORY_LIST`, `HISTORY_DETAIL`, `DAILY_SUMMARY`, `SETTINGS_STATUS`, `VOICE_SHORTCUT`, and `0A`–`0D` guards) calls `bridge.shutDownPageContainer(1)` and never dispatches `{type: "confirm"}` or `{type: "cancel_order"}`.
- [ ] **U-04: Background WebSocket Snapshot Focus Stability:**
  - Injecting live `snapshot`, `order`, `paid`, or `problem` messages while the seller is focused on row `k` of `CUSTOMER_SELECT`, `AMOUNT_PRESET`, `AMOUNT_CUSTOM`, `NEW_CHARGE_HUB`, or `HISTORY_LIST` preserves the active screen and the focused entity ID (`customer_id`, `preset_nano`, `order.code`).

---

## 3. Mac `evenhub-simulator@0.9.5` Verification Matrix (M7D Gate)

### 3.1 Simulator Launch & Automation Harness Setup (Mac Host)

Run the simulator with its HTTP automation server enabled on port `9898` and point it at the authenticated G2 lens URL:

```bash
# 1. Start simulator with automation API on 127.0.0.1:9898
npx @evenrealities/evenhub-simulator \
  --automation-port 9898 \
  "http://127.0.0.1:5173/?token=<SELLER_SESSION_TOKEN>"

# 2. Verify simulator readiness and active bridge page
curl -s http://127.0.0.1:9898/api/status | jq .

# Helper commands for driving native OsEventTypeList gestures:
# Scroll Up   (SCROLL_TOP_EVENT = 1):    curl -s -X POST http://127.0.0.1:9898/api/input -H 'Content-Type: application/json' -d '{"action":"up"}'
# Scroll Down (SCROLL_BOTTOM_EVENT = 2): curl -s -X POST http://127.0.0.1:9898/api/input -H 'Content-Type: application/json' -d '{"action":"down"}'
# Click       (CLICK_EVENT = 0):         curl -s -X POST http://127.0.0.1:9898/api/input -H 'Content-Type: application/json' -d '{"action":"click"}'
# DoubleClick (DOUBLE_CLICK_EVENT = 3):  curl -s -X POST http://127.0.0.1:9898/api/input -H 'Content-Type: application/json' -d '{"action":"double_click"}'
# Capture 576x288 native lens PNG:       curl -s http://127.0.0.1:9898/api/screenshot/glasses -o /tmp/sim-glasses.png
```

### 3.2 Screen-by-Screen Native Simulator Acceptance Cases

| Test ID | Screen / Workflow Under Test | Simulator Input Sequence (`/api/input`) | Expected Native `576×288` Lens Behavior & Screenshot Assertion (`/api/screenshot/glasses`) |
| :--- | :--- | :--- | :--- |
| **SIM-01** | **Boot & `1. Home Dashboard` (`HOME_DASHBOARD`)** | Launch app with valid `?token=`; wait for `snapshot`. | `createStartUpPageContainer` succeeds (`result === 0`). Container 1 (`status`), Container 2 (`primary`, `isEventCapture: 1`), and Container 3 (`footer`) render without horizontal/vertical clipping. Default focus is `ACT (1/6): > [+ New Charge]` (or `[Active Queue]` if an `UNDERPAID` alert exists). |
| **SIM-02** | **Home Action Ring Navigation** | `down` × 5, then `up` × 5 on `HOME_DASHBOARD`. | Each `down`/`up` mutates `footer` in-place via `textContainerUpgrade` (no full-screen blink) cycling `[+ New Charge]` -> `[Active Queue]` -> `[History]` -> `[Today Summary]` -> `[System Status]` -> `[Voice Shortcut]` and back. |
| **SIM-03** | **`2. New Charge Hub` & `3. Customer Selection` (`CUSTOMER_SELECT`)** | From `HOME_DASHBOARD`, `click` `[+ New Charge]`; `down` to `[Customer: ...]`; `click`; `down` through roster including a `32`-char handle (`@merchant_vip_customer_dubai_2026`); `click`. | `CUSTOMER_SELECT` displays full 32-char `@username` on `primary` line 1 with zero clipping. Clicking selects the customer, returns to `NEW_CHARGE_HUB`, and updates `TO: @merchant_vip_customer_dubai_2026`. |
| **SIM-04** | **`4A. Amount Presets` & `4B. Custom Amount Stepper`** | From `NEW_CHARGE_HUB`, focus `[Amount: ...]`; `click`; scroll `0.5G / 1G / 2G / 5G / 10G / Custom`; `click` `[Custom Amount Stepper...]`; send `up` × 3 (`+1.5G`), `down` × 1 (`-0.5G`), `click` to lock, `click` `[Use Amount]`. | Preset selector and Custom Stepper update in-place via `textContainerUpgrade`. Custom stepper adjusts value cleanly using only `up`/`down`/`click` and returns the selected `amount_nano` to `NEW_CHARGE_HUB`. |
| **SIM-05** | **`5A. Explicit Charge Confirmation` (`CONFIRM_CHARGE` Bordered Card)** | From `NEW_CHARGE_HUB`, focus `[Prepare Draft ->]`; `click`. | Sends `{type: "prepare_charge", customer_id, amount_nano}`. On `{type: "confirm"}` response, invokes `rebuildPageContainer` **once** to render the bordered `confirm-card` (`borderWidth: 1, borderColor: 5, borderRdaius: 8`). `primary` shows exact `CHARGE <amount> GRAM` and `TO @<username>`. |
| **SIM-06** | **Confirm Cancellation / Edit Path (Non-Destructive Back)** | On `5A CONFIRM_CHARGE`, send `down` to focus `ACT (2/2): > [Cancel / Edit Draft]`; send `click`. | Returns to `NEW_CHARGE_HUB` via `rebuildPageContainer` (removing confirm border) **without** sending `{type: "confirm"}` and without creating an order. |
| **SIM-07** | **Intentional Confirm & Single-Flight Lock** | Re-prepare draft (`CONFIRM_CHARGE`); send rapid `click`, `click`, `click` burst on `[Confirm & Send Invoice]`. | Exactly **one** `{type: "confirm", draft_id}` WebSocket frame is transmitted (`confirmInFlight` drops duplicates). Transitions to `6A ACTIVE_ORDER_QUEUE` showing `#CODE`, expected GRAM, customer, and countdown timer. |
| **SIM-08** | **`5C. Stale / Disconnected Draft Block` (`CONFIRM_BLOCKED`)** | Prepare draft (`CONFIRM_CHARGE`), then drop backend WS (or advance past `120s` draft TTL) before tapping confirm. | Immediately transitions to `5B/5C CONFIRM_BLOCKED` (`CANNOT CONFIRM: DRAFT EXPIRED / OFFLINE`). `[Confirm & Send Invoice]` is removed from `footer`; tapping `click` cannot transmit `{type: "confirm"}`. |
| **SIM-09** | **`6A. Active Queue`, `UNDERPAID` & `6C. Cancel Order Confirm`** | With an open order (`AWAITING_PAYMENT` or `UNDERPAID`), focus `[Cancel Order #CODE...]`; `click`. | Opens bordered `6C CANCEL_CONFIRM` with default focus on `ACT (1/2): > [Keep Waiting (Safe)]`. Tapping `click` immediately keeps the order open; only `down` + `click` on `[Confirm Cancel #CODE]` sends `{type: "cancel_order", code}`. |
| **SIM-10** | **`7. Transaction History` & `8. Transaction Detail` (v4 Grace & v5 Correction Audit)** | From `HOME_DASHBOARD`, open `[History]`; scroll through standard `PAID`, schema v4 `[GRACE]`, schema v5 `[CORR]`, and `12`-char collision reference `#7F3K9Q2M6R8X`; `click` to open `HISTORY_DETAIL`; `click` `[Page 2: On-Chain & Audit]`. | `HISTORY_LIST` and `HISTORY_DETAIL` render effective received GRAM (`received_nano` including `allocation_corrections`) and explicitly display `SETTLED VIA AUDITED CORRECTION (SCHEMA V5)` or `SETTLED IN 60S EXPIRY GRACE (SCHEMA V4)` on Page 2 without clipping. |
| **SIM-11** | **`9. Daily Summary`, `10. System Status` & `11. Voice Shortcut`** | Visit `[Today Summary]`, `[System Status]` (Pages 1 & 2), and `[Voice Shortcut]`, then return via `[< Back Home]`. | All 3 screens render within 3-region budgets, display `Asia/Dubai` totals, watcher lag / join slug, and `MIC: GATED OFF` status, and return cleanly to `HOME_DASHBOARD` using only `up`/`down`/`click`. |
| **SIM-12** | **Global `DOUBLE_CLICK_EVENT` OS Exit Invariant** | Send `{"action":"double_click"}` from `HOME_DASHBOARD`, `CUSTOMER_SELECT`, `CONFIRM_CHARGE`, `CANCEL_CONFIRM`, and `HISTORY_DETAIL`. | Every state invokes `shutDownPageContainer(1)` cleanly and never triggers a charge or order cancellation. |

---

## 4. Optional Feature-Gate Probes in Simulator (`?longpress=1` & `?nativeMenu=1`)

These probes must be executed during M7D to classify the two remaining simulator/runtime unknowns from [`docs/47-m7a-gesture-capability-matrix.md`](file:///home/node/.t3/worktrees/Till/t3-253c0dd6/docs/47-m7a-gesture-capability-matrix.md) Section 5:

- [ ] **PROBE-LP (`LONG_PRESS_EVENT = 9` / `LONG_PRESS_RELEASE_EVENT = 10`):**
  - Enable `?longpress=1`. Trigger a temple long-press in `evenhub-simulator@0.9.5` while on `CUSTOMER_SELECT` and `CONFIRM_CHARGE`.
  - Verify whether `event.sysEvent.eventType === 9` arrives, confirm that `eventType === 10` (`LONG_PRESS_RELEASE_EVENT`) is ignored without double-stepping, and verify that long-press on `CONFIRM_CHARGE` cancels the draft back to `NEW_CHARGE_HUB` (never confirms).
- [ ] **PROBE-MENU (`MenuContainerProperty` / `menuItemClickEvent`):**
  - Enable `?nativeMenu=1`. Pass `menuObject` (`<= 6` items, `itemName <= 32` bytes) in `CreateStartUpPageContainer`.
  - Verify whether `evenhub-simulator@0.9.5` renders the native OS menu overlay without stealing `primary` (`isEventCapture: 1`) `textEvent` focus and whether selecting a menu item delivers `event.menuItemClickEvent.itemID`.
  - **Gate Rule:** Keep both `?longpress=1` and `?nativeMenu=1` disabled by default (`false`) unless and until their respective probe passes in `evenhub-simulator@0.9.5` and on physical G2 hardware.

---

## 5. Physical Even Realities G2 Hardware Release Gate (Post-Simulator)

Before enabling any optional hardware flags or signing off on physical eyewear ergonomics:

- [ ] **HW-01:** Verify `576×288` green micro-OLED waveguide contrast and legibility across ambient lighting for brightness levels `2` (`status`/`footer`) and `4` (`primary`) and border color `5` (`confirm-card`).
- [ ] **HW-02:** Verify physical temple capacitive swipe velocity and tap debounce so a fast swipe-then-tap into `CONFIRM_CHARGE` cannot accidentally activate `[Confirm & Send Invoice]`.
- [ ] **HW-03:** Re-run the M5C microphone hardware gate (`g2-app/src/probe.ts`, `>= 10` `audioEvent` frames with non-zero PCM energy within `3000 ms`) before ever setting `nativeMicGateEnabled = true` in `11. Voice Shortcut`.
