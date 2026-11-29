# 7. Glasses UI contract

Design target: monochrome 576 × 288 per eye; verify SDK/display limits and actual glyph support. M5A/M5B/M5C use three text regions, normally one short line each, with explicit multiline variants for exact amounts/identities. About 28 characters is a normal-line target, not proof of native fit. ASCII is the default; verify long variants on the simulator.

Milestone 2 implements IDLE, CONFIRM, WAITING, PAID, PROBLEM and OFFLINE with ASCII-safe display references and SDK/mock tests. M3 adds LISTENING, partial transcripts and processing/preview while retaining hardcoded 0.5-GRAM mode by default. Explicit browser voice simulation is implemented; physical capture remains gated. The menu design below remains future gated work. Browser `?preview=1` explicitly simulates SDK transport and is not native simulator/device evidence. Native root double-tap exit is preserved; long-press/menu input bindings are ignored until validation.

M5B implements [design v1.1](23-glasses-design-system.md) with compact status `(32,20,512,36)`, primary `(24,68,528,88)` with padding8 and footer `(32,168,512,76)`. Primary is the sole input-capture container; text alignment targets x32 and inter-region gaps are 12 px. Native brightness 2/4 and a CONFIRM outline use declared SDK fields; progress is lightweight text. Optional 150 ms PAID accent remains off by default. [M5B results](27-milestone-5b-results.md) record exact styles/fallbacks and pending new native checks. Johaan reports successful M5A native layouts/settlement; historical synchronization/regression details remain in [M5A results](25-milestone-5a-results.md). Earlier screen sketches below are conceptual; the design system governs current region placement and wording.


M5C keeps that geometry and updates [design v1.2](23-glasses-design-system.md): shared financial/decorative view model, uniform neutral browser typography labelled uncalibrated, explicit local Animations switch (default OFF), OS reduced-motion override, and finite150–300ms text accents. PAID is immediate and still ends at4s. Decorative frames never gate an already-delivered proposal. Native typography, borders, brightness and timing remain pending; see [M5C results and Mac checklist](29-milestone-5c-results.md).

## Screens (0.5 GRAM example)

```text
IDLE                     LISTENING
Till · Sam's Coffee      Listening...
Tap to charge            "half a gram to at al..."
Today: 1 sale · 0.5 GRAM

CONFIRM                  WAITING
0.5 GRAM → @alex          Waiting · 0.5 GRAM
Tap: send                @alex · …2M6R8X
Swipe: next name         9:41 left · +1 more

PAID                     PROBLEM
PAID · …2M6R8X           Payment short | MOCK
0.5 GRAM · @alex          0.2 GRAM remaining
                         @alex | 0.3 / 0.5 paid
```

Full example code is `TILL-7F3K9Q2M6R8X`. Show only its shortened display reference on the lens; preserve the full code internally and in every command. Extend suffixes on collisions as specified in [payment flow](05-payment-flow.md); a display reference is never an identifier. Wrap exceptional full-code display rather than truncate ambiguously.

`PAID` celebration lasts four seconds, then returns to idle with completed-sales totals. Only show it for a newly observed paid transition during this connection; reconnect snapshots restore state without replaying old celebrations. Keep overpayment as a separate short line/problem view when needed; it never inflates sales totals. Terminal partial funds and unallocated late transfers remain problems, with no “match by voice” action.

## Inputs and selection

