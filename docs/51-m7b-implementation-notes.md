# 51. M7B implementation notes: native merchant navigation (frontend only)

**Status:** M7B implemented in `g2-app/` only. Committed locally; not pushed, merged or deployed. No backend, schema, accounting, reconciliation or audit change. Nothing was run against a live server or the Mac simulator.

Design source: [docs48](48-m7a-native-merchant-design.md). Plan: [docs49](49-m7b-m7d-implementation-plan.md) §3 M7B. Acceptance: [docs50](50-m7a-simulator-acceptance-checklist.md) §2 (U-01 to U-05).

## 1. What was built

| File | Role |
|---|---|
| `g2-app/src/merchant-model.ts` (new) | Screen ids (0A-0D, 1-11 plus 5C), constants (presets 0.5/1/2/5/10 GRAM, stepper 0.1-20 GRAM, steps 0.1/0.5/1/5), action rows per screen, default focus, confirm-terms evaluation, capability flags. |
| `g2-app/src/merchant-lens.ts` (new) | Pure formatter: one `MerchantLensViewModel` per screen with the three region strings, line kinds, row ids, focus, `sendAvailable` and `budgetViolations`. |
| `g2-app/src/merchant-nav.ts` (new) | `MerchantApp` state machine. Wraps `TillFlowStore` in merchant mode and implements the native controller's `TillG2FlowTarget`. |
| `g2-app/src/companion-mirror.ts` (new) | Writes the same three region strings to the companion `companion-lens-*` elements. |
| `g2-app/src/lens-view-model.ts` | Line-budget primitives: `LensLine` (normal/handle), `fitLensLine` (choose a candidate, never truncate), `auditLensRegion` (1/2/2 lines, 28/34 chars, ASCII, 120/220/220 bytes). |
| `g2-app/src/flow-state.ts` | New option `merchantNavigation`. It makes legacy `handleTap`/`handleScroll`/`retryConfirm` inert. Adds guarded `requestPrepareCharge`, `confirmDraft(draftId)`, `cancelOpenOrder(code)`, `requestSnapshot`, `discardUnsolicitedDraft` and `getServerNowMs`. Default behaviour (M2-M6) is unchanged. |
| `g2-app/src/sdk-bridge.ts` | Controller takes the structural `TillG2FlowTarget`. Adds `enableLongPress`/`enableMenuEvents`, both off by default. Long-press release is always ignored. When a CONFIRM card cannot be delivered after bounded retries, `handleConfirmDeliveryFailure` is called. CLICK with an omitted `eventType` is handled as before. |
| `g2-app/src/types.ts` | Optional `SnapshotMessage.customers` (PROPOSED M7C (b)), read only when present. `prepare_charge` stays parameterless at type level. |
| `g2-app/src/main.ts` | Gestures and WS callbacks go to `MerchantApp`. The companion mirror uses `renderCompanionMirror`. The companion "Retry Confirm" button is never shown. The voice-simulation panel is hidden. `[Retry Connection]` is wired to the WS client. |
| `g2-app/tests/m7b-*.ts` (new) | Helpers, navigation matrix, seeded property test and reconnect recovery, native/companion parity over the real SDK mock transport. |

### Safety model
- **Confirm path.** `confirm {draft_id}` is emitted only from `MerchantApp.sendConfirm`. All of these must hold:
  - Click on CONFIRM_CHARGE with `[Send Request]` focused and `sendAvailable`;
  - the draft id equals both the card's draft and the store's current draft;
  - the backend is healthy and no confirm is in flight (retry after a timeout reuses the same id).
- **Bridge delivery guard.** All three cards map to legacy screen `CONFIRM`. Their delivery identity includes the focused row, so the bridge drops a click until the frame that shows `[Send Request]` focused has been delivered.
- **Focus on the cards.** They open on the safe row and focus is clamped. Only `Down` reaches `[Send Request]` / `[Cancel ...]`, so a first click on a new card discards (or keeps) and never sends.
- **Cancel path.** `cancel {code}` is emitted only from `MerchantApp.sendCancel`: Click on CANCEL_CONFIRM with the cancel row focused, and the order still open in the snapshot.
- **Solicited drafts only.** A `confirm` frame is shown only if it answers this connection's `prepare_charge` while the seller is on the hub. Anything else is discarded server-side and never shown. If a card is open, it is voided.
- **Disconnect, unhealthy watcher, display failure.** These block the card into 5C with `[Send Request]` removed. If confirm had been sent, 5C says "SENT - CHECK ACTIVE QUEUE".
- **Reconnect.** The first snapshot after a reconnect triggers `request_snapshot`. The store has already dropped the old draft, so the old card can never become confirmable.
- **Double tap.** The bridge still calls `shutDownPageContainer(1)` on every screen. The app only sends `discard_draft` if a draft exists.
- **Snapshot updates.** They never move focus: focus is anchored by row id (`customer:<id>`, `preset:<nano>`, `order:<code>`, action ids) and the queue by order code. They change the screen only for documented safety reasons:
  - disconnect or unhealthy watcher → 5C;
  - the watched order is paid → 6D;
  - the cancel target is no longer open → back to the queue.

### Backend capability boundary (owner decision 3)
- `PARAMETERIZED_PREPARE_SUPPORTED = false` (compile-time). `prepare_charge` is always `{type:'prepare_charge'}`.
- **Customer.** "SINGLE CUSTOMER MODE / Server picks the customer" unless `snapshot.customers` is present. If it is, the roster list (≤ 20) is used. Tests exercise it with a synthetic roster.
- **Amount.** Presets and the stepper are selectable. The hub and preset screens say "Server offers 0.5 GRAM only".
- **Confirm card.** It shows exactly the server's `amount_nano`/`asset`/`customer`. If these differ from the local selection, it goes to 5C "SERVER TERMS DIFFER" and explains, e.g. "Picked 1 GRAM: not offered".
- **History and detail.** History is today only (`open_orders` + `recent_terminal_orders`). Detail uses snapshot data. `list_orders` and `get_order` are never sent.

