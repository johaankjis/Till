# 69. M8C Ask Till interface (frontend)

**Status:** implemented offline only, on branch `m8c/frontend-glm` (from `75bdb74`, the M8C plan commit).
**Scope:** `g2-app/` only + this document and its index entry in [`docs/README.md`](README.md).
**Contract:** [`docs/67-m8c-ask-till-plan-and-contract.md`](67-m8c-ask-till-plan-and-contract.md) §3 (frames, safety), §5 (interface), §6 (file ownership); the manager-owned constants in [`g2-app/src/assistant-contract.ts`](../g2-app/src/assistant-contract.ts) are imported, never edited.
**Extends:** M8B ([`docs/63`](63-m8b-voice-navigation-ux.md), [`docs/61`](61-m8b-openrouter-voice-and-navigation-plan.md)); M8 ([`docs/58`](58-m8-voice-interaction-design.md), [`docs/59`](59-m8-frontend-voice-notes.md)).

**Core rule (unchanged):** voice never sends, confirms, cancels or pays. Ask Till only fills the New Charge form, answers read-only questions, or asks for a pick. The only order path is still explicit `[Prepare Draft ->]` on the hub, the confirm card with `[Discard Draft (Safe)]` focused, Down, `[Send Request]`.

---

## 1. Home and the single voice entry (BUILD 1)

`computeRows('HOME_DASHBOARD', ...)` in [`merchant-model.ts`](../g2-app/src/merchant-model.ts) now returns exactly:

```
row('voice',  'Ask Till')
row('new',    '+ New Charge')
row('queue',  'Active Queue (N)')
row('history','History')
row('summary','Today Summary')
row('status', 'System Status')
```

- **Ask Till is row 1 and the only voice entry point.** The M8B `[Voice Charge]` rows on `NEW_CHARGE_HUB`, `ACTIVE_ORDER_QUEUE`, `HISTORY_LIST`, `DAILY_SUMMARY` and `SETTINGS_STATUS` are **removed** (unconditionally, with or without the `voice_navigate` capability), and `VOICE_ENTRY_SCREENS` is deleted. From Home, Ask Till is two gestures from the default focus: `Up` (wraps to row 1) + `Click`.
- **The default focus rules are unchanged (docs/48):** Active Queue when alerts exist (`alertCount > 0`), otherwise New Charge. `defaultFocusId('HOME_DASHBOARD')` is untouched; only the row order changed (Active Queue moved from 2/6 to 3/6 — one M7B closeout assertion updated, see U-2).
- All line and width budgets are kept (28 chars per normal line, 34 for a handle-only line, regions of 1/2/2 lines, per-region byte caps); every rendered frame in §8 has `violations: none`.

## 2. The Ask Till route and its states (BUILD 2)

The route id stays `VOICE_CHARGE` (U-1); the screen brands itself `ASK TILL` whenever the snapshot advertises the `assistant` capability. The stored phase (`nav.voice.phase`) gains two values, `ANSWER` and `CLARIFY`; the sub-state machine (`voiceChargeSubstate`) now has:

| State | Phase / sub-state | Rows | Notes |
|---|---|---|---|
| Ready | `IDLE` → `READY`/`NOT_CONFIGURED` | `listen`, `new`, `home` | Status `ASK TILL | READY`; footer[1] shows the configured silence, e.g. `Stops after 0.7s quiet` (docs/67 §3.7). Without the capability the M8B text is byte-identical. |
| Listening | `ACTIVE` + `flow.voice.phase = listening` | `stop`, `cancel` | The stop hint shows the configured silence with the assistant capability (`Stops after 0.7s quiet`), the legacy `1.5s silence auto-stops` otherwise. The backend endpointer is the only automatic stop; this is display only (the frontend detector removal belongs to the capture worker). |
| Processing | `ACTIVE` + `processing` | `cancel`, `home` | Unchanged from M8. |
| Answer | `ANSWER` | `page:0..N`, `again` (mic-gated), `new`, `home` | Read-only. Title in `status`, lines exactly as sent (two per page, see U-5), then 2-item pages (`ASK TILL | LIST i/j`). Click on a page row is a no-op. |
| Charge proposal | `PROPOSAL`/`AMBIGUITY` (M8) | `use`, `again`, `home` (or candidates) | Reuses the M8 `voice_proposal` merge rule (stated fields overwrite; unstated keep) and the `Use -> hub` handoff unchanged. |
| Clarification | `CLARIFY` | `candidate:<id>...`, `again`, `home` | The candidates as a pick list plus Speak Again and Back. Without candidates: the question (word-wrapped to two lines) + `Heard:` line. |
| Error | `ERROR` → `VOICE_ERROR` | `again`, `new`, `home` | Seller-safe copy from `voiceErrorCopy` + Speak Again (U-9). |

