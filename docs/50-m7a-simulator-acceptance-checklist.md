# M7A Native Simulator & Hardware Acceptance Checklist (For M7B–M7D)

## 1. Evidence & Calibration Boundary

1. **Five-Class Evidence Taxonomy ([`docs/47-m7a-gesture-capability-matrix.md`](47-m7a-gesture-capability-matrix.md) §1):**
   - `SDK-declared`: Present in `@evenrealities/even_hub_sdk@0.0.16` TypeScript declarations (`dist/index.d.ts`), runtime validators, or `g2-app` constants (`g2-app/src/lens-view-model.ts:56-62`).
   - `Documented host behavior`: Stated in official Even Realities documentation, templates, or package READMEs.
   - `Simulator-inspected`: Verified in `@evenrealities/evenhub-simulator@0.9.5` documentation or binary strings.
   - `Observed Mac evidence`: Executed and observed on macOS with `evenhub-simulator@0.9.5` against Till (`docs/23-glasses-design-system.md`, `docs/25-milestone-5a-results.md`, `docs/45-m6-live-payment-validation.md`).
   - `Unknown physical G2 behavior`: Unverified on physical Even Realities G2 glasses + Even App `>= 2.2.10` + optional R1 ring.
2. **No False Native Claims from Static Artifacts:**
   - [`docs/design/m7a/wireframes.html`](design/m7a/wireframes.html) and browser `?preview=1` mode (`g2-app/src/config.ts:60-64`) verify **state-machine logic, `28`/`34`-character line and UTF-8 byte budgets, and DOM preview layout only**.
   - The firmware font is a fixed proportional LVGL font whose glyph widths are NOT calibrated. Every character budget (`LENS_SINGLE_LINE_BUDGET = 28` and `LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS = 34` in `g2-app/src/lens-view-model.ts:56-62`) is **pending Mac simulator glyph calibration** using the Section 3 checks below.
3. **Simulator vs. Physical G2 Boundary:**
   - Passing Section 3 in `@evenrealities/evenhub-simulator@0.9.5` on the Mac host verifies **Even Hub SDK `0.0.16` protobuf serialization, container geometry (`status` ID 1 / `primary` ID 2 / `footer` ID 3), `textContainerUpgrade` in-place rendering, `rebuildPageContainer` border transitions, proportional LVGL glyph fit for `28`-char normal lines and `34`-char handle-only lines, and `CLICK`/`SCROLL_TOP`/`SCROLL_BOTTOM`/`DOUBLE_CLICK` event routing**.
   - Physical Even Realities G2 hardware verification (Section 5) remains a separate gate for micro-OLED waveguide contrast, temple swipe debounce, and live `audioEvent` PCM capture.

---

## 2. Automated Unit & Budget Gate (M7B/M7C Pre-Simulator Gate)

Before launching `evenhub-simulator@0.9.5`, all automated checks in `g2-app` and `backend` must pass:

- [ ] **U-01: Region Line, Character & UTF-8 Byte Budgets Across All Screen States (Pending Mac Simulator Glyph Calibration):**
  - Every rendered frame (`0A`–`0D` guards + `1`–`11` merchant screens, including 32-char `@username`, `19.999999999 GRAM`, and `TILL-` + `12`-char order codes `TILL-7F3K9Q2M6R8X` / ASCII suffix `...XXXXXX`) satisfies `g2-app/src/lens-view-model.ts:53-62, 94-137`:
    - `status` (`ID 1`): `<= 1` line, `<= 28` ASCII characters (`LENS_SINGLE_LINE_BUDGET = 28`), `<= 120` UTF-8 bytes.
    - `primary` (`ID 2`): `<= 2` lines, `<= 28` ASCII characters per normal line or `<= 34` ASCII characters on a dedicated handle-only line (`LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS = 34`, never sharing that line), `<= 220` UTF-8 bytes.
    - `footer` (`ID 3`): `<= 2` lines, `<= 28` ASCII characters per line (`LENS_SINGLE_LINE_BUDGET = 28`), `<= 220` UTF-8 bytes.
    - Every exact amount sits on its own dedicated line (`<= 28` chars).
    - Every container update payload is `<= 500` UTF-8 bytes (`LENS_TEXT_MAX_BYTES = 999`).