**Approved input revision:** root double-tap is reserved for `bridge.shutDownPageContainer(1)` (the system exit confirmation); never repurpose it as payment cancellation, totals or a standalone draft-discard gesture; exit cleanup still discards transient drafts. The action-menu design below replaces those secondary gestures. Hardware validation is required before implementation. The directly fetched [QA guideline](https://hub.evenrealities.com/docs/ship/app-submission) confirms the root exit requirement (retrieved 2026-11-22; page updated 2026-10-09).

| Input | IDLE | LISTENING | CONFIRM | WAITING | PROBLEM |
|---|---|---|---|---|---|
| Tap | start listening | stop/parse | confirm draft ID | start listening with selected code | dismiss locally |
| Swipe/scroll | none | none | next name alternative, if enabled | next open order | next problem |

Selection is client-local by full code/payment ID. Open orders are newest first, then full code ascending; preserve selection while it exists, otherwise select newest. Display `+N more`; cycling wraps. Tap from waiting begins another charge in the selected input mode. Voice cancellation with selected-code context remains future scope; M3 parses charges only. Local dismissal never deletes ledger evidence or resolves funds. Terminal/payment-problem history is bounded to the current business day in snapshots; older evidence stays in SQLite. Unresolved delivery errors are the exception and remain visible across days.

The table above specifies main-screen tap/scroll actions. Root double-tap always uses the OS exit flow, including when an overlay is visible. Handle protobuf-omitted `CLICK_EVENT = 0` only inside an existing input envelope; audio-only events must never trigger a tap.

## Contextual action-menu design (hardware gate before implementation)

Use the SDK's native `MenuContainerProperty`/`menuItemClickEvent` path after verifying actual temple/ring behavior. **Proposed entry gesture:** long press (`LONG_PRESS_EVENT`, value 9); ignore its release event so one hold does not activate twice. This gesture is source-supported, not hardware-validated. Do not ship the menu until the checklist below passes.

| Origin | Menu items |
|---|---|
| IDLE | Back · Today's total · Exit |
| CONFIRM | Back · Discard draft · Today's total · Exit |
| WAITING / UNDERPAID | Back · Cancel order · Today's total · Exit |
| PROBLEM | Back · Today's total · Exit |

Menu labels fit the SDK's documented 32 UTF-8-byte limit; no context exceeds four items. Place Back first and verify that it has initial focus; do not assume an SDK focus-setting API exists. If the native menu cannot guarantee a safe initial selection, resolve that during hardware validation before implementation. Swipe/scroll changes selection, tap activates it, and another long press returns to the origin. Menu release never triggers an action. These are proposed input mappings until tested on the supported device/simulator; root double-tap exit is already approved.

- **While LISTENING:** a menu request first stops capture and sends the existing `listen_stop`. Show “Finishing recording”; open the CONFIRM menu only after parsing succeeds, otherwise the IDLE menu. No pause/resume protocol or background recording while navigating a menu. This does not confirm/create a charge.
- **Discard draft:** send `discard_draft`, invalidate unconfirmed input and return to idle. Never cancel a persisted order through this action.
- **Cancel order:** capture the selected full code when opening the menu. Show a separate confirmation screen with amount, customer and collision-safe short reference: “Cancel order?” Tap sends `cancel` with that full code; swipe returns without mutation. Recheck current seller/status server-side; if already terminal, refresh state and show the result. Never resolve the target from the shortened reference.
- **Today's total:** `request_total` returns an authoritative snapshot; display Dubai completed sales, then tap returns to the origin (or its valid replacement if state changed). Preserve an unconfirmed draft while viewing totals.
- **Back:** close the menu without creating/cancelling an order or discarding a draft. Preserve selection if still valid; otherwise use the newest open order.
- **Exit:** menu Exit and root double-tap both call `shutDownPageContainer(1)`. Stop local capture and discard transient audio/drafts before requesting exit; if the user dismisses the OS dialog, return to idle without automatically restarting the mic. Persisted payment orders continue on the backend. Never implement a custom root exit dialog or silent mode-0 exit.

Manual acceptance gate: verify G2 temple and R1 event delivery (tap, scroll, long-press/release, double-tap), native menu selection and default focus, no release-triggered duplicate actions, OS dialog versus order-cancel confirmation, and mic shutdown. Run real OS-exit/locked-phone checks in Beta mode; local QR testing cannot establish those lifecycle behaviors. No action-menu application code is implemented by this documentation change.

## Offline and recovery

Show `Offline · retrying`, then `Catching up` until a healthy watcher snapshot arrives; disable new charges while offline or watcher-unhealthy. Keep last-known data visibly stale. Drop unfinished drafts on disconnect and ask the seller to repeat. A refreshed snapshot is authoritative. An unresolved Telegram delivery error remains visible regardless of the order's date; dismissing it locally does not clear the pending retry. Never promise background alerts while Till is not active; verify phone-lock/session behavior on real hardware.

Show the conservative expiry limitation in onboarding/help: “Payments found after expiry need attention, even if sent earlier.” No wallet addresses, credentials or raw full transaction hashes on the lens.
