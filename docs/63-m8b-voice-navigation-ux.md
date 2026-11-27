# 63 — M8B Voice Navigation UX & Frontend Implementation Notes

**Status:** Implemented (`m8b/voice-frontend`)
**Scope:** `g2-app/` only + this document and its index entry in [`docs/README.md`](README.md).
**Contract:** [`docs/61-m8b-openrouter-voice-and-navigation-plan.md`](61-m8b-openrouter-voice-and-navigation-plan.md) §3 (`C-1`, `C-2`, `C-6`, `C-7`, `C-8`), extending M8 ([`docs/58`](58-m8-voice-interaction-design.md), [`docs/59`](59-m8-frontend-voice-notes.md)).

---

## 1. Design Goals & Safety Invariants

M8B makes Till feel like a fast voice-controlled app while keeping every M7B/M8 payment safety invariant unchanged:

1. **Fast voice reachability across main screens:** When the backend advertises `voice_navigate` in `snapshot.capabilities`, the seller can reach `VOICE_CHARGE` in at most **two gestures** (`Up` + `Tap`, or `Up` × 2 + `Tap`) from any of the six main non-card screens:
   - `HOME_DASHBOARD`
   - `NEW_CHARGE_HUB`
   - `ACTIVE_ORDER_QUEUE`
   - `HISTORY_LIST`
   - `DAILY_SUMMARY`
   - `SETTINGS_STATUS`
2. **Default focus is never moved:** Every existing `defaultFocusId` that protects payments or fast status glances (`new`/`queue` on Home, `customer`/`prepare` on Hub, `new`/`inspect` on Queue, first order row on History, `orders` on Summary, `page`/`sync` on Status) is unchanged.
3. **Never offered on financial or guard screens:** `[Voice Charge]` is **never** offered on `CONFIRM_CHARGE`, `CANCEL_CONFIRM`, `CONFIRM_BLOCKED`, `PAID_CELEBRATION`, or any guard screen (`BOOT_CONNECTING`, `GUARD_UNPAIRED`, `GUARD_ORIGIN`, `GUARD_OFFLINE`).
4. **Available gestures unchanged:** Only `Tap` (`CLICK_EVENT=0`), `Scroll Up` (`SCROLL_TOP_EVENT`), and `Scroll Down` (`SCROLL_BOTTOM_EVENT`) navigate or control voice. `Double-Tap` remains strictly reserved for native exit (closing the microphone first via `audioControl(false)` before `shutDownPageContainer(1)`). Long press and native menus stay disabled (`DEFAULT_MERCHANT_GATES = { longPress: false, menu: false }`).
5. **Voice never mutates orders or drafts:** No `voice_navigate`, `voice_proposal`, `listening`, `transcript`, `processing`, `voice_metrics`, or `error` frame can ever emit `prepare_charge`, `confirm`, `cancel`, or `discard_draft` of an order draft.

---

## 2. Voice Entry Rows & Positions Across Main Screens

When `snapshot.capabilities` includes `'voice_navigate'` (`backendCapabilities(flow).voiceNavigate === true`), `computeRows` in [`g2-app/src/merchant-model.ts`](../g2-app/src/merchant-model.ts) offers `row('voice', 'Voice Charge', 'Voice')`:

| Screen | Default Focus (unchanged) | Row Order (`voice_navigate` present) | Fast Gesture Path to `VOICE_CHARGE` | Row Order (`voice_navigate` absent — M8 parity) |
|---|---|---|---|---|
| `HOME_DASHBOARD` | `new` (or `queue` when `alertCount > 0`) | `new`, `queue`, `history`, `summary`, `status`, **`voice`** (6/6) | From `new`: `Up` × 1 (wraps to 6/6) → `Tap` | `new`, `queue`, `history`, `summary`, `status`, `voice` (6/6) |
| `NEW_CHARGE_HUB` | `customer` (when no customer picked) or `prepare` (when customer picked) | `prepare`, `customer`, `amount`, **`voice`**, `home` (4/5) *(omitted while `awaitingPrepare \|\| prepareInFlight`)* | From `prepare`: `Up` × 2 → `Tap`; from `customer`: `Down` × 2 → `Tap` | `prepare`, `customer`, `amount`, `home` (4 rows) |
| `ACTIVE_ORDER_QUEUE` | `new` (or `inspect` when underpaid) | `new`, `cancel`, `inspect`, `[next]`, **`voice`**, `home` (or `inspect`, `cancel`, `[next]`, `new`, **`voice`**, `home` when underpaid; `new`, **`voice`**, `home` when empty) | From line 1: `Up` × 2 → `Tap` | Same without `voice` |
| `HISTORY_LIST` | First `order:<code>` (or `new` when empty) | `filter`, `order:...`, `[older]`, **`voice`**, `home` (or `new`, `[older]`, **`voice`**, `home` when empty) | From `filter`: `Up` × 2 → `Tap` | Same without `voice` |
| `DAILY_SUMMARY` | `orders` | `orders`, `new`, **`voice`**, `home` (3/4) | From `orders`: `Up` × 2 (or `Down` × 2) → `Tap` | `orders`, `new`, `home` (3 rows) |
| `SETTINGS_STATUS` | `page` (or `sync` when watcher unhealthy) | `page`, `sync`, **`voice`**, `home` (3/4) | From `page`: `Up` × 2 (or `Down` × 2) → `Tap` | `page`, `sync`, `home` (3 rows) |