- [ ] **U-02: Zero-Truncation Confirm Identity Guard (`committedConfirmDeliveryIdentity`):**
  - On `5A/5B Explicit Charge Confirmation` (`CONFIRM_CHARGE`), `primary` line 1 (`<amount> GRAM`, `<= 28` chars) and `primary` line 2 (`@<username>`, `<= 34` chars on its own line) render the exact amount and exact 1..32 character `@username` with zero ellipsis or substitution.
  - Default focus on `CONFIRM_CHARGE` is the safe choice `1/2 > [Discard Draft (Safe)]` (`{type: "discard_draft"}`, `backend/app/main.py:639-643`).
  - Any synthetic overflow, missing `@username`, or mismatched `committedConfirmDeliveryIdentity` (`g2-app/src/sdk-bridge.ts:505-506, 539-540`) sets `confirmationBlocked = true` (`g2-app/src/lens-view-model.ts:236`) and transitions to `5C CONFIRM_BLOCKED`.
- [ ] **U-03: Unconditional Double-Click OS Exit (`DOUBLE_CLICK_EVENT = 3`):**
  - Dispatching `DOUBLE_CLICK_EVENT` (`3`) from **every** screen (`HOME_DASHBOARD`, `NEW_CHARGE_HUB`, `CUSTOMER_SELECT`, `AMOUNT_PRESET`, `AMOUNT_CUSTOM`, `CONFIRM_CHARGE`, `CONFIRM_BLOCKED`, `ACTIVE_ORDER_QUEUE`, `CANCEL_CONFIRM`, `PAID_CELEBRATION`, `HISTORY_LIST`, `HISTORY_DETAIL`, `DAILY_SUMMARY`, `SETTINGS_STATUS`, `VOICE_SHORTCUT`, and `0A`–`0D` guards) stops active mic capture, discards any unconfirmed draft (`discard_draft`), and calls `bridge.shutDownPageContainer(1)` (`g2-app/src/sdk-bridge.ts:848-859`). It never dispatches `{type: "confirm"}` or `{type: "cancel"}`.
- [ ] **U-04: Background WebSocket Snapshot Focus Stability:**
  - Injecting live `snapshot` messages (`backend/app/orders.py:1273-1283`, `backend/app/main.py:175-181`) while the seller is focused on row `k` of `CUSTOMER_SELECT`, `AMOUNT_PRESET`, `AMOUNT_CUSTOM`, `NEW_CHARGE_HUB`, or `HISTORY_LIST` preserves the active screen and the focused entity ID (`customer_id`, `preset_nano`, `order.code`).
- [ ] **U-05: Strict Token & Pairing Privacy (`g2-app/src/config.ts:42`, `g2-app/src/api.ts:7`, `g2-app/src/ws-client.ts:5,369-370`):**
  - Verify that no URL query string token, custom token header, session token, or 6-digit pairing code is ever accepted from a URL or rendered on any glasses screen (including `10. Settings & System Status` and `0B. Unpaired Guard`).

---

## 3. Mac `evenhub-simulator@0.9.5` Verification Matrix (M7D Gate)

### 3.1 Pairing, Simulator Launch & Automation Harness Setup (Mac Host)

Tokens never go in URLs (`g2-app/src/config.ts:42`). Pair the companion session first using a one-use 6-digit pairing code (`python -m app.live pair`, or `POST /pair` in mock mode), which stores the session token in WebView storage and authenticates the WebSocket via the first outbound `{"type": "authenticate", "token": "<token>"}` frame (`g2-app/src/ws-client.ts:5,369-370`):