## 2. Deviations from docs48 (with reasons)
1. **Card focus is clamped, not toggled.** On 5A, 5C and 6C, `Up` at the safe row stays there. Owner decision 1 requires an explicit Down to reach Send.
2. **Reconnect restores the previous route, not always Home.** CANCEL_CONFIRM returns to the queue, and a blocked confirm card stays blocked. This was required so that an open-order waiting screen is restored after reconnect.
3. **0D has no `[Cached Queue]` row.** The stale open-order count and retry attempt are shown in `primary` instead. A stale list should not invite actions.
4. **The 6C status line has no TTL countdown.** The countdown would change the card's delivery identity every second and drop legitimate clicks.
5. **Default draft amount is 0.5 GRAM** (today's backend default), so AMOUNT_PRESET focuses 0.5, not 1 GRAM.
6. **Customer select without the roster** shows the honest single-customer state with `[Use Server Customer]` / `[< Back]`. The empty-roster state uses `[< Back]` to the hub.
7. **History has no `[Load Older]`, and there is no `get_order`.** Detail page 2 shows the full `TILL-` code and the status time from the snapshot; it does not show reconciliation provenance, which needs (d). When opened from the queue, detail returns to the queue (`[< Back to Queue]`).
8. **The queue shows open orders only.** `snapshot.problems` appear as counts and a headline on Home, Queue and Summary. Per-problem triage stays in the companion.
9. **6D celebration triggers** only while the seller watches the queue, or that order's cancel card.
10. **Voice Shortcut is a pure gate.** The companion voice-simulation panel is hidden in merchant mode, because simulated voice is not routed through the M7B screens.
11. **Status lines use ` | ` separators** instead of space padding (e.g. `CONFIRM CHARGE | DFT:c91a`). Lines whose docs48 form would exceed 28 characters fall back to shorter candidates (e.g. the detail status `...2M6R8X PENDING P1/2`).
12. **Handles must be 1..32 characters.** The legacy validator accepted 33. A 33-character username blocks the card instead of being shown.
13. **File placement.** The state machine and screen formatter are in new modules rather than inside `flow-state.ts`/`lens-view-model.ts`, so the M2-M6 store and its 84 tests stay intact. The budget primitives are in `lens-view-model.ts`.

## 3. Verification (this worktree)
- `npx tsc --noEmit`: clean.
- `npx vitest run`: 11 files passed, 2 skipped; **175 passed, 2 skipped**. The baseline was 84 passed, 2 skipped. The 91 new tests are in `tests/m7b-*`.
- `npm run build`: succeeds.
- The property test replays 3000 seeded sequences × 60 steps against a fake backend with disconnects, watcher flips, unsolicited frames, paid/underpaid chain events and timers. It also runs exhaustive 4^5 gesture sequences from a fresh card. Runtime is about 13 s.

## 4. Known limits and unverified items
- Nothing has been checked on the Mac `evenhub-simulator@0.9.5` or on physical G2 hardware. The 28/34 budgets remain pending glyph calibration (docs50 §3).
- The long-press and menu paths are tested only with the gates forced on in unit tests. Both stay off until PROBE-LP / PROBE-MENU pass.
- The companion page (`main.ts`) is type-checked and built but not exercised in a browser.
- HH:MM in history and detail uses `Intl.DateTimeFormat` with the snapshot timezone. The Even App WebView's ICU support is unverified; it falls back to UTC with a `Z` suffix.
- Clicks on non-card screens are not delivery-gated; only the three financial cards are.

## 5. Closeout after Mac simulator acceptance (2026-11-26)
The operator validated `b2f8d50` on the Mac `evenhub-simulator@0.9.5` with mock payments and mock Telegram:
- **PASS:** navigation, rendering, customer and amount selection, server-terms mismatch blocking, Discard-first confirmation, mock settlement and daily totals, history/detail/audit page, Repeat Charge without submission, cancel with Keep Order default, device gates and native exit, session recovery after reopening, and disconnect blocking with fresh-draft recovery.
- **Partial payment and top-up:** passed, but the intermediate screenshot was not captured.

Fixes in this closeout:
1. **Argon LOW-1.** When the first snapshot carries an alert (underpaid order or problem), Home's initial focus is now `[Active Queue (N)]` (`merchant-nav.ts`, first hydration).
2. **Argon LOW-2.** A 32-character username on customer select keeps a one-character focus marker (`>@user` / ` @user`, 34 characters). `HANDLE_ONLY_LINE_RE` accepts the one-character prefixes.
3. **Argon LOW-3.** With the custom amount locked, the footer keeps its `Down: [...]` hint and "Server: 0.5 GRAM only" moves to primary line 2.
4. **Paired status wording.** When paired and healthy, Settings page 1 says `Session active` instead of `Re-pair in companion app`. Re-pair wording remains only on the unpaired/expired guard (0B).
5. **State diagram numbering** now matches docs48: CONFIRM_CHARGE 5A/5B, CONFIRM_BLOCKED 5C, queue 6A/6B, CANCEL_CONFIRM 6C, PAID_CELEBRATION 6D. docs48, docs50 and the wireframes were updated for item 4.

Tests: `g2-app/tests/m7b-closeout.test.ts`.
