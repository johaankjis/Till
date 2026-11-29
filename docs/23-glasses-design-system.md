# Till — Glasses Design System

**Version:** 1.2 · M5C native-first presentation/motion candidate
**Target:** Even G2, 576 × 288 px per lens  
**Baseline:** Milestone 5B (`088ad4f949cec75b798d70965712114ebd59f93d`). Earlier v1.0/v1.1 remain in Git history; v1.2 changes presentation only.
**Concept:** A quiet, glanceable checkout terminal. One glance tells the seller what happened and what to do next.

M5B input: Johaan reports successful Mac native rendering of IDLE, CONFIRM, WAITING, UNDERPAID and OFFLINE, and successful PAID settlement. The layout is readable but too spread out and visually uniform. These are operator-reported M5A results, not validation of the new v1.1 coordinates, styles or effects. Physical G2 and native microphone remain unverified.

M5C treats the native Even Hub simulator as the visual authority. Prior operator M5A results remain the only supplied native evidence; no measured M5B font/brightness/card/motion calibration or new captures are available in this workspace. Browser/native parity is a validation target, not a fact inferred from mocked tests.

## 1. Design principles

1. Design for an optical heads-up display, not a phone dashboard. Leave generous empty space.
2. One dominant message and one obvious next action. Avoid decorative chrome, navigation bars, and dense cards.
3. Payment state comes exclusively from the authenticated backend. The UI never invents settlement or estimates an amount.
4. Preserve native double-tap exit. A tap initiates or confirms an action only in the appropriate state.
5. Clearly distinguish mock payments, live testnet, offline data, and explicitly simulated speech. Never suggest mainnet or real-money readiness.
6. Use the firmware's available text rendering; hierarchy comes from placement, whitespace, and selective framing, not assumed custom fonts or arbitrary CSS.

## 2. Layout tokens

Coordinate origin is the upper-left. All values below are **proposed native container bounds** in logical display pixels; confirm rendering with the installed SDK 0.0.16 before adopting them. Do not upscale coordinates to match a macOS window screenshot.

| Token | Value | Purpose |
|---|---:|---|
| Canvas | 576 × 288 | Native logical dimensions |
| Outer component inset | 24 px | Left/right optical breathing room |
| Shared text alignment | x32 | Card text uses 8px inner padding; header/footer start at x32 |
| Content width | 528 px | x = 24 to 552 |
| Top/status region | x32 y20 w512 h36 | Modest brand/state + mode; no padding |
| Primary region | x24 y68 w528 h88 | Dominant action/amount; constant 8px inner padding; max 2 lines |
| Footer region | x32 y168 w512 h76 | Secondary context/action/progress; no padding; max 2 lines |
| Vertical component gaps | 12 px | Header ends y56; primary ends y156; footer begins y168 |
| Bottom clearance | 44 px | Footer ends y244; canvas ends y288 |
| CONFIRM card outline | 1 px; proposed native borderColor 5; radius 8 | SDK-declared candidate, verify wire validation/ranges; no full-canvas frame |
| Text brightness | Primary 4, header/footer 2 (range 0..4) | SDK-declared creation/rebuild textColor; fallback omits it, default brightness |

Use the three stable text regions/IDs from M5A, with primary ID2 as the sole input capture. CONFIRM applies the primary outline; plain states omit its border, retaining the same padding/alignment. Border changes require a serialized page rebuild on CONFIRM entry/exit. Installed SDK 0.0.16 exposes borders/padding on create/rebuild and textColor on create/rebuild **and** textContainerUpgrade. Startup rejection retries once with borderWidth0 and textColor omitted. Rebuild rejection/unavailability latches content-only fallback, omits textColor from future content updates and suppresses further rebuild attempts; it cannot prove an already drawn border/brightness was removed. Preserve last-success style telemetry and keep exact content current; relaunch with controller option enableNativeStyles=false if a fully plain startup is needed. Never loop rebuilds. Use the same complete view model/styles for native and browser mirror. No SDK font-size/alignment API is assumed.