### 2.1 Unreachability During Pending `Prepare` (`awaitingPrepare`)

Per contract C-7 and BUILD 3:
- While `nav.awaitingPrepare || flow.prepareInFlight` is true on `NEW_CHARGE_HUB`, `computeRows('NEW_CHARGE_HUB', ctx)` omits the `'voice'` row (`['prepare', 'customer', 'amount', 'home']`).
- Both `activateVoiceRow('voice')` and `startSimulatedVoice(...)` explicitly guard against `this.nav.route === 'NEW_CHARGE_HUB' && (this.nav.awaitingPrepare || flow.prepareInFlight)` and refuse to start a voice run.
- Because voice cannot be started from `NEW_CHARGE_HUB` while a prepare request is in flight, no `"Leave New Charge?"` confirmation step is required and the state is proven unreachable by unit test (`proves voice is unreachable from NEW_CHARGE_HUB while Prepare is pending (awaitingPrepare)` in [`g2-app/tests/m8b-voice-navigation.test.ts`](../g2-app/tests/m8b-voice-navigation.test.ts)).

---

## 3. Screen Texts, Navigation Acknowledgements & Refusals

All lens lines strictly respect the M7A/M8 display budgets (`status <= 28` chars, 1 line; `primary <= 28` chars/line, 2 lines; `footer <= 34` chars/line, 2 lines; printable ASCII `0x20..0x7E`, zero budget violations).

### 3.1 `VOICE_CHARGE` (`READY` Sub-state)

When `voice_navigate` capability is present and no customer is pre-selected on the hub, `VOICE_CHARGE` (`READY`) prompts the seller that both charges and screen jumps are available:
- `status`: `VOICE CHARGE | READY` (20 chars)
- `primary[0]`: `Tap to speak charge or jump` (27 chars)
- `primary[1]`: `E.g. Alex 2G or show today` (26 chars)
- `footer[0]`: `1/3 > [Start Listening]` (23 chars)
- `footer[1]`: `Down: [Go to + New Charge]` (26 chars)

When a customer is already selected on the hub (e.g. `@johaan_jis`, `0.5 GRAM`), `VOICE_CHARGE` (`READY`) continues to show the current hub context (`@johaan_jis` / `Hub: 0.5 GRAM | tap: speak`) so the seller knows single-field spoken corrections will merge onto it.

### 3.2 `voice_navigate` Application Rules (Contract C-7) & `"VOICE -> <TARGET>"` Acknowledgement

When `TillWsClient` receives `{type: "voice_navigate", voice_id, transcript, target, simulation}`:
1. **Strict shape check (`parseVoiceNavigate` in [`g2-app/src/ws-client.ts`](../g2-app/src/ws-client.ts)):**
   - `voice_id` must be a non-empty string;
   - `transcript` must be a string (clamped to `MAX_TRANSCRIPT_CHARS = 180`);
   - `simulation` must be a boolean;
   - `target` must be a member of the closed set `{'HOME', 'TODAY', 'PENDING', 'HISTORY', 'CUSTOMERS', 'STATUS'}`. Any other target (`CONFIRM`, `SEND`, `CANCEL`, `NEW_CHARGE_HUB`, etc.) is dropped at parse time (`returns null`).
