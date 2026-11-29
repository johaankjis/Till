# 29. Milestone 5C results and Mac acceptance

## Integration and provenance

Branch: `milestone-5c/native-parity-motion`. Exact user base: `088ad4f949cec75b798d70965712114ebd59f93d`. Shared v1.2 handoff: `8719b37d275d44990800047338bdc7f6d5faaf22`. Worker source: `ba6e3577b5b6ebbb40997f11717e9efef0b51640`; accepted local cherry-pick: `b6b5147` (resolve with `git rev-parse b6b5147`). The final integration SHA is the commit containing this report and is returned in the manager handback; resolve the branch locally with `git rev-parse HEAD` before testing/importing.

Codex remained manager. Exactly one isolated editing worker ran: requested and actual **antigravity / gemini-4-argon**, confirmed from T3 thread and recent-run metadata. Worktree `/home/node/.t3/worktrees/Till/t3-a9e763a0`, branch `t3/wearable-payment-feedback`; worker verified clean shared base and user-base ancestry. Only eight `g2-app/` files changed in the worker commit. No additional worker, substitution or Fable was used.

Worker thread: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A6744ab59-4f62-437f-af67-8dc43c5a321b%3Adelegate-task%3Ae1e63905-5d67-4b9d-9fe7-a73ff32925f2>

Manager reviewed motion generation/cancellation, confirmation delivery identity, serialized renderer, controls/storage and source-supported SDK claims, then integrated the worker and reconciled shared documentation. No backend, backend contract, dependency/lockfile, manifest or M1 probe changes. Nothing was pushed, merged into main or deployed; no credentials, paid API, wallet, tunnel or system install was used.

## Implemented design

[Design v1.2](23-glasses-design-system.md) records exact coordinates/styles/sequences and fallbacks. The three576×288 regions remain `(32,20,512,36)`, `(24,68,528,88)` with padding8, and `(32,168,512,76)`; primary alone captures input. Native brightness requests2/4/2 and CONFIRM border1/color5/radius8 remain SDK-supported candidates. There is no native font-size/alignment API.

Browser lens removes larger/bolder hero text, green fill, shadows and dashed guides. All regions use uniform normal monospace text and neutral monochrome colors, explicitly labelled uncalibrated. The shared view model governs content, coordinates, styles, exact amounts/progress and motion phase. The companion mirror shows requested state; browser SDK simulation reflects host-accepted changes and actual fallback telemetry. Neither proves optical or LVGL parity.

Animations is a local companion setting, default OFF and available in native companion and browser preview. It persists per normalized API base, never reaches backend, and OS reduced-motion overrides it. Every sequence is finite: <=2 additional decorative updates, nominal duration <=300ms. Complete financial data appears immediately; no amount interpolation, false Telegram delivery claim or settlement delay occurs.

| Transition | Optional sequence / static fallback |
|---|---|
| IDLE → CONFIRM | Complete outlined proposal immediately; `> ` action accent150ms later; static full proposal if disabled |
| IDLE → LISTENING | Honest starting/live/sim label immediately; `[.]`/`[..]` prompt marks at150/300ms, then stable; transcript/processing cancels |
| CONFIRM → WAITING | Full order view after authoritative creation; `Waiting [+]` at180ms; no delivery claim |
| WAITING | Authoritative whole-second countdown and exact-derived8-cell bucket; no new decorative timer |
| UNDERPAID | Exact balance/received/progress immediately; optional `! ` status at150ms |
| WAITING → PAID | `[OK] PAID`, amount/customer/extra immediately; footer `[+]` at150ms then `[OK]` at300ms; static success when disabled |
| PAID → target | Correct current IDLE/WAITING at4000ms; optional `> ` settling accent at4150ms |

Long exact amounts/32-character handles use existing stacked layouts; progress/accent is omitted when it competes for text space. Numeric correctness and payload/line structure are mock-tested; actual clipping is a native check. Overpayment preserves exact `Extra ... GRAM` in every phase.

The scheduler cancels obsolete generations on replacement, navigation, reconnect/disconnect, motion controls and exit/disposal. Already-issued SDK calls cannot be cancelled; renderer convergence suppresses remaining obsolete writes after they return. Proposal delivery identity is independent of decoration, so a native tap confirms immediately after the current exact proposal/action/layout arrives, even with a pending accent; a different undelivered proposal is blocked. Native root double-tap retains audio/draft cleanup then `shutDownPageContainer(1)`. Mic gates remain OFF; no new gestures.

`textContainerUpgrade` carries lightweight text; style rebuilds only occur on real outline changes, not per decorative frame. Rejected/unavailable rebuild latches content-only fallback, preserving last-success style telemetry; it cannot prove an existing native border was removed. Raster checkmark deferred: SDK0.0.16 byte-array support and placeholder grayscale example do not specify usable image encoding/stride/header. ASCII success is the supported fallback. No unsupported image payload or dependency was introduced.

## Verification evidence

Manager checks on integrated code, repeated at the final commit:

| Check | Result | Scope |
|---|---|---|
| Backend pytest | 528 passed +87 subtests; one existing Starlette/httpx warning | Offline SQLite/mocks |
| Frontend with both integration flags | 86 passed /10 files, zero skipped | Mock SDK plus actual localhost HTTP/WS with simulated services |
| Typecheck | Passed (`tsc --noEmit`, also part of pack) | Static analysis |
| Production build + pack | Passed,0 warnings,69,036-byte `.ehpk`; SDK0.0.16/min app2.2.10 | Local artifact |
| Native visual/browser capture | Not executed | Host lacks native/browser shared libraries; no new installation |