Use three text regions as the implementation target. Each contains one short line in its normal state, with explicit layout variants for long amounts or names. Keep native text left aligned unless the installed SDK proves alignment support. Remove browser-only hero font sizes, bold primary weight, card fills, dashed guides and artificial lens chrome. Browser lens regions must use the same geometry/padding/style data as the native model, a uniform normal text treatment and one calibrated scale. Until actual native font metrics are measured, label the mirror approximate and expose its calibration limitation; do not claim pixel parity. Do not simulate bigger font sizes in browser CSS and claim the native lens matches. Never render full wallet addresses.

**Monochrome palette:** author preview assets in white/gray on black; optics present green light. Use bright text for essentials and dimmer strokes or text only where verified. Black is absence of light, not an opaque privacy panel. Never rely on red versus green to communicate a warning. Use a neutral monochrome browser lens by default. Any green optics illustration must be explicitly separate from parity mode. Brightness mapping in browser CSS is a labelled proxy unless measured against the native simulator.

### Installed SDK validation and runtime boundary

The pinned declarations document `textColor` brightness **0..4**, with device default4; use status/footer2 and primary4. `TextContainerUpgrade` includes `textColor`; no font-size, alignment or line-height field is present. Container validation accepts the chosen borderWidth1/borderColor5/borderRadius8/padding8 values. SDK field/serialization validation is source/mock evidence, not native visual validation. Do not interpret a generic numeric validator's wider accepted range as permission to exceed the documented text brightness range.

`enableNativeStyles` defaults true for the candidate, so static hierarchy/card are attempted; its false option selects plain borders/default brightness at startup. Requested styles in the companion mirror and last-success styles in the SDK preview are labelled separately. The SDK preview applies card appearance on actual accepted mock-host create/rebuild callbacks, rather than waiting for the next financial state event. No arbitrary native font scaling is used.

## 3. Visual storyboard

Each table is a wireframe of the three regions from top to bottom (not a screenshot). The compact v1.2 coordinate mapping in §2 is the implementation target; native acceptance remains pending. Bracketed labels in this document describe positions; do not render them. Examples assume a 0.5 GRAM request to @alex.

### IDLE — Ready to charge

| [TILL] · MOCK |
|:---|
| **Tap to charge** |
| Today: 2 sales · 1 GRAM |

Give Till a compact terminal wordmark, e.g. `[TILL]`, with mode visible; emphasize the action through native primary brightness/placement, not invented larger fonts. Keep branding minimal. The daily total is authoritative, not calculated from stale client history. In live testnet replace `MOCK` with `TESTNET`; unknown mode must not be presented as live.

### LISTENING — Voice capture

| ● Listening · MOCK |
|:---|
| **“half a gram to Alex…”** |
| Tap to stop |

Use a static lightweight listening mark; live mic activity requires actual native capture, whereas simulated speech explicitly says `Sim voice` without a mic-active claim. Show the latest readable partial transcript (bounded, sanitized). If using the explicit text simulation, label it `Sim voice · MOCK`; never show a microphone-active indicator when no microphone is capturing. On stop, use `Processing…` until final transcript and proposal arrive.

### CONFIRM — The decisive moment

| Confirm · MOCK |
|:---|
| **0.5 GRAM → @alex** |
| Tap to send |

Frame the exact amount/customer in the subtle outlined primary card; keep the deliberate `Tap to send` action outside the card in the footer. Do not substitute a CSS-only card for native rendering. No order or payment request exists until explicit confirmation. The full exact amount must be visible, never rounded or ellipsized. If amount plus username cannot fit, use a documented alternate layout with the amount and customer on separate lines and mode/action in the footer. If the complete customer identity cannot be rendered unambiguously, ask for correction in companion instead of silently shortening identity on a confirmable screen.

### WAITING — Invoice issued