```bash
# 1. In testnet-demo mode, issue a one-use 6-digit pairing code from the backend:
#    python -m app.live pair --config <path-to-public-config.json>
#    (In local mock mode, use the 6-digit pairing code printed at backend startup.)

# 2. Start simulator with automation API on 127.0.0.1:9898 pointing at the clean public app URL:
npx @evenrealities/evenhub-simulator \
  --automation-port 9898 \
  "http://127.0.0.1:5173/"

# 3. In the companion UI, enter the 6-digit pairing code once (`POST /pair`).
#    The app connects to `ws://127.0.0.1:8000/ws` and sends `{"type":"authenticate","token":"..."}` as its first frame.

# 4. Verify simulator readiness and active bridge page:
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
| **SIM-01** | **Boot, 6-Digit Pairing & `1. Home Dashboard` (`HOME_DASHBOARD`)** | Launch app at `http://127.0.0.1:5173/`; complete 6-digit pairing in companion; wait for `authenticate` -> `snapshot`. | `createStartUpPageContainer` succeeds (`result === 0`). Container 1 (`status`, 1 line `<= 28` chars), Container 2 (`primary`, `isEventCapture: 1`, 2 lines `<= 28` chars), and Container 3 (`footer`, 2 lines `<= 28` chars) render without horizontal or vertical clipping in the simulator's proportional LVGL font. Default focus is `1/6 > [+ New Charge]` (or `2/6 > [Active Queue]` if an `underpaid` or problem alert exists). |
| **SIM-02** | **Home Action Ring Navigation** | `down` × 5, then `up` × 5 on `HOME_DASHBOARD`. | Each `down`/`up` mutates `footer` in-place via `textContainerUpgrade` (no full-screen blink) cycling `[+ New Charge]` -> `[Active Queue]` -> `[History]` -> `[Today Summary]` -> `[System Status]` -> `[Voice Shortcut]` and back. |
| **SIM-03** | **`2. New Charge Hub` & `3. Customer Selection` (`CUSTOMER_SELECT`)** | From `HOME_DASHBOARD`, `click` `[+ New Charge]`; `down` to `[Customer]`; `click`; `down` through **PROPOSED (M7C)** `snapshot.customers` roster including a `32`-char handle (`@merchant_vip_customer_dubai_2026`); `click`. | `CUSTOMER_SELECT` renders the 32-char `@username` on its own dedicated line (`33` chars `<= 34` `LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS`) in `primary` line 1 with zero clipping in the LVGL proportional font (calibrating `LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS = 34`). Clicking selects the customer and returns to `NEW_CHARGE_HUB` with `@<username>` on `primary` line 1 and `<amount> GRAM` on `primary` line 2. |
| **SIM-04** | **`4A. Amount Presets` & `4B. Custom Amount Stepper`** | From `NEW_CHARGE_HUB`, focus `[Amount]`; `click`; scroll `0.5 GRAM / 1 GRAM / 2 GRAM / 5 GRAM / 10 GRAM / Custom Stepper...`; `click` `[Custom Stepper...]`; send `up` × 3 (`+1.5G`), `down` × 1 (`-0.5G`), `click` to lock, `click` `[Use Amount ->]`. | Preset selector and Custom Stepper update in-place via `textContainerUpgrade`, showing exact amounts on their own line (`<= 28` chars, bounded to `0 < amount <= 20 GRAM` = `voice_contracts.MAX_ORDER_NANO`). Custom stepper adjusts value cleanly using only `up`/`down`/`click` and returns `amount_nano` to `NEW_CHARGE_HUB`. |
| **SIM-05** | **`5A/5B. Explicit Charge Confirmation` (`CONFIRM_CHARGE` Bordered Card)** | From `NEW_CHARGE_HUB`, focus `[Prepare Draft ->]`; `click`. | Sends **PROPOSED (M7C)** `{type: "prepare_charge", customer_id, amount_nano}` (or no-param `prepare_charge` today). On `{type: "confirm"}` response (`backend/app/main.py:609-610`), invokes `rebuildPageContainer` **once** to render the bordered `confirm-card` (`borderWidth: 1, borderColor: 5, borderRadius: 8`). `primary` line 1 shows only the exact amount (`<amount> GRAM`, up to `19.999999999 GRAM` = 17 chars `<= 28`), and `primary` line 2 shows only `@<username>` (`<= 34` chars). Default focus is the safe choice `1/2 > [Discard Draft (Safe)]`. |
| **SIM-06** | **Confirm Safe Default Discard Path (`discard_draft`)** | On `5A CONFIRM_CHARGE`, with default focus on `1/2 > [Discard Draft (Safe)]`, send `click`. | Sends `{type: "discard_draft"}` (`backend/app/main.py:639-643`) and returns to `NEW_CHARGE_HUB` via `rebuildPageContainer` (removing confirm border) **without** sending `{type: "confirm"}` and without creating an order. |
| **SIM-07** | **Intentional Confirm & Single-Flight Lock** | Re-prepare draft (`CONFIRM_CHARGE`); send `down` to focus `[Send Request]`; send rapid `click`, `click`, `click` burst. | Exactly **one** `{type: "confirm", draft_id}` WebSocket frame is transmitted (`confirmInFlight` drops duplicates). Transitions to `6A ACTIVE_ORDER_QUEUE` showing ASCII `...XXXXXX` (`display_ref`), `600s` TTL countdown (`DEFAULT_TTL_SECONDS = 600`), exact amount on `primary` line 1, and `@<username>` on `primary` line 2. |
| **SIM-08** | **`5C. Disconnected / Unsafe Draft Block` (`CONFIRM_BLOCKED`)** | Prepare draft (`CONFIRM_CHARGE`), then drop backend WS before tapping confirm. | Immediately transitions to `5C CONFIRM_BLOCKED` (`CANNOT CONFIRM DRAFT`). `[Send Request]` is removed from `footer`; tapping `click` cannot transmit `{type: "confirm"}`. |
| **SIM-09** | **`6A. Active Queue`, `underpaid` & `6C. Cancel Order Confirm` (`cancel`)** | With an open order (`pending` or `underpaid`), focus `[Cancel ...XXXXXX]`; `click`. | Opens bordered `6C CANCEL_CONFIRM` showing the exact amount on `primary` line 1 and `@<username>` on `primary` line 2, with default focus on the safe choice `1/2 > [Keep Order (Safe)]`. Tapping `click` immediately keeps the order open; only `down` + `click` on `[Cancel ...XXXXXX]` sends `{type: "cancel", code: "<full_code>"}` (`backend/app/main.py:634-638`; command name is `cancel`, NOT `cancel_order`). |
| **SIM-10** | **`7. Transaction History` & `8. Transaction Detail` (24h Grace & Offline v5 Correction Display)** | From `HOME_DASHBOARD`, open `[History]`; scroll through today's orders and **PROPOSED (M7C)** `list_orders {before?, limit?}` → `orders_page {orders, next_before}`; `click` an order to send **PROPOSED (M7C)** `get_order {code}` → `order_detail {order, reconciliation}`; `click` `[Page 2: Audit Info]`. | `HISTORY_LIST` and `HISTORY_DETAIL` show exact amounts on their own line, `@<username>` on its own line on Page 1, and full `TILL-XXXXXXXXXXXX` (`17` chars) plus read-only `reconciliation` provenance (`standard`, `delayed_confirmation (24h)` for the `86400` s R2 grace in `backend/app/db.py:34`, or `allocation_correction (v5)` for offline schema v5 operator corrections) on Page 2 without clipping. Verify no screen offers any action to create, approve, or apply a v5 correction. |
| **SIM-11** | **`9. Daily Summary`, `10. System Status` & `11. Voice Shortcut`** | Visit `[Today Summary]`, `[System Status]` (Pages 1 & 2), and `[Voice Shortcut]`, then return via `[< Back Home]`. | All 3 screens render within `<= 28` chars per normal line, display `Asia/Dubai` totals (`snapshot.today.total_nano`, `snapshot.today.count`), `PAIRED` status with `"Session active"` (re-pair wording only on the unpaired guard; never displaying any token), `snapshot.watcher.status`, and `MIC: GATED` status, and refresh via `{type: "request_snapshot"}`. |
| **SIM-12** | **Global `DOUBLE_CLICK_EVENT` OS Exit Invariant** | Send `{"action":"double_click"}` from `HOME_DASHBOARD`, `CUSTOMER_SELECT`, `CONFIRM_CHARGE`, `CANCEL_CONFIRM`, and `HISTORY_DETAIL`. | Every state invokes `shutDownPageContainer(1)` cleanly (`g2-app/src/sdk-bridge.ts:848-859`) and never triggers a charge or order cancellation. |

