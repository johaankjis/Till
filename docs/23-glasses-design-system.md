# Till — Glasses Design System

**Version:** 1.0 · Proposed · Simulator-first  
**Target:** Even G2, 576 × 288 px per lens  
**Baseline:** Milestone 4 (`feadd3922d6e73cd8e797c46cecae9437180185e`), or an explicitly approved descendant.  
**Concept:** A quiet, glanceable checkout terminal. One glance tells the seller what happened and what to do next.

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
| Content inset | 24 px | Left/right optical breathing room |
| Content width | 528 px | x = 24 to 552 |
| Top/status region | x24 y24 w528 h40 | State and environment indicator |
| Primary region | x24 y94 w528 h64 | Amount, outcome or prominent action |
| Footer region | x24 y194 w528 h60 | Context or next action |
| Bottom clearance | 34 px | Keeps instructions away from edge |
| Optional outline | 1 px, low-emphasis | Only where validated; no decorative frame around entire canvas |

Use three text regions as the first implementation target. Each contains one short line in its normal state, with explicit layout variants for long amounts or names. Keep native text left aligned unless the installed SDK proves alignment support. Do not simulate bigger font sizes in browser CSS and claim the native lens matches. Never render full wallet addresses.

**Monochrome palette:** author preview assets in white/gray on black; optics present green light. Use bright text for essentials and dimmer strokes or text only where verified. Black is absence of light, not an opaque privacy panel. Never rely on red versus green to communicate a warning. Preview green is illustrative, not a calibrated hardware color.

## 3. Visual storyboard

Each table is a wireframe of the three regions from top to bottom (not a screenshot). The coordinate mapping in §2 is normative for the first prototype. Bracketed labels in this document describe positions; do not render them. Examples assume a 0.5 GRAM request to @alex.

### IDLE — Ready to charge

| Till · MOCK |
|:---|
| **Tap to charge** |
| Today: 2 sales · 1 GRAM |

Keep branding modest. The daily total is authoritative, not calculated from stale client history. In live testnet replace `MOCK` with `TESTNET`; unknown mode must not be presented as live.

### LISTENING — Voice capture

| ● Listening · MOCK |
|:---|
| **“half a gram to Alex…”** |
| Tap to stop |

Show the latest readable partial transcript (bounded, sanitized). If using the explicit text simulation, label it `Sim voice · MOCK`; never show a microphone-active indicator when no microphone is capturing. On stop, use `Processing…` until final transcript and proposal arrive.

### CONFIRM — The decisive moment

| Confirm · MOCK |
|:---|
| **0.5 GRAM → @alex** |
| Tap to send |

No order or payment request exists until explicit confirmation. The full exact amount must be visible, never rounded or ellipsized. If amount plus username cannot fit, use a documented alternate layout with the amount and customer on separate lines and mode/action in the footer. If the complete customer identity cannot be rendered unambiguously, ask for correction in companion instead of silently shortening identity on a confirmable screen.

### WAITING — Invoice issued

| Waiting · MOCK |
|:---|
| **0.5 GRAM · @alex** |
| 09:49 left · …BX8YZ6 |

Compute countdown from backend expiry and server time; clamp at zero and never extend the order locally. Full order code remains in the backend/companion. If multiple open orders exist, show count where room permits or via a separate navigation view; retain selected order identity, not list index. Never present an expired invoice as payable.

### PROBLEM — Underpaid

| Payment short · MOCK |
|:---|
| **0.2 GRAM remaining** |
| @alex · 0.3 / 0.5 paid |

The critical number is the remaining amount. If the backend has not confirmed that the remainder request was sent, do not claim it was. Keep the order payable only while authoritative status permits. Prefer this view when the selected order is underpaid, including after reconnect. If this competes with another active problem, make selection deterministic and preserve the user's ability to navigate.

### PAID — Settlement confirmation

| ✓ PAID · MOCK |
|:---|
| **0.5 GRAM · @alex** |
| Sale complete |

Use the checkmark only after authoritative settlement; ASCII `PAID` is the fallback. Display for the documented four-second interval, then return to the relevant active order or IDLE. Overpayment variant: footer `Extra 0.1 GRAM` (exact, not rounded). Never double-count receipts or replay confirmation indefinitely after reconnect.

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
| Start listening | Immediate visible `Listening` status | Static text first; optional slow pulse only if proven safe and not mistaken for live audio |
| Partial transcript | Replace only the changing text | Coalesce updates (initial target ≤2/s), no animation or full-page redraw per token |
| Countdown | Update changed whole seconds only | At most 1/s while active; omit progress bar until validated |
| Underpayment | Replace WAITING with clear shortage message | Immediate text update, no flashing; optional static progress indicator if proven |
| Settlement | One-step checkmark reveal, then stable PAID for 4s | Single state update; no mandatory image sequence or animation |
| Reconnect | OFFLINE → authoritative snapshot | Restore state without replaying stale success animations |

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

**Milestone 5A: Lens polish.** Codex manager verifies a clean approved base (M4 SHA above or approved descendant after review fixes), maps owned paths and reconciles this spec with the current repository. Do not modify the exact SHA being reviewed by Fable. Verify actual Antigravity provider and `gemini-4-neon` model and launch one editing worker in a distinct worktree bound to the verified base. Worker owns `g2-app/` renderer, view-model, visual tests and preview; manager owns documentation reconciliation and integration. Implement static three-region screens first; add only validated optional effects. No backend edits, new SDK assumptions, credential access, Fable calls, pushes, merges into main or deployment. If underlying behavior needs modification, stop and report it.

Manager integrates accepted worker SHA on a separate milestone branch, runs regression/build/package checks on exact integration SHA, and gives Johaan Mac sync and visual smoke-test instructions. Native visual verification is pending until the Mac run; mocked tests are not native evidence. Return actual provider/model, thread link, worker worktree/branch/SHA, integration SHA, test results and remaining gates.