2. **Stale/phase/route check (`handleVoiceNavigate` in [`g2-app/src/flow-state.ts`](../g2-app/src/flow-state.ts) & [`g2-app/src/merchant-nav.ts`](../g2-app/src/merchant-nav.ts)):**
   - Accepted **only** if `backendCapabilities(flow).voiceNavigate` is true, `this.nav.route === 'VOICE_CHARGE'`, `this.nav.voice.phase === 'ACTIVE'`, `flow.voice !== null`, `flow.voice.phase === 'processing'`, and `flow.voice.voiceId === message.voice_id`.
   - Otherwise the frame is dropped as stale with no state change.
3. **Target mapping & guard preservation:**
   - Routes via `this.go(targetRoute, undefined, { voice: IDLE_VOICE_CHARGE, notice: voiceNavigateAckLabel(message.target, message.simulation) })`, so `effectiveScreen(flow)` still enforces all connection/auth/origin/offline guard screens.
   - Closed target map (`VOICE_NAVIGATE_ROUTE_MAP`):
     - `HOME` → `HOME_DASHBOARD` (`footer[1]`: `VOICE -> HOME` / `SIM VOICE -> HOME`)
     - `TODAY` → `DAILY_SUMMARY` (`footer[1]`: `VOICE -> TODAY` / `SIM VOICE -> TODAY`)
     - `PENDING` → `ACTIVE_ORDER_QUEUE` (`footer[1]`: `VOICE -> PENDING` / `SIM VOICE -> PENDING`)
     - `HISTORY` → `HISTORY_LIST` (`footer[1]`: `VOICE -> HISTORY` / `SIM VOICE -> HISTORY`)
     - `CUSTOMERS` → `CUSTOMER_SELECT` (`footer[1]`: `VOICE -> CUSTOMERS` / `SIM VOICE -> CUSTOMERS`; view/select only — tapping a customer only sets `nav.selection.customer` on the form and sends no network command)
     - `STATUS` → `SETTINGS_STATUS` (`footer[1]`: `VOICE -> STATUS` / `SIM VOICE -> STATUS`)
4. **Form preservation:**
   - `this.nav.selection` (`customer` and `amountNano`) is untouched by `handleVoiceNavigate` and `go()`. A selection made on `NEW_CHARGE_HUB` before jumping to `TODAY`, `STATUS`, `PENDING`, or `HISTORY` remains intact when the seller returns to `NEW_CHARGE_HUB`.
5. **Transient footer acknowledgement:**
   - `nav.notice` (`VOICE -> <TARGET>`, 13–18 chars, or `SIM VOICE -> <TARGET>`, 17–22 chars) is shown on `footer[1]` of all six destination screens (`buildHome`, `buildSummary`, `buildQueue`, `buildHistory`, `buildCustomerSelect`, `buildSettings` in [`g2-app/src/merchant-lens.ts`](../g2-app/src/merchant-lens.ts)) and automatically clears on the next scroll or tap gesture.

### 3.3 Spoken Corrections From `NEW_CHARGE_HUB`

Because `NEW_CHARGE_HUB` now has a `[Voice Charge]` entry row (row 4/5), a seller who already picked `@johaan_jis` or `2 GRAM` on the hub can tap `[Voice Charge]` and speak a single-field correction such as `"Change it to five grams"` or `"Actually, charge Maria"`:
- The backend emits an ordinary `voice_proposal` frame with only `amount_nano` or `customer` populated.
- `startVoiceRun` captures `base = selectionAsBase(this.nav.selection)` when voice starts from the hub (or any screen).
- `mergeVoiceProposal` overwrites the stated field and keeps the unstated field from `base`, rendering `VOICE | SET AMOUNT` (`@johaan_jis` / `5 GRAM`) or `VOICE | SET CUSTOMER` (`@maria_santos` / `2 GRAM (kept)`).
- Tapping `[Use in New Charge ->]` returns to `NEW_CHARGE_HUB` with focus on `[Prepare Draft ->]` and sends zero network commands.

### 3.4 Refusal Display

When the seller speaks an unsupported command (e.g. `"confirm the charge"`, `"cancel order"`, `"send it"`), the backend returns a `voice_proposal` refusal (`customer: null, amount_nano: null, candidates: [], message: "Only voice charges and navigation commands are supported"`):
- `refusalCopy` in [`g2-app/src/merchant-lens.ts`](../g2-app/src/merchant-lens.ts) maps this to:
  - `status`: `VOICE REFUSED | COMMAND` (23 chars)
  - `primary[0]`: `Voice only fills or jumps` (25 chars)
  - `primary[1]`: `Heard: <tail of transcript>` (`<= 28` chars, or `Use buttons to confirm/cancel` if transcript is empty)
  - `footer[0]`: `1/3 > [Speak Again]` (19 chars)
  - `footer[1]`: `Hub unchanged` (13 chars)
