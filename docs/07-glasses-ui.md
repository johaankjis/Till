# 7. Glasses UI contract

Design target: monochrome 576 × 288 per eye; verify SDK/display limits and actual glyph support. Aim for three short lines, about 28 characters each. Use ASCII fallbacks if necessary.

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
PAID · …2M6R8X           Short 0.2 GRAM
0.5 GRAM · @alex          @alex · …2M6R8X
                         Requesting remainder
```

Full example code is `TILL-7F3K9Q2M6R8X`. Show only its shortened display reference on the lens; preserve the full code internally and in every command. Extend suffixes on collisions as specified in [payment flow](05-payment-flow.md); a display reference is never an identifier. Wrap exceptional full-code display rather than truncate ambiguously.

`PAID` celebration lasts four seconds, then returns to idle with completed-sales totals. Only show it for a newly observed paid transition during this connection; reconnect snapshots restore state without replaying old celebrations. Keep overpayment as a separate short line/problem view when needed; it never inflates sales totals. Terminal partial funds and unallocated late transfers remain problems, with no “match by voice” action.

## Inputs and selection

**Milestone 1 gate:** pinned official templates use root `DOUBLE_CLICK_EVENT` for `shutDownPageContainer(1)`; this conflicts with the former double-tap row (total/discard/cancel/back). That row is suspended and must not be implemented. Recommended replacement is root double-tap for exit and an explicit secondary-action menu, pending approval and direct QA/device verification. The SDK probe follows the template exit convention. See [evidence](14-integration-validation.md).

| Input | IDLE | LISTENING | CONFIRM | WAITING | PROBLEM |
|---|---|---|---|---|---|
| Tap | start listening | stop/parse | confirm draft ID | start listening with selected code | dismiss locally |
| Swipe/scroll | none | none | next name alternative, if enabled | next open order | next problem |

Selection is client-local by full code/payment ID. Open orders are newest first, then full code ascending; preserve selection while it exists, otherwise select newest. Display `+N more`; cycling wraps. Tap from waiting to begin another charge or a voice cancellation with the selected code captured as context. Local dismissal never deletes ledger evidence or resolves funds. Terminal/payment-problem history is bounded to the current business day in snapshots; older evidence stays in SQLite. Unresolved delivery errors are the exception and remain visible across days.

The table above specifies unaffected tap/scroll actions only. Gestures for draft discard, total and back remain an explicit design gate; authenticated backend commands are unchanged. Handle protobuf-omitted `CLICK_EVENT = 0` only inside an existing input envelope; audio-only events must never trigger a tap.

## Offline and recovery

Show `Offline · retrying`, then `Catching up` until a healthy watcher snapshot arrives; disable new charges while offline or watcher-unhealthy. Keep last-known data visibly stale. Drop unfinished drafts on disconnect and ask the seller to repeat. A refreshed snapshot is authoritative. An unresolved Telegram delivery error remains visible regardless of the order's date; dismissing it locally does not clear the pending retry. Never promise background alerts while Till is not active; verify phone-lock/session behavior on real hardware.

Show the conservative expiry limitation in onboarding/help: “Payments found after expiry need attention, even if sent earlier.” No wallet addresses, credentials or raw full transaction hashes on the lens.