**Silence line sources** (`endpointSilenceMs`): the `listening` ACK's `endpoint.silence_ms` (stored in `nav.voiceEndpoint` when present) → the snapshot's `voice.endpoint.silence_ms` → the M8B `voice.endpoint_ms` → `DEFAULT_SILENCE_MS` (700). Rendered by `silenceLine` as `Stops after 0.7s quiet` (always ≤ 28 chars).

**Clarification and the unknown-customer rule (docs/67 §3.4 rule 2).** `MerchantApp.handleAssistantClarify` replaces the screen content with a clarification state that has **no customer**: `nav.voice.proposal` is set to `null`, so any previously shown customer is cleared, never kept, and cannot be restored (no `previous` row, and `restoredVoice` only keeps the clarify state itself). The candidate list is re-validated against the **current** roster (unknown ids are dropped; a vanished candidate pick shows `Customer no longer listed`). A kept amount may ride along: `clarify.amountNano` is the amount Ask Till showed when the run started (the run's merge base), it survives Speak Again as the next run's base, and a candidate pick produces a complete proposal only then — `Use -> hub` via `useVoiceSelection`, nothing sent. The next `listen_start` context has `customer_id: null` while the clarify is on screen.

## 3. Frames and protocol (BUILD 3)

**Strict parsing** ([`ws-client.ts`](../g2-app/src/ws-client.ts)): `parseAssistantAnswer`, `parseAssistantClarify`, `parseCaptureStats` and `parseEndpointConfig` drop anything malformed or over the docs/67 §3.2 budget — title > 24, more than 4 lines, a line over 44 chars or non-printable-ASCII, more than 20 items, a bad item nano string, an unknown `QueryKind`/`ClarifyReason`, a question over 44, `heard` over 32, more than 5 candidates, duplicate or malformed candidate ids, a missing/non-object `stats`. A malformed `voice.endpoint` (snapshot) or ACK `endpoint` is dropped as a **field**; the rest of the snapshot/ACK survives (U-8).

**Stale-run rule.** A result frame is applied only when (a) the backend advertises `assistant`, (b) the route is still Ask Till, (c) `nav.voice.phase === 'ACTIVE'` (the run is the one on screen), and (d) the store accepts its `voice_id` for the active session (`TillFlowStore.handleAssistantAnswer` / `handleAssistantClarify`, which also close the mic if the result raced the `processing` frame). Anything else — wrong id, after Cancel, after Back, after disconnect, without the capability — is dropped with no state change. `capture_stats` is accepted for the active run or the last accepted run (the server sends it after the result frame).

**`listen_start` assistant fields (§3.1).** `MerchantApp` wraps the store's command sink (`forwardStoreCommand`): while the snapshot advertises `assistant`, every `listen_start` is sent with `assistant: true` and `context: { customer_id, amount_nano }` — what Ask Till currently shows (prior proposal, else kept clarify amount, else the hub selection; the customer is `null` while a clarify is on screen). Without the capability the command is forwarded byte-for-byte (M8B unchanged). This is the only place the fields are added; `startVoiceListen` and the capture path are untouched (they belong to the other worker).

**`assistant_reset` (§3.3).** `go()` sends `{ type: 'assistant_reset' }` whenever the route leaves Ask Till while the capability is advertised — Back Home, Go to + New Charge, `Use -> hub`, a candidate pick, a `voice_navigate` jump. It is not sent when entering, not sent without the capability, and not sent when the socket refuses delivery (the server clears context on disconnect anyway). It is the only new outbound command type anywhere in this change.

## 4. Companion (BUILD 4, `main.ts` + `index.html`)

The companion shows, in the new `#capture-stats-box` (never on the lens, proven by test):

- the `assistant` capability state and the configured silence: `configured silence: Stops after 0.7s quiet (silence_ms=700)`;
- the server `capture_stats` frame (from `flow.lastCaptureStats`, stored by the new `TillFlowStore.handleCaptureStats`);
- the **client capture counters**, read defensively (U-11): `readClientCaptureCounters` looks for a plain object of finite numbers under `clientCaptureStats` / `captureStats` on the flow state (and on `voice`); when this build does not expose them it prints `client capture counters: not exposed by this build (expected: pre_ack_frames_buffered, ...)`;
- `eos→visible` (unchanged M8B instrumentation, `#voice-metrics-box`).

The configured silence also appears on the Ask Till Ready screen (docs/67 §3.7 requires it there); `capture_stats`, the client counters and `eos→visible` never appear on the lens.

## 5. Long press (designed, disabled) and double tap (BUILD 5)

`MerchantApp.handleAssistantLongPress()` is the designed accelerator: when enabled, a long press on any **main** screen opens Ask Till. It is wired behind the manager-owned `ASSISTANT_LONG_PRESS_ENABLED` (assistant-contract.ts), which **stays false** until the input event is verified on the simulator, so the handler is inert — proven by a test that calls it from every route and guard screen and asserts no navigation and zero commands. It never fires on `CONFIRM_CHARGE`, `CONFIRM_BLOCKED`, `CANCEL_CONFIRM`, `PAID_CELEBRATION` or any guard screen (`ASSISTANT_LONG_PRESS_BLOCKED_SCREENS`). The bridge wiring in `sdk-bridge.ts` is left to the integration pass (U-10); the existing M7B `handleLongPress` Back-accelerator is unchanged. Double-tap stays native exit with the mic closed first (`handleDoubleTapExit` ordering unchanged, covered by test).

## 6. Safety (BUILD 6, docs/67 §3.4)

- **No assistant frame, stale or fresh, ever produces `prepare_charge`, `confirm`, `cancel` or `discard_draft` of an order draft.** Tested by delivering fresh and rogue answer/clarify/capture_stats frames from every relevant screen (Home, Hub, Ask Till idle, the confirm card, Queue, History) and asserting the outbound log did not grow, plus a 60-walk deterministic property interleave on active runs where the result frames must send nothing and every ANSWER page row must stay inert under Click. The only order path remains hub → card (Discard focused) → Down → Send.
- **UNKNOWN_CUSTOMER clears the old customer** (asserted on `nav.voice.proposal`, on the lens text and on the next `listen_start` context).
- **Answers render exactly the sent lines and fit the budgets** (title in status, lines verbatim; a 3-case exact-render test plus an 80-case random sweep over answers/clarifications with zero violations and companion parity; a 44-char line is never truncated — it shows `(see companion)` and records a violation).
- **Guard screens still win** (disconnect mid-run → `GUARD_OFFLINE`; the late frame is dropped; reconnect restores Ready with the honest notice).
- **M8B behaviour is unchanged without the capability** (assistant frames dropped entirely, `listen_start` without the new fields, exact M8B lens texts).

## 7. `?preview=1` panel (BUILD 7)

Nine new preset buttons fill the simulated-speech text box only: the 8 example sentences ("How much did I make today?", "How many payments are pending?", "Has Alex paid?", "Who are my customers?", "Is everything connected?", "Charge Alex three grams.", "Actually, make that five.", "Show me those payments.") plus "charge carol two grams". They use the existing `.voice-preset` mechanism (fill + `setSimulationText`; no run is started). Nothing is fabricated on the client: snapshots, capabilities and results always come from the connected backend.

## 8. Renderer dump (`TILL_DUMP_VOICE=1`)

```bash
cd g2-app && TILL_DUMP_VOICE=1 npx vitest run tests/m8c-ask-till-dump.test.ts -t "renders every Ask Till state"
```

Every Ask Till state, `violations: none`, companion mirror parity asserted on every frame:

```text
=== M8C HOME_DASHBOARD (focus Ask Till) [HOME_DASHBOARD / focus=voice / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| [TILL] MOCK | TODAY: 1 OK          | (25)
+------------------------------------+
| READY                              | (5)
| No sales yet today                 | (18)
+------------------------------------+
| 1/6 > [Ask Till]                   | (16)
| Down: [+ New Charge]               | (20)
+------------------------------------+
violations: none

=== ASK TILL READY (silence line) [VOICE_CHARGE / focus=listen / rows=listen,new,home]
+------------------------------------+
| ASK TILL | READY                   | (16)
+------------------------------------+
| Ask a charge or today info         | (26)
| E.g. how much did I make?          | (25)
+------------------------------------+
| 1/3 > [Start Listening]            | (23)
| Stops after 0.7s quiet             | (22)
+------------------------------------+
violations: none

=== ASK TILL LISTENING (live transcript) [VOICE_CHARGE / focus=stop / rows=stop,cancel]
+------------------------------------+
| * LISTENING | LIVE                 | (18)
+------------------------------------+
| how much did I make today          | (25)
| Listening... tap to stop           | (24)
+------------------------------------+
| 1/2 > [Stop Listening]             | (22)
| Stops after 0.7s quiet             | (22)
+------------------------------------+
violations: none

=== ASK TILL PROCESSING [VOICE_CHARGE / focus=cancel / rows=cancel,home]
+------------------------------------+
| PROCESSING | RESOLVING             | (22)
+------------------------------------+
| how much did I make today          | (25)
| Mic closed                         | (10)
+------------------------------------+
| 1/2 > [Cancel]                     | (14)
| Resolving voice proposal...        | (27)
+------------------------------------+
violations: none

=== ASK TILL ANSWER (title + lines 1-2) [VOICE_CHARGE / focus=page:0 / rows=page:0,page:1,page:2,again,new,home]
+------------------------------------+
| TODAY                              | (5)
+------------------------------------+
| 3 sales                            | (7)
| 4.5 GRAM                           | (8)
+------------------------------------+
| 1/6 > [Answer (read only)]         | (26)
| Down: [Answer (read only)]         | (26)
+------------------------------------+
violations: none

=== ASK TILL ANSWER (lines 3-4) [VOICE_CHARGE / focus=page:1 / rows=page:0,page:1,page:2,again,new,home]
+------------------------------------+
| TODAY                              | (5)
+------------------------------------+
| Best: 2 GRAM                       | (12)
| Newest 12:00                       | (12)
+------------------------------------+
| 2/6 > [Answer (read only)]         | (26)
| Down: [Payments (read only)]       | (28)
+------------------------------------+
violations: none

=== ASK TILL ANSWER (items page, read-only) [VOICE_CHARGE / focus=page:2 / rows=page:0,page:1,page:2,again,new,home]
+------------------------------------+
| ASK TILL | LIST 1/1                | (19)
+------------------------------------+
| @alex 1.5 PAID                     | (14)
| @bob 2 PENDING                     | (14)
+------------------------------------+
| 3/6 > [Payments (read only)]       | (28)
| Down: [Speak Again]                | (19)
+------------------------------------+
violations: none

=== ASK TILL CHARGE PROPOSAL (voice_proposal) [VOICE_CHARGE / focus=use / rows=use,again,home]
+------------------------------------+
| VOICE | SET BOTH                   | (16)
+------------------------------------+
| @alex                              | (5)
| 3 GRAM                             | (6)
+------------------------------------+
| 1/3 > [Use in New Charge ->]       | (28)
| Heard: ...alex three grams         | (26)
+------------------------------------+
violations: none

=== NEW_CHARGE_HUB after Use (voice filled) [NEW_CHARGE_HUB / focus=prepare / rows=prepare,customer,amount,home]
+------------------------------------+
| NEW CHARGE | VOICE FILLED          | (25)
+------------------------------------+
| @alex                              | (5)
| 3 GRAM                             | (6)
+------------------------------------+
| 1/4 > [Prepare Draft ->]           | (24)
| Voice: tap Prepare to check        | (27)
+------------------------------------+
violations: none

=== ASK TILL PROPOSAL before clarify (@alex shown) [VOICE_CHARGE / focus=use / rows=use,again,home]
+------------------------------------+
| VOICE | SET BOTH                   | (16)
+------------------------------------+
| @alex                              | (5)
| 2 GRAM                             | (6)
+------------------------------------+
| 1/3 > [Use in New Charge ->]       | (28)
| Heard: charge alex two grams       | (28)
+------------------------------------+
violations: none

=== ASK TILL CLARIFY UNKNOWN_CUSTOMER (old customer cleared) [VOICE_CHARGE / focus=candidate:1002 / rows=candidate:1002,candidate:1005,again,home]
+------------------------------------+
| PICK CUSTOMER (1/4) | 2G           | (24)
+------------------------------------+
| > @bob                             | (6)
|   @johaan_jis                      | (13)
+------------------------------------+
| 1/4 > [Use Customer ->]            | (23)
| Amount: 2 GRAM                     | (14)
+------------------------------------+
violations: none

=== ASK TILL CLARIFY (focus Speak Again) [VOICE_CHARGE / focus=again / rows=candidate:1002,candidate:1005,again,home]
+------------------------------------+
| PICK CUSTOMER (3/4) | 2G           | (24)
+------------------------------------+
| > [Speak Again]                    | (15)
|   [< Back Home]                    | (15)
+------------------------------------+
| 3/4 > [Speak Again]                | (19)
| Heard: charge sam two grams        | (27)
+------------------------------------+
violations: none

=== ASK TILL CLARIFY UNCLEAR (question, no candidates) [VOICE_CHARGE / focus=again / rows=again,home]
+------------------------------------+
| ASK TILL | CLARIFY                 | (18)
+------------------------------------+
| Do you want a charge or            | (23)
| today info?                        | (11)
+------------------------------------+
| 1/2 > [Speak Again]                | (19)
| Heard: ...someone something        | (27)
+------------------------------------+
violations: none

=== ASK TILL ERROR (seller-safe + Speak Again) [VOICE_CHARGE / focus=again / rows=again,new,home]
+------------------------------------+
| ! VOICE UNAVAILABLE                | (19)
+------------------------------------+
| Speech service unavailable         | (26)
| Speak again or use the hub         | (26)
+------------------------------------+
| 1/3 > [Speak Again]                | (19)
| Hub unchanged                      | (13)
+------------------------------------+
violations: none

=== ASK TILL SIM STARTING [VOICE_CHARGE / focus=cancel / rows=cancel,home]
+------------------------------------+
| SIM VOICE | STARTING...            | (23)
+------------------------------------+
| Simulated run (no mic)             | (22)
| Wait for LISTENING prompt          | (25)
+------------------------------------+
| 1/2 > [Cancel]                     | (14)
| Down: [< Back Home]                | (19)
+------------------------------------+
violations: none

=== ASK TILL SIM LISTENING [VOICE_CHARGE / focus=stop / rows=stop,cancel]
+------------------------------------+
| * SIM LISTENING | NO MIC           | (24)
+------------------------------------+
| How much did I make today?         | (26)
| Listening... tap to stop           | (24)
+------------------------------------+
| 1/2 > [Stop Listening]             | (22)
| Stops after 0.7s quiet             | (22)
+------------------------------------+
violations: none

=== ASK TILL SIM ANSWER [VOICE_CHARGE / focus=page:0 / rows=page:0,new,home]
+------------------------------------+
| TODAY                              | (5)
+------------------------------------+
| 3 sales                            | (7)
| 4.5 GRAM                           | (8)
+------------------------------------+
| 1/3 > [Answer (read only)]         | (26)
| Down: [Go to + New Charge]         | (26)
+------------------------------------+
violations: none
```

## 9. Deviations and decisions (U-1..)

| ID | Decision / deviation | Reason |
|---|---|---|
| U-1 | The route id stays `VOICE_CHARGE` (rendered "Ask Till"); no new `MerchantRoute`. The lens brands `ASK TILL` only with the `assistant` capability (READY, ANSWER, CLARIFY, LIST statuses); pre-assistant backends keep the exact M8/M8B texts. | Keeps every M7-M8B row id, navigation path and test stable; the plan (docs/67 §5) names the screen, not the id. |
| U-2 | Home row order changed unconditionally (Ask Till first), so Active Queue is 3/6. The one M7B closeout assertion on the row index was updated; the default focus rules are untouched. | docs/67 §5 BUILD 1 is unconditional; docs48 default focus preserved. |
| U-3 | The M8B voice rows on the five non-Home screens are removed and `VOICE_ENTRY_SCREENS` deleted; the `voice_navigate` frame handling is unchanged (targets still work from Ask Till runs). Existing m8b tests asserting those rows were rewritten to assert the new single-entry layout, not deleted. | docs/67 §5: "Ask Till is the single entry point." |
| U-4 | `startSimulatedVoice` (companion `?preview=1`) is reachable from Home and Ask Till only; the hub entry and its now-unreachable `Preparing draft: wait` guard were removed. | With the hub voice row gone the guard could never fire; refusal texts updated accordingly. |
| U-5 | The Answer shows the title in `status` and two lines per page in `primary`; `Down` pages lines 2/2 and then the item pages. All 4 lines render exactly as sent, across two pages, and the footer keeps the row cursor. A line over the 28-char lens budget (29..44 is legal on the wire) is never truncated: it renders `(see companion)` and records a budget violation. | The footer must keep the navigation cursor (M7B footer contract); putting `lines[2..3]` there would hide all navigation, and no budget-legal line fits a 28-char lens line without truncation. |
| U-6 | `assistant_clarify` carries no amount field (docs/67 §3.2), so the "stated amount" the client can keep is the amount Ask Till showed when the run started (the run's merge base). A spoken amount in the same utterance is not available to the client. | Contract gap to raise with the manager: add `amount_nano` to `assistant_clarify` if the spoken amount should survive into the pick. |
| U-7 | A result frame dropped by strict parsing leaves the run in PROCESSING until Cancel or disconnect (exactly one result frame ends a run, and a dropped frame never arrives). Safe — nothing is sent — but the seller must Cancel. | Strictness is binding (docs/67 §3.2); noted for the integration pass (a follow-up `error` frame from the backend would cover it). |
| U-8 | A malformed `voice.endpoint` (snapshot) or ACK `endpoint` is dropped as a field; the snapshot/ACK itself survives. | Dropping an authoritative snapshot (or the ACK, which would strand the run in STARTING) is worse than dropping one optional field. |
| U-9 | The Error state reuses the M8 `voiceErrorCopy` tags (`! VOICE UNAVAILABLE`, `! NO SPEECH`, ...), including the mic-format error from the capture worker. | Same failure modes as M8; keeps the M8/M8B error tests unchanged and the copy already seller-safe. |
| U-10 | The long press is a new `MerchantApp.handleAssistantLongPress()` (inert behind `ASSISTANT_LONG_PRESS_ENABLED = false`, blocked on the cards/celebration/guard screens). `sdk-bridge.ts` is outside this worker's file ownership, so mapping `LONG_PRESS_EVENT` to it is left to the integration pass; the existing M7B `handleLongPress` Back-accelerator is unchanged. | docs/67 §5 says the design is documented and disabled until the input event is verified on the simulator. |
| U-11 | Client capture counters are read defensively: `main.ts` looks for a plain numeric object under `clientCaptureStats` / `captureStats` on the flow state (and on `voice`); if absent it prints `not exposed by this build (expected: <CLIENT_CAPTURE_STAT_NAMES>)`. | The capture worker adds the counters to the store state in parallel; the field name must be reconciled at integration. |
| U-12 | `listen_start` assistant fields are added by wrapping the store's command sink in `MerchantApp` (`forwardStoreCommand`), not by editing `startVoiceListen`. | `startVoiceListen` and the capture path belong to the other worker (docs/67 §6); this keeps `flow-state.ts` edits limited to new frame handlers. |
| U-13 | Existing UI tests that asserted the removed M8B rows or the old Home order were updated (`m8-voice-charge`, `m8-voice-dump`, `m8b-voice-navigation`, `m7b-closeout` LOW-1 row index), and the shared `m8-helpers.ts` `listening` fixture gained an optional `endpoint` parameter. No assertion was weakened; each now asserts the exact M8C layout. | BUILD 1 changes the UI those tests pinned; the suite must pass and still prove the invariants. |

## 10. Verification (this branch, offline only)

- `npx vitest run`: **355 passed, 3 skipped** (the skipped ones are the localhost-backend integration suites gated by env vars). Baseline at `75bdb74` was 321 passed, 3 skipped; the 34 new tests are:
  - `tests/m8c-ask-till.test.ts` — **31 tests**: Home/entry, `listen_start` context, `assistant_reset`, strict parsing, Answer state (exact lines, item pages, stale drops, capture_stats), Clarification (UNKNOWN_CUSTOMER clear, pick -> hub, kept amount, Speak Again base, roster re-validation, stale drops), Ready/Listening silence lines, Error + guard screens, the inert long press, double-tap mic ordering, and the no-order-mutation safety walks.
  - `tests/m8c-ask-till-dump.test.ts` — **3 tests**: the 17-frame renderer dump above, an 80-case random budget/parity sweep, and the never-truncated over-budget line case.
  - `tests/m8c-helpers.ts` — fixtures (assistant snapshot, endpoint, answer/clarify/capture_stats frames), not a test file.
- `npx tsc --noEmit`: clean. `npx vite build`: clean.
- No network calls, no paid APIs, no backend changes, no push/merge/deploy.

**Not verified here (needs the integration pass):** the real backend's `assistant_answer`/`assistant_clarify` frames against this client, the capture worker's client counters (field name, U-11), the `LONG_PRESS_EVENT` bridge wiring (U-10), and the real simulator.