- For M8-only backends returning `"Only voice charges are supported here"`, `refusalCopy` preserves the exact M8 line `Voice only fills charges`.

---

## 4. Companion `eos→visible` Latency Instrumentation

Per contract C-6 and BUILD 5:
- When `TillFlowStore` accepts a terminal voice frame (`handleVoiceProposal`, `handleVoiceNavigate`, or voice-scoped `handleServerError`), it calls `recordVoiceResultReceived(voiceId)`, stamping `lastVoiceResultReceivedAtMs = this.now()`.
- When `MerchantApp` / `main.ts` commits the resulting `lensView` render (synchronously after state transition and updated on `g2Controller.render(state.lensView)` promise resolution), `app.recordVoiceResultVisible()` computes:
  - `clientDeltaMs = Math.max(0, Math.round(visibleAtMs - lastVoiceResultReceivedAtMs))`
  - `eosToVisibleMs = Math.round(metrics.eos_to_result_ms + clientDeltaMs)` (computed whether `voice_metrics` arrives before or after render commit).
- **Companion-only display (`#voice-metrics-box` in [`g2-app/src/main.ts`](../g2-app/src/main.ts)):**
  - Displays `eos→visible=<eosToVisibleMs>ms (eos_to_result=<eos_to_result_ms>ms + client=<clientDeltaMs>ms)` alongside the numeric `voice_metrics` fields (`stt_ms`, `parser_ms`, `total_turn_ms`, etc.).
  - Never rendered on the glasses lens (`status`, `primary`, or `footer`).

---

## 5. `?preview=1` Browser Mock-Transport Simulated Navigation Table

Per BUILD 8, when running `?preview=1` in the browser, the companion preview panel includes preset buttons for both charge phrases and the six navigation phrases, and `app.startSimulatedVoice(text, { allowOfflineMockNavigation: true })` matches against `SIMULATED_VOICE_NAVIGATION_TABLE`:

| Simulated Phrase (case-insensitive, trailing `.!?` stripped) | Emitted `voice_navigate.target` | Destination Screen | Lens `footer[1]` Acknowledgement |
|---|---|---|---|
| `go home` | `HOME` | `HOME_DASHBOARD` | `SIM VOICE -> HOME` |
| `show today's sales` | `TODAY` | `DAILY_SUMMARY` | `SIM VOICE -> TODAY` |
| `show pending payments` | `PENDING` | `ACTIVE_ORDER_QUEUE` | `SIM VOICE -> PENDING` |
| `show payment history` | `HISTORY` | `HISTORY_LIST` | `SIM VOICE -> HISTORY` |
| `show my customers` | `CUSTOMERS` | `CUSTOMER_SELECT` | `SIM VOICE -> CUSTOMERS` |
| `show system status` | `STATUS` | `SETTINGS_STATUS` | `SIM VOICE -> STATUS` |

When matching one of these six phrases in `?preview=1` offline mock mode (`allowOfflineMockNavigation: true`), `MerchantApp` steps through `startOfflineSimulatedVoice()` → `handleVoiceListening` → `handleVoiceTranscript` → `handleVoiceProcessing` → `handleVoiceNavigate` → `handleVoiceMetrics` locally so the full navigation UX and `SIM VOICE -> <TARGET>` acknowledgement can be inspected in `?preview=1` without a running backend.

---

## 6. Renderer Dump (`TILL_DUMP_VOICE=1`)

Command:
```bash
cd g2-app && TILL_DUMP_VOICE=1 npx vitest run tests/m8b-voice-navigation.test.ts
```

Output (all 14 M8B entry, ready, destination acknowledgement, and refusal frames; `violations: none` and companion mirror parity verified on every frame):

