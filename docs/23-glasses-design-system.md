# Till — Glasses Design System

**Version:** 1.1 · M5B implementation candidate · Simulator-first  
**Target:** Even G2, 576 × 288 px per lens  
**Baseline:** Milestone 5A (`487cadc5eb5224b0d1b80e5342d0c6c1281bca48`). M5A v1.0 remains in Git history; this v1.1 updates presentation only.  
**Concept:** A quiet, glanceable checkout terminal. One glance tells the seller what happened and what to do next.

M5B input: Johaan reports successful Mac native rendering of IDLE, CONFIRM, WAITING, UNDERPAID and OFFLINE, and successful PAID settlement. The layout is readable but too spread out and visually uniform. These are operator-reported M5A results, not validation of the new v1.1 coordinates, styles or effects. Physical G2 and native microphone remain unverified.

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

Use three text regions as the implementation target. Each contains one short line in its normal state, with explicit layout variants for long amounts or names. Keep native text left aligned unless the installed SDK proves alignment support. Do not simulate bigger font sizes in browser CSS and claim the native lens matches. Never render full wallet addresses.

**Monochrome palette:** author preview assets in white/gray on black; optics present green light. Use bright text for essentials and dimmer strokes or text only where verified. Black is absence of light, not an opaque privacy panel. Never rely on red versus green to communicate a warning. Preview green is illustrative, not a calibrated hardware color.

### Installed SDK validation and runtime boundary

The pinned declarations document `textColor` brightness **0..4**, with device default4; use status/footer2 and primary4. `TextContainerUpgrade` includes `textColor`; no font-size, alignment or line-height field is present. Container validation accepts the chosen borderWidth1/borderColor5/borderRadius8/padding8 values. SDK field/serialization validation is source/mock evidence, not native visual validation. Do not interpret a generic numeric validator's wider accepted range as permission to exceed the documented text brightness range.

`enableNativeStyles` defaults true for the candidate, so static hierarchy/card are attempted; its false option selects plain borders/default brightness at startup. Requested styles in the companion mirror and last-success styles in the SDK preview are labelled separately. The SDK preview applies card appearance on actual accepted mock-host create/rebuild callbacks, rather than waiting for the next financial state event. No arbitrary native font scaling is used.

## 3. Visual storyboard

Each table is a wireframe of the three regions from top to bottom (not a screenshot). The compact v1.1 coordinate mapping in §2 is the implementation target; native acceptance remains pending. Bracketed labels in this document describe positions; do not render them. Examples assume a 0.5 GRAM request to @alex.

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

### Motion: subtle, bounded, optional

| Event | Proposed behavior | Native-safe implementation / fallback |
|---|---|---|
| Start listening | Static listening mark and explicit live/sim label | No pulse/flashing/continuous timer in this release |
| Partial transcript | Replace only the changing text | Coalesce updates (initial target ≤2/s), no animation or full-page redraw per token |
| Countdown | Update changed whole seconds and changed 8-cell bucket only | At most 1/s; text-only bar in available space; static countdown fallback |
| Underpayment | Immediate exact shortage + optional text progress bucket | No animation or extra tick; update only on authoritative received amount change |
| Settlement | Immediate authoritative PAID/icon/amount; optional one-step accent reveal after 150ms | Off by default pending native validation; at most one additional text update, never hide/delay PAID or extend 4s |
| Reconnect | OFFLINE → authoritative snapshot | Restore state without replaying stale success animations |

Any optional 150ms accent reveal belongs to the shared presentation model, is non-financial and disabled by default (`enablePaidAccentReveal=false`). The application entrypoint does not enable it. Constructor `reducedMotion=true` forces static output even if explicitly enabled. At t=0, `[OK] PAID`, exact amount/customer and `Sale complete`/exact extra are already visible; at t=150ms one optional footer-only `[OK]` accent appears (wrapping to two lines if needed). Cancel it on superseding state, disconnect, exit/disposal and reconnect hydration; reduced-motion selects the stable final state. Do not replay it for an already-paid snapshot. The four-second acknowledgement ends at t=4000ms from settlement observation, never t=4150ms. No delayed confirmation or settlement. A native style rebuild or effect must preserve latest-state-wins, last-success bookkeeping and the delivered-proposal confirmation guard from M5A.

Do not use 60fps animation, scrolling marquees, full-screen flashes, CSS transforms on the lens, or repeated heavy image uploads. No motion is required for correctness. If an optional effect flickers, delays input, consumes excessive bridge calls, or is unsupported, ship the static variant. In browser preview, honor reduced-motion preference and identify any preview-only styling.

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

**Milestone 5B: Visual polish and bounded optional motion.** Codex manages design/docs/integration; one `antigravity / gemini-4-argon` worker owns `g2-app/` and frontend tests in a T3-created isolated worktree from a committed handoff descended from clean M5A SHA above. No backend/contracts/dependency/manifest changes without explicit approval; no Fable/substitution/additional agents/push/main merge/deploy/credentials/paid APIs/system installs. Read [M5A results](25-milestone-5a-results.md) and the M5B ownership handoff before editing.

Implement static compact layout, native-supported hierarchy/card and shared-model text progress first. Preserve all M5A race fixes, exact financial data and existing payment/voice/input behavior. No unverified gesture or microphone activation. Build only SDK-declared/validated effects with deterministic static fallbacks; all new native visuals remain pending Mac smoke tests. If validation cannot justify an effect, ship the static variant and report the limitation. Return actual provider/model, thread/worktree/base/source commit, tests, capability evidence and pending native checks. Manager integrates accepted changes, reconciles exact final styles/timings/fallbacks and runs final-SHA regressions/typecheck/build/package.

Final M5B implementation and validation are recorded in [Milestone 5B results](27-milestone-5b-results.md). All new native styling/progress/reveal checks remain pending the Mac run; M5A operator success does not establish M5B acceptance.
