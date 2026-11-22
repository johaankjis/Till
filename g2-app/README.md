# `g2-app/` — Even Hub G2 Frontend (Milestone 2 Thin Charge Flow + Milestone 1 Probe)

Implements the Milestone 2 thin hardcoded charge-flow client for Even Realities G2 glasses using `@evenrealities/even_hub_sdk@0.0.16`, while preserving the Milestone 1 probe API (`src/probe.ts`), probe tests (`tests/probe.mock-transport.test.ts`), [`FINDINGS.md`](./FINDINGS.md), [`audio-handoff-manifest.json`](./audio-handoff-manifest.json), and [`THIRD_PARTY_NOTICES.md`](./THIRD_PARTY_NOTICES.md).

> **Scope & evidence notice:**
> - **No voice/STT capture, no `g2-microphone`, no service keys, and no long-press/contextual-menu production bindings** (hardware input validation gate remains open).
> - **Default mode (no `?preview=1`)** waits ONLY for the real Even Hub native bridge (`window.flutter_inappwebview`) and honestly reports unavailability when opened in a regular browser rather than faking hardware.
> - **Explicit browser SDK simulation (`?preview=1`)** runs the real `@evenrealities/even_hub_sdk@0.0.16` over an explicitly labelled mock native transport with on-page Tap / Scroll / Double-Tap (OS Exit) controls, pairing UI (`POST /pair`), and user-triggered authenticated mock demo controls (`POST /demo/transactions`, `GET /demo/messages` — zero hidden auto-payment timers). Never treat browser simulation or mock-transport tests as physical G2 hardware or native simulator evidence.

## Milestone 2 Runtime Configuration & Flow

- **API origin (`VITE_API_BASE_URL`):** public origin only, defaults to `http://127.0.0.1:8000` (derives `ws://127.0.0.1:8000/ws`, or `wss://.../ws` for `https://`). No query-string tokens or service keys.
- **Dev server:** binds `127.0.0.1:5173` (`localhost`) by default (`vite.config.ts`). For LAN sideloading on a paired phone, explicitly pass `--host` and supply a reachable backend origin / manifest whitelist rather than phone loopback.
- **Session persistence:** `POST /pair` exchanges a 6-digit pairing code for an opaque session token persisted in `localStorage` scoped strictly by API origin (`till.g2.session.v1::<origin>`), never logged.
- **WebSocket `/ws`:** sends `{"type":"authenticate","token":"..."}` as the first frame before any commands; reconnects with bounded backoff using the same unexpired token, discards unconfirmed drafts, hydrates without replaying old 4-second `PAID` celebrations, and surfaces static recognizable settled `PAID` state when a selected order settles while offline.
- **Inputs & states:** `IDLE` tap -> `prepare_charge`; `CONFIRM` (`0.5 GRAM -> @alex`) tap -> one-shot `confirm` with `draft_id` (same `draft_id` on retry); `WAITING` -> pending/underpaid open orders with full-code selection and collision-safe ASCII suffix refs; `PAID` -> 4s celebration on live transition only; `PROBLEM` -> partial/unmatched/delivery/watcher errors; `OFFLINE` -> stale retry/catching-up state. Root double-tap calls `shutDownPageContainer(1)` and never cancels persisted orders.

## Provenance & Pinned Toolchain