| Waiting · MOCK |
|:---|
| **0.5 GRAM · @alex** |
| 09:49 left · …BX8YZ6 |

A lightweight text countdown bar (8 cells, e.g. `[######--]`) may share footer space when exact identity/countdown still fit. Derive its bucket only from backend created_at/expires_at and server-adjusted time; omit it if timestamps are invalid or the text needs space. No independent timer or page/image redraw per tick. Compute countdown from backend expiry and server time; clamp at zero and never extend the order locally. Full order code remains in the backend/companion. If multiple open orders exist, show count where room permits or via a separate navigation view; retain selected order identity, not list index. Never present an expired invoice as payable.

### PROBLEM — Underpaid

| Payment short · MOCK |
|:---|
| **0.2 GRAM remaining** |
| @alex · 0.3 / 0.5 paid |

The critical number is the remaining amount. An optional 8-cell paid-progress bar derives floor(received_nano*8/requested_nano), clamped to 0..8, with integer/BigInt arithmetic. It is decorative: never replace exact remaining/paid/requested values or imply settlement. Omit it when critical content uses the line budget. If the backend has not confirmed that the remainder request was sent, do not claim it was. Keep the order payable only while authoritative status permits. Prefer this view when the selected order is underpaid, including after reconnect. If this competes with another active problem, make selection deterministic and preserve the user's ability to navigate.

### PAID — Settlement confirmation

| [OK] PAID · MOCK |
|:---|
| **0.5 GRAM · @alex** |
| Sale complete |

Use a prominent ASCII success stamp such as `[OK] PAID` as the default icon treatment. Optional Unicode checkmark/image support needs explicit installed-SDK/glyph validation; never assume it. Use the checkmark only after authoritative settlement; ASCII `PAID` is the fallback. Display for the documented four-second interval, then return to the relevant active order or IDLE. Overpayment variant: footer `Extra 0.1 GRAM` (exact, not rounded). Never double-count receipts or replay confirmation indefinitely after reconnect.

### PROBLEM — Late / unmatched / expired

| Attention · MOCK |
|:---|
| **Late payment** |
| …BX8YZ6 · Check phone |

Use `Unmatched payment`, `Order expired`, or `Order cancelled` as appropriate. Do not imply a refund, reversal, or automatic late allocation. Distinguish a terminal order from an unmatched transfer in companion details.

### OFFLINE — No authoritative connection

| Till · OFFLINE |
|:---|
| **Connection lost** |
| Reconnecting… |

Do not show a stale PAID as a new event. Disable charge confirmation and payment actions until authenticated state is restored. If unpaired, use `Pair in companion` and `Waiting for session` instead. Never show pairing codes or session tokens on the lens.

## 4. Interaction and motion specification

| State | Single tap | Swipe / ring up-down | Double tap |
|---|---|---|---|
| IDLE | Prepare charge or start enabled voice mode | Only validated navigation | Native exit |
| LISTENING | Stop capture | No implicit confirmation | Native exit; clean up voice work |
| CONFIRM | Confirm the current valid draft | Cycle validated alternatives only if supported | Native exit; discard draft |
| WAITING / underpaid | No accidental new charge or cancellation; preserve current documented behavior | Select other open orders/problems when supported | Native exit |
| PAID | Dismiss acknowledgement if existing contract supports it | No financial action | Native exit |
| OFFLINE / unpaired | No financial action | None | Native exit |