```text
=== M8B HOME_DASHBOARD (focus Voice Charge) [HOME_DASHBOARD / focus=voice / rows=new,queue,history,summary,status,voice]
+------------------------------------+
| [TILL] MOCK | TODAY: 3 OK          | (25)
+------------------------------------+
| WAITING ...000001 580s             | (22)
| 1.5 GRAM                           | (8)
+------------------------------------+
| 6/6 > [Voice Charge]               | (20)
| Down: [+ New Charge]               | (20)
+------------------------------------+
violations: none

=== M8B NEW_CHARGE_HUB (focus Voice Charge) [NEW_CHARGE_HUB / focus=voice / rows=prepare,customer,amount,voice,home]
+------------------------------------+
| NEW CHARGE | PICK CUSTOMER         | (26)
+------------------------------------+
| Customer: tap below                | (19)
| 0.5 GRAM (default)                 | (18)
+------------------------------------+
| 4/5 > [Voice Charge]               | (20)
| Down: [< Back Home]                | (19)
+------------------------------------+
violations: none

=== M8B ACTIVE_ORDER_QUEUE (focus Voice Charge) [ACTIVE_ORDER_QUEUE / focus=voice / rows=new,cancel,inspect,voice,home]
+------------------------------------+
| WAITING 1/1 | ...000001 580s       | (28)
+------------------------------------+
| 0 / 1.5 GRAM                       | (12)
| @alex                              | (5)
+------------------------------------+
| 4/5 > [Voice Charge]               | (20)
| Down: [< Back Home]                | (19)
+------------------------------------+
violations: none

=== M8B HISTORY_LIST (focus Voice Charge) [HISTORY_LIST / focus=voice / rows=filter,order:TILL-H00000000002,order:TILL-Q00000000001,older,voice,home]
+------------------------------------+
| HISTORY (ALL: 2) (5/6)             | (22)
+------------------------------------+
| ...000002 PAID 11:59               | (20)
| ...000001 WAIT 12:00               | (20)
+------------------------------------+
| 5/6 > [Voice Charge]               | (20)
| Down: [< Back Home]                | (19)
+------------------------------------+
violations: none

=== M8B DAILY_SUMMARY (focus Voice Charge) [DAILY_SUMMARY / focus=voice / rows=orders,new,voice,home]
+------------------------------------+
| TODAY ASIA/DUBAI 2026-11-26        | (27)
+------------------------------------+
| 4.5 GRAM                           | (8)
| 3 PAID | 0 PROBLEMS                | (19)
+------------------------------------+
| 3/4 > [Voice Charge]               | (20)
| Down: [< Back Home]                | (19)
+------------------------------------+
violations: none

=== M8B SETTINGS_STATUS (focus Voice Charge) [SETTINGS_STATUS / focus=voice / rows=page,sync,voice,home]
+------------------------------------+
| SYSTEM STATUS | P1/2               | (20)
+------------------------------------+
| PAIRED | WATCHER: HEALTHY          | (25)
| Session active                     | (14)
+------------------------------------+
| 3/4 > [Voice Charge]               | (20)
| Down: [< Back Home]                | (19)
+------------------------------------+
violations: none

=== M8B VOICE_CHARGE READY (charges + navigation) [VOICE_CHARGE / focus=listen / rows=listen,new,home]
+------------------------------------+
| VOICE CHARGE | READY               | (20)
+------------------------------------+
| Tap to speak charge or jump        | (27)
| E.g. Alex 2G or show today         | (26)
+------------------------------------+
| 1/3 > [Start Listening]            | (23)
| Down: [Go to + New Charge]         | (26)
+------------------------------------+
violations: none

=== M8B Destination after voice_navigate (HOME) [HOME_DASHBOARD / focus=new / rows=new,queue,history,summary,status,voice]
+------------------------------------+
| [TILL] MOCK | TODAY: 3 OK          | (25)
+------------------------------------+
| WAITING ...000001 580s             | (22)
| 1.5 GRAM                           | (8)
+------------------------------------+
| 1/6 > [+ New Charge]               | (20)
| VOICE -> HOME                      | (13)
+------------------------------------+
violations: none

=== M8B Destination after voice_navigate (TODAY) [DAILY_SUMMARY / focus=orders / rows=orders,new,voice,home]
+------------------------------------+
| TODAY ASIA/DUBAI 2026-11-26        | (27)
+------------------------------------+
| 4.5 GRAM                           | (8)
| 3 PAID | 0 PROBLEMS                | (19)
+------------------------------------+
| 1/4 > [View Today Orders]          | (25)
| VOICE -> TODAY                     | (14)
+------------------------------------+
violations: none

=== M8B Destination after voice_navigate (PENDING) [ACTIVE_ORDER_QUEUE / focus=new / rows=new,cancel,inspect,voice,home]
+------------------------------------+
| WAITING 1/1 | ...000001 580s       | (28)
+------------------------------------+
| 0 / 1.5 GRAM                       | (12)
| @alex                              | (5)
+------------------------------------+
| 1/5 > [+ New Charge]               | (20)
| VOICE -> PENDING                   | (16)
+------------------------------------+
violations: none

=== M8B Destination after voice_navigate (HISTORY) [HISTORY_LIST / focus=order:TILL-H00000000002 / rows=filter,order:TILL-H00000000002,order:TILL-Q00000000001,older,voice,home]
+------------------------------------+
| HISTORY (ALL: 2) (2/6)             | (22)
+------------------------------------+
| ...000002 PAID 11:59               | (20)
| 2 GRAM                             | (6)
+------------------------------------+
| 2/6 > [Inspect ...000002]          | (25)
| VOICE -> HISTORY                   | (16)
+------------------------------------+
violations: none

=== M8B Destination after voice_navigate (CUSTOMERS) [CUSTOMER_SELECT / focus=customer:1001 / rows=customer:1001,customer:1002,customer:1003,customer:1005,customer:1006,customer:1007,back]
+------------------------------------+
| SELECT CUSTOMER (1/7)              | (21)
+------------------------------------+
| > @alex                            | (7)
|   @bob                             | (6)
+------------------------------------+
| 1/7 > [Select Customer]            | (23)
| VOICE -> CUSTOMERS                 | (18)
+------------------------------------+
violations: none

=== M8B Destination after voice_navigate (STATUS) [SETTINGS_STATUS / focus=page / rows=page,sync,voice,home]
+------------------------------------+
| SYSTEM STATUS | P1/2               | (20)
+------------------------------------+
| PAIRED | WATCHER: HEALTHY          | (25)
| Session active                     | (14)
+------------------------------------+
| 1/4 > [Page 2: Gates]              | (21)
| VOICE -> STATUS                    | (15)
+------------------------------------+
violations: none

=== M8B REFUSED (command) [VOICE_CHARGE / focus=again / rows=again,new,home]
+------------------------------------+
| VOICE REFUSED | COMMAND            | (23)
+------------------------------------+
| Voice only fills or jumps          | (25)
| Heard: ...the charge now           | (24)
+------------------------------------+
| 1/3 > [Speak Again]                | (19)
| Hub unchanged                      | (13)
+------------------------------------+
violations: none
```