- **Official template source:** [`even-realities/evenhub-templates/minimal`](https://github.com/even-realities/evenhub-templates/tree/8cb01354f5ee914c5fab97d06e6d13b28eeb5815/minimal) @ commit `8cb01354f5ee914c5fab97d06e6d13b28eeb5815` (retrieved `2026-11-22`).
- **Official ASR template inspected (reference only, not vendored):** [`even-realities/evenhub-templates/asr`](https://github.com/even-realities/evenhub-templates/tree/8cb01354f5ee914c5fab97d06e6d13b28eeb5815/asr) @ commit `8cb01354f5ee914c5fab97d06e6d13b28eeb5815`.
- **Pinned local packages (`package.json` + `package-lock.json`, no global installs):**
  - `@evenrealities/even_hub_sdk@0.0.16` (`minAppVersion: 2.2.10`)
  - `@evenrealities/evenhub-cli@0.2.0`
  - `@evenrealities/evenhub-simulator@0.9.5`
  - `typescript@5.7.3`, `vite@8.3.8`, `vitest@5.1.1` (updated from Milestone 1 `vite@5.4.21` / `vitest@3.2.7` to resolve all 5 recorded dev-toolchain advisories; `npm audit --ignore-scripts` reports 0 vulnerabilities; `vitest@5.1.1` requires Node `^22.12.0 || ^24.0.0 || >=26.0.0`)
- **Validated local runtime:** Node `v24.22.2`, npm `11.19.1` on Linux `x86_64`.

## Commands & What Truly Ran

Run all commands from repo root using `--prefix g2-app` or from inside `g2-app/`:

```bash
npm --prefix g2-app ci --ignore-scripts
npm --prefix g2-app run typecheck
npm --prefix g2-app run build
npm --prefix g2-app test
npm --prefix g2-app run pack
```

| Command | Status in This Environment | Evidence Type |
|---|---|---|
| `npm --prefix g2-app ci --ignore-scripts` | Passed (0 vulnerabilities in `npm audit --ignore-scripts`) | `locally-executed` (local lockfile install) |
| `npm --prefix g2-app run typecheck` | Passed (`tsc --noEmit`) | `locally-executed` |
| `npm --prefix g2-app run build` | Passed (`dist/` built with Vite 8.3.8) | `locally-executed` |
| `npm --prefix g2-app test` | Passed (31 unit/mock tests; one opt-in backend integration test skipped by default, including all 8 preserved M1 probe tests) | `offline/mock-tested` (mocked WS & `flutter_inappwebview` transport — **not** live backend, real simulator, or G2 hardware) |
| `npm --prefix g2-app run pack` | Passed (`evenhub pack app.json dist`, `min_app_version 2.2.10`, 0 warnings) | `locally-executed` |
| `npm --prefix g2-app run simulate` | **Blocked** on headless Linux (`libgdk-3.so.0` and 10 other GTK3/WebKit2GTK-4.1/ALSA shared libraries missing) | `blocked` |

## Clear Distinction: Mock Transport vs. Real Simulator vs. Real Hardware

- **Offline mock transport (`tests/*.test.ts` and `?preview=1`):** Runs the real compiled `@evenrealities/even_hub_sdk@0.0.16` `EvenAppBridge` against an in-memory mock of `window.flutter_inappwebview.callHandler('evenAppMessage', ...)` and `window._listenEvenAppMessage(...)`. Proves SDK serialization, protobuf zero-value `CLICK_EVENT` handling, scroll/exit routing, state transitions, and exact BigInt/string formatting. Does **not** prove LVGL rendering, glyph availability, BLE throughput, or physical G2 hardware behavior.
- **Desktop simulator (`@evenrealities/evenhub-simulator@0.9.5`):** Native Tauri/LVGL desktop app. Requires desktop GUI/audio libraries (macOS, Windows, or Linux with GTK3 + WebKit2GTK-4.1 + ALSA). Hardcodes device status events and may differ from firmware on font/list/image limits.
- **Physical Even G2 hardware:** Required to verify real optical glyph legibility, real BLE `textContainerUpgrade` responsiveness, physical temple/ring events, real G2 4-mic PCM frame size/cadence, and phone-lock/WebView lifecycle behavior.

---

## Integrated flow verification and device gates

Follow the [root runbook](../README.md) to provision the backend and run the browser preview. `TILL_RUN_INTEGRATION=1 npm --prefix g2-app test` adds a real localhost HTTP/WebSocket integration test; the default suite runs 31 tests and skips that one. Chain, Telegram and native SDK transport remain simulated.

For a desktop simulator, start the backend and Vite on their default loopback addresses, then run:

```sh
./g2-app/node_modules/.bin/evenhub-simulator http://localhost:5173 --automation-port 9898
```

Pair using the CLI-issued code and validate IDLE → CONFIRM → WAITING. Use the authenticated demo API to simulate payment and verify PAID, navigation and reconnect. Validate single-tap, scroll and native double-tap exit. The current entry point is the M2 charge client; old M1 `Taps`/`Glyph probe` screens are preserved as source/tests in `src/probe.ts`, not selected by the application entry point. Simulator execution remains blocked on this container's missing desktop libraries.

Physical G2 testing needs Even App >=2.2.10, a paired device, a reachable backend HTTPS/WSS origin, an explicit frontend LAN binding (`npm --prefix g2-app run dev -- --host 0.0.0.0`) and the appropriate nonempty manifest network whitelist. The current manifest is for the local probe/preview; successful packaging does not validate companion network access. Never use the phone's loopback as the development host. Generate a local sideload QR only after configuring those public origins. No login, upload, Beta install or physical device action was performed.

Verify optical text readability, BLE pacing, pairing/reconnect and phone-lock lifecycle on device. Root double-tap must invoke OS exit without cancelling persisted orders. Context-menu/long-press bindings stay deferred. Hardware microphone capture, cadence measurement and STT are separate future work; M2 has no microphone permission or voice pipeline. Portal package identity, compliant icon and Beta/native exit-dialog validation remain manual gates. See [M2 evidence](../docs/16-milestone-2-results.md) and [historical M1 evidence](../docs/14-integration-validation.md).