The contextual action menu (today's total, cancel, back) is a separate gated feature. The new design must not bind an unverified gesture or hijack system exit; implement only after checking the actual installed SDK, simulator events, current docs and any required hardware validation. Cancel always needs an explicit order target and confirmation.

### Motion v1.2: finite, interruptible and subordinate to state

Expose an explicit **Animations on/off** companion setting that also applies to native rendering. Default off pending Mac validation. The setting is presentation-only, never sent as a financial command. Respect the OS reduced-motion preference: it selects the complete static final frame regardless of the stored setting. Switching off mid-transition cancels remaining frames and renders the current authoritative static view. No recording/mic/provider gate changes.

The following is the implemented sequence contract; exact frame text and validation evidence follow below and in the M5C report. Geometry remains the compact §2 layout unless a source-validated icon needs a documented non-overlapping variant; exact financial content takes priority. Financial status, amount/customer, mode and action are visible at t=0. Decorative frames do not extend timers or enable/disable a charge.

| Transition | Authoritative frame t=0 | Optional finite sequence | Static fallback |
|---|---|---|---|
| IDLE → CONFIRM | Full exact proposal and deliberate action immediately; native card created once if supported | One content accent at150–200ms; never rebuild the full page per frame | Complete outlined/plain proposal |
| IDLE → LISTENING | Starting/Listening or Sim voice, with honest source label | At most two small indicator frames at150/300ms, then stable; no continuous pulse | Static listening/source label |
| CONFIRM → WAITING | Only after backend order creation, immediate WAITING/countdown/full-identity reference | One180ms acknowledgement accent, preserving countdown and without claiming Telegram delivery | Complete WAITING view |
| WAITING | Exact backend-time countdown and optional8-cell bucket | Existing whole-second changed-content updates only, <=1Hz; no extra timer | Exact countdown/ref only |
| UNDERPAID | New exact remaining/paid/requested values immediately | Immediate decorative bucket change from the same authoritative received amount; optional one150ms accent if space permits | Exact shortage/identity without indicator |
| WAITING → PAID | Immediate unmistakable PAID/success stamp and exact amount/customer/extra | Priority sequence: at most two small check/accent frames at150/300ms, then stable until t=4000ms | `[OK] PAID` + complete exact details |
| PAID → IDLE/active order | At the existing4-second endpoint, immediately restore current authoritative target | At most one150ms settling accent on the target; no lingering PAID | Complete target view immediately |

Use installed SDK0.0.16 `textContainerUpgrade` for supported content/brightness changes and `rebuildPageContainer` only for actual layout/style changes. Evaluate `ImageContainerProperty`/`updateImageRawData`, but declarations accepting bytes are not proof of an encoding. A real checkmark graphic is allowed only with verified publisher format/size/return semantics, a small documented payload/call budget and no critical-text overlap. Unknown/rejected/slow image effects choose static ASCII; do not invent raw pixel/PNG semantics or add an image dependency. No animation may delay the first financial frame while waiting for image preparation/upload.

Finite transition budget: <=300ms nominal duration, <=2 additional decorative SDK updates after t=0 per transition, no continuous loops, high-frequency animation, flashes, marquee, repeated large image upload or browser CSS transforms pretending to be native motion. Several changed text regions in the initial authoritative frame are financial content, not licence for repeated full-page redraws. Default fallback uses no decorative frames. Record actual bridge-call/frame sizes and timing, not only nominal timer durations.

One transition generation owns its pending timers/frames. Authoritative replacement, new draft/order identity, disconnect, exit/dispose or a newer transition cancels obsolete frames immediately. After an in-flight SDK call returns, converge to newest state; never enqueue the remainder of an old animation. SDK-issued requests cannot be assumed cancellable. Reconnect hydration is static, including already-paid orders. Delayed/rejected/missing optional transports cannot create a fake success or suppress required content.

Preserve M5A/M5B last-success bookkeeping, no-op-drain liveness, cadence, capture count, exit halt and confirmation safety. **Decorative readiness is not financial readiness:** once the exact current proposal/action/layout is delivered, a pending accent must not block a confirmation tap. Conversely, motion may not let a different/undelivered proposal be confirmed. Separate the proposal delivery identity from changing decorative phase and test both cases. Four-second PAID acknowledgement starts at observation of backend settlement and is never extended by animation.


### Implemented v1.2 frame values and controls

The compact coordinates and SDK fields in §2 are unchanged from v1.1. No new native font or image mechanism is claimed. Companion and SDK preview use uniform normal monospace typography, `clamp(11px, 2.4vw, 14px)` and line-height1.28; this is an uncalibrated responsive browser proxy, not a measured LVGL font. Palette is black/white/gray; no hero weight/size, green card fill, shadow or dashed guides. Requested companion styles and accepted mock-host styles are distinguished. A 26-character normal-line budget is a layout heuristic; complete 32-character usernames use explicit stacked variants and still require native fit verification.

| Transition | Implemented optional frames after complete t=0 view |
|---|---|
| CONFIRM entry | At150ms prefix action with `> ` if it fits; no new rebuild |
| LISTENING entry | At150/300ms append `[.]` / `[..]` to `Wait for ready` or `Tap to stop`; honest Sim voice/actual capture labels remain. A listening ACK changes the prompt; first transcript/processing/stop cancels the marks |
| Order created → WAITING | At180ms status `Waiting [+] | MODE` (short multi-order variant if it fits), no delivery claim |
| WAITING tick | Existing changed-content countdown/8-cell bucket, <=1Hz; no decorative timer |
| Underpaid update | At150ms prefix shortage status with `! ` if it fits; exact balance and integer paid bucket change immediately |
| PAID | Immediate `[OK] PAID | MODE`, exact details and `Sale complete`; at150ms footer `[+] Sale complete`, at300ms `[OK] Sale complete`. Exact `Extra ... GRAM` replaces Sale complete for overpayments; a second line is used when needed |
| Four-second return | Target IDLE/WAITING immediately at4000ms; at4150ms prefix its action/status with `> ` if it fits |

Default Animations is OFF. The companion checkbox is available on both normal native-companion `/` and browser `?preview=1`. Preference is stored locally under `till.g2.animations.v1::<normalized API base>` and never sent to the backend. OS reduced-motion overrides ON, including changes during a sequence. OFF/reduced-motion presents the complete static current view, with zero remaining decorative timers; turning ON does not replay earlier settlement. Legacy M5B programmatic PAID-only options remain compatible, but the application uses the single explicit M5C setting.

The scheduler owns one generation and at most two decorative timers. New state/draft, authoritative settlement, user navigation, disconnect/hydration, exit/dispose or motion controls supersede pending decoration. The serialized renderer discards remaining old work after an in-flight bridge request returns, preserving last-success bookkeeping. A delivered financial `confirmDeliveryIdentity` is independent of accent phase: pending decoration cannot prevent an already-delivered valid proposal being confirmed; a new undelivered proposal remains blocked.

Telemetry reports upgrade count, last/max serialized upgrade payload bytes and total attempted create/rebuild/upgrade bytes. Deterministic mock tests assert <=2 decorative calls after t=0, <=500 serialized bytes per tested text upgrade, and <=2500 total bytes for tested transitions. These are tested scenarios and nominal scheduling times, not universal runtime guarantees or measured Bluetooth latency. Delayed transport coalesces frames rather than guaranteeing all accents arrive on schedule.

`ImageRawDataUpdate` accepts arrays/strings/buffers, but pinned SDK types/serializer/README do not define a usable pixel encoding/stride/header. No raster checkmark is shipped. ASCII `[OK] PAID` plus bounded text accents is the supported success treatment. Native font/brightness/border visibility and actual150–300ms delivery remain Mac acceptance gates; physical BLE remains unmeasured.

## 5. Engineering contract

- Separate pure state-to-view-model formatting from transport-specific rendering; browser mirror and native renderer consume the same model.
- Keep a stable container layout and IDs. Exactly one supported input-capture container; retain verified event handling. Prefer content-only updates for status changes; rebuild only for genuine layout changes where required.
- Check the installed SDK types and existing implementation before using any new fields, text or image APIs. Latest web docs may describe a newer release than the locked project version.
- Keep the renderer serialized or latest-state-wins, avoid out-of-order async updates, and cancel timers on exit, disconnect or state replacement. Do not block input while a decorative effect finishes.
- Format nano values with exact integer arithmetic. Do not introduce float-based display calculations. Unicode icons and separators must have readable ASCII alternatives (`PAID`, `!`, `*`, `|`, `->`). Test actual glyphs and clipping.
- Companion remains the detailed operator surface: full order codes, exact ledger data, pairing, provider readiness and explicitly mock-only controls. Keep these out of the lens.
- Investigate the observed transient discrepancy during the partial-payment manual test (browser showed shortage while native lens still showed WAITING). Determine whether it was merely timing or a renderer/state synchronization defect; verify the native shortage view in the next Mac run. Do not report it as a confirmed defect without evidence.
- Preserve existing microphone gates, mock/live separation, session semantics, payment confirmation and all backend contracts. No backend feature expansion in this design milestone.

## 6. Acceptance checklist

| Check | Required evidence |
|---|---|
| Layout | Native simulator captures of IDLE, CONFIRM, WAITING, PROBLEM, PAID, OFFLINE; no overlap or clipped critical content |
| Numeric layout | Max permitted amount, smallest nonzero supported amount, long username, extra payment and plural totals |
| Inputs | Native simulator tap prepares and separately confirms; root double-tap invokes system exit; no accidental send |
| Mock flow | Exact 0.5 payment and 0.3 + 0.2 top-up; correct total and mock receipt |
| Synchronization | Native simulator reflects underpayment and settlement from separate browser preview; reconnect restores authoritative selection |
| Safety | Mode markers visible, no stale success, no real funds or credentials required |
| Performance | Record visible simulator update timing and bridge call counts; no rapid redraw or input lag |
| Tests | Existing frontend/backend regression suites, typecheck, production build and Even package generation pass |

Manual test environment already verified by Johaan: macOS, Node 22.23.4, native Even Hub simulator with SDK 0.0.16, local backend on 127.0.0.1:8000 and frontend on port 5173. The earlier native rendering, pairing, taps and exact simulated settlement succeeded. Browser evidence confirms partial/top-up and daily totals. Physical G2 and native microphone remain unverified. Redact pairing codes, tokens and private information in captures.

## 7. Sources and validation boundary

- [Even Hub architecture](https://hub.evenrealities.com/docs/getting-started/architecture) — canvas, optical characteristics and hardware inputs.
- [Even Hub video guides](https://hub.evenrealities.com/docs/learn/videos) — display containers, page updates, input capture and firmware typography.
- [Contextual menu](https://hub.evenrealities.com/docs/build/contextual-menu) — system-owned menu and declared app items; verify installed SDK support before use.
- Read Till's `docs/07-glasses-ui.md`, `docs/08-api-reference.md`, integration and milestone reports, and installed SDK before implementation. This design is a proposed presentation layer; report conflicts before changing approved behavior.

## 8. T3 implementation handoff

**Milestone5C: Native visual parity and premium bounded motion.** Codex owns design/docs/review/integration. One `antigravity / gemini-4-argon` editing worker owns `g2-app/` and frontend tests in a T3-created isolated worktree from a committed handoff descended from the exact user M5B base. Read the [M5B report](27-milestone-5b-results.md) and M5C ownership handoff. No backend/contracts/dependency/manifest changes, Fable, substitution, extra worker, push, main merge, deployment, credentials, paid API calls or system installation.

Native simulator captures/measurements are visual authority. This headless host has known browser/native library blockers; do not install around them or invent native-verified metrics. Remove misleading browser styling now; document unknown calibration and new Mac native acceptance gates. Implement finite supported transitions with explicit user switch and complete static fallback, prioritizing PAID. If an image/typography mechanism cannot be source-verified, defer it and explain the SDK limitation. Manager reconciles final coordinates, frames/timing/budgets/fallbacks, integrates accepted changes, runs exact-SHA regression/typecheck/build/package, and supplies Mac validation instructions. Return actual provider/model, thread/worktree/base/source commit, evidence and pending checks.