---

## 7. Implementation Notes (`N-1`..`N-4`) & Verification

- **`N-1` (`voice_navigate` capability gating for M8 backwards compatibility):** Adding `[Voice Charge]` to `NEW_CHARGE_HUB`, `ACTIVE_ORDER_QUEUE`, `HISTORY_LIST`, `DAILY_SUMMARY`, and `SETTINGS_STATUS` is gated on `backendCapabilities(flow).voiceNavigate` (`snapshot.capabilities.includes('voice_navigate')`). When connected to an M8-only backend (which advertises `voice_proposal` without `voice_navigate`), `NEW_CHARGE_HUB` keeps its exact 4-row layout (`prepare`, `customer`, `amount`, `home`) and all existing 303 M8 tests pass unmodified.
- **`N-2` (`awaitingPrepare` hub protection):** Instead of adding a modal `"Leave New Charge?"` interrupt on `NEW_CHARGE_HUB`, `computeRows` omits the `'voice'` row while `nav.awaitingPrepare || flow.prepareInFlight` is true, and `activateVoiceRow` / `startSimulatedVoice` refuse to start voice during that window. This makes leaving the hub via voice while a prepare is in flight unreachable.
- **`N-3` (Bidirectional `eos→visible` metric correlation):** On real hardware or async SDK bridges, `voice_metrics` can arrive either right after `voice_proposal` / `voice_navigate` (before the async `g2Controller.render()` promise resolves) or slightly after render commit. `TillFlowStore.recordVoiceResultReceived` and `recordVoiceResultVisible` handle both arrival orders so `lastVoiceMetrics.eosToVisibleMs` is always populated once both events have occurred.
- **`N-4` (ASCII arrow in lens acknowledgement):** Because the lens renderer enforces printable ASCII (`0x20..0x7E`), the lens footer acknowledgement uses `VOICE -> <TARGET>` (`SIM VOICE -> <TARGET>`), while the companion HTML UI displays `eos→visible`.