---

## 4. Optional Feature-Gate Probes in Simulator (`LongPress` & `Menu`)

These probes must be executed during M7D to classify the two remaining simulator/runtime gates from [`docs/47-m7a-gesture-capability-matrix.md`](47-m7a-gesture-capability-matrix.md) §2.1:

- [ ] **PROBE-LP (`LONG_PRESS_EVENT = 9` / `LONG_PRESS_RELEASE_EVENT = 10`):**
  - Enable the optional long-press gate in a development build. Trigger `POST /api/input {"action":"long_press"}` and `{"action":"long_press_release"}` in `evenhub-simulator@0.9.5` while on `CUSTOMER_SELECT` and `CONFIRM_CHARGE`.
  - Verify whether `event.sysEvent.eventType === 9` arrives, confirm that `eventType === 10` (`LONG_PRESS_RELEASE_EVENT`) is unconditionally ignored without double-stepping, and verify that long-press on `CONFIRM_CHARGE` sends `discard_draft` and returns to `NEW_CHARGE_HUB` (never confirms).
- [ ] **PROBE-MENU (`MenuContainerProperty` / `menuItemClickEvent`):**
  - Enable the optional contextual menu gate in a development build. Pass `menuObject` (`<= 6` items, `itemName <= 32` bytes) in `CreateStartUpPageContainer` and trigger `POST /api/input {"action":"context_menu"}`.
  - Verify whether `evenhub-simulator@0.9.5` renders the native OS menu overlay without stealing `primary` (`isEventCapture: 1`) `textEvent` focus and whether selecting a menu item delivers `event.menuItemClickEvent.itemID`.
  - **Gate Rule:** Keep both optional accelerators disabled by default (`false`, as in `g2-app/src/sdk-bridge.ts:810-812, 837-844`) unless and until their respective probe passes in `evenhub-simulator@0.9.5` and on physical G2 hardware.

---

## 5. Physical Even Realities G2 Hardware Release Gate (Post-Simulator)

Before enabling any optional hardware flags or signing off on physical eyewear ergonomics:

- [ ] **HW-01:** Verify `576×288` green micro-OLED waveguide contrast and proportional LVGL font legibility across ambient lighting for `28`-character normal lines, `34`-character handle-only lines, brightness levels `2` (`status`/`footer`) and `4` (`primary`), and border color `5` (`confirm-card`).
- [ ] **HW-02:** Verify physical temple capacitive swipe velocity and tap debounce so a fast swipe-then-tap into `CONFIRM_CHARGE` (where default focus is `1/2 > [Discard Draft (Safe)]`) cannot accidentally scroll to and activate `[Send Request]`.
- [ ] **HW-03:** Re-run the M5C microphone hardware gate (`g2-app/src/probe.ts`) and verify backend live voice configuration (`snapshot.voice.live_configured`) before ever enabling live microphone capture in `11. Voice Shortcut`.