Six added M5C tests cover parity CSS/control, origin-local preference/default, all seven sequences/call-byte budgets, delivered-vs-undelivered native confirmation, cancellation/reduced-motion/rapid replacement/exit and exact min/max amounts/long handles. Existing renderer failure/delayed-operation/cadence/exit and payment/voice integration regressions remain. Deterministic tests bound tested text upgrade payloads to500 serialized bytes and tested transition totals to2500 bytes, <=2 decorative calls after t=0. These are mock payload/scheduling observations, not BLE throughput or measured visible latency. Slow transports may coalesce frames.

Prior operator-reported Mac success covers M5A IDLE/CONFIRM/WAITING/UNDERPAID/OFFLINE and PAID settlement, not M5C styling/motion. **No M5C effect is native-visually verified yet.** Physical G2 and native PCM remain unverified/unavailable. No live payment/voice readiness claim changes.

## Exact Mac setup and visual acceptance

Use the existing supported Mac simulator0.9.5 with SDK0.0.16; do not run `?preview=1` in its native URL. Use a separate browser tab for companion controls/SDK preview comparison. Prerequisites and supported installation remain in [frontend README](../g2-app/README.md). Preserve the existing mock SQLite database and fabricated-chain/Telegram sidecars across restarts; do not re-provision an existing database.

Because no push is authorized, import the manager-provided local Git bundle. From your Mac repository (clean tree), fetch the existing published M5B prerequisite if needed, verify its base exists, then import without force/reset:

```sh
git fetch origin milestone-5b/visual-polish-motion
git cat-file -e 088ad4f949cec75b798d70965712114ebd59f93d^{commit}
git bundle verify /absolute/path/to/till-milestone-5c-<short>.bundle
git fetch /absolute/path/to/till-milestone-5c-<short>.bundle refs/heads/milestone-5c/native-parity-motion:refs/heads/milestone-5c/native-parity-motion
git switch milestone-5c/native-parity-motion
git rev-parse HEAD
npm --prefix g2-app ci
```

Compare HEAD with the full integration SHA in the manager handback. If a local branch with that name already exists, inspect it before import; do not force-update it. Use your existing Python environment or the root [locked setup instructions](../README.md).

Terminal1, from repository root (existing mock database):

```sh
cd backend
TILL_MODE=mock .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Terminal2, from root:

```sh
npm --prefix g2-app run dev -- --host 127.0.0.1
```

Terminal3, from root:

```sh
./g2-app/node_modules/.bin/evenhub-simulator http://127.0.0.1:5173/
```

If pairing is needed, issue a fresh code separately from `backend/` with `TILL_MODE=mock .venv/bin/python -m app.cli pair` and enter privately in companion. Only a completely fresh database needs `app.cli provision` first. Keep URLs consistent for origin-scoped sessions/preferences; a second `?preview=1` browser tab can pair separately and control the same seller's mock payments. Never record pairing codes/tokens in captures.

1. **Static first:** leave Animations OFF. Capture IDLE, CONFIRM card, WAITING, UNDERPAID, PAID and OFFLINE. Measure line height, glyph width, wrapping and x32 alignment versus the browser; record brightness2/4 contrast and border visibility/removal. Browser font/brightness are proxies until calibrated. Check `1` nano,20 GRAM,19.999999999 GRAM,32-character handles, long references and overpayment for clipping. These require matching mock fixtures; the default hardcoded flow is0.5 GRAM.
2. **Payment baseline:** use M2 default, tap to prepare, separately tap to confirm. Use explicit simulated payment controls for0.3 then0.2 GRAM against a0.5-GRAM order; ensure shortage and exact progress update natively, then PAID and daily total. WAITING tap still prepares a separate draft; no auto-confirmation. Confirm root double-tap invokes the OS exit dialog and leaves persisted orders intact.
3. **Enable motion:** toggle companion Animations ON. Repeat all transitions, particularly PAID. Record a native simulator video showing immediate `[OK] PAID`, optional150/300ms footer accents and exact4s return. Compare companion motion phase and renderer counts/bytes with native delivery; visible timing may exceed nominal scheduling. Report flicker, missed frames and input lag rather than treating mock timing as native proof.
4. **Interruptions:** tap CONFIRM before/during its150ms accent after the proposal is visible; verify immediate single confirmation. Replace draft, create another order, trigger shortage/top-up rapidly, toggle OFF, toggle OS reduced-motion and disconnect mid-reveal. Ensure no obsolete frame overwrites newer data and OFF/reduced-motion is immediately static. A newly undelivered proposal must remain unconfirmable.
5. **Reconnect/voice/exit:** stop/restart backend with the same DB/sidecars. Existing orders and amounts return; settled orders do not replay PAID animation. Exercise explicit voice simulation, honest Sim voice label and stop/confirm; no physical mic opens. During an active sequence test double-tap/system exit; no later queued decoration writes should occur. Check native fallback telemetry if outline rebuild fails; relaunch fully plain if needed.
6. **Record acceptance:** save redacted captures, simulator/SDK versions, on/off/reduced-motion state, exact source SHA, geometry/brightness observations, bridge counts/bytes and visible update latency. Keep native simulator evidence separate from browser approximation and physical hardware. If finite motion flickers or feels slow, leave the setting OFF for the demonstration.

Remaining gates: M5C Mac visual calibration/timing and interruption acceptance; physical G2 optics/BLE/PCM; all earlier explicitly authorized live service/receiver/wallet checks. No live operation is necessary for this visual smoke test.
