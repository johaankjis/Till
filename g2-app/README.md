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
| `npm --prefix g2-app test` | Passed (31/31 Vitest tests across 4 files, including all 8 preserved M1 probe tests) | `offline/mock-tested` (mocked WS & `flutter_inappwebview` transport — **not** live backend, real simulator, or G2 hardware) |
| `npm --prefix g2-app run pack` | Passed (`evenhub pack app.json dist`, `min_app_version 2.2.10`, 0 warnings) | `locally-executed` |
| `npm --prefix g2-app run simulate` | **Blocked** on headless Linux (`libgdk-3.so.0` and 10 other GTK3/WebKit2GTK-4.1/ALSA shared libraries missing) | `blocked` |

## Clear Distinction: Mock Transport vs. Real Simulator vs. Real Hardware

- **Offline mock transport (`tests/*.test.ts` and `?preview=1`):** Runs the real compiled `@evenrealities/even_hub_sdk@0.0.16` `EvenAppBridge` against an in-memory mock of `window.flutter_inappwebview.callHandler('evenAppMessage', ...)` and `window._listenEvenAppMessage(...)`. Proves SDK serialization, protobuf zero-value `CLICK_EVENT` handling, scroll/exit routing, state transitions, and exact BigInt/string formatting. Does **not** prove LVGL rendering, glyph availability, BLE throughput, or physical G2 hardware behavior.
- **Desktop simulator (`@evenrealities/evenhub-simulator@0.9.5`):** Native Tauri/LVGL desktop app. Requires desktop GUI/audio libraries (macOS, Windows, or Linux with GTK3 + WebKit2GTK-4.1 + ALSA). Hardcodes device status events and may differ from firmware on font/list/image limits.
- **Physical Even G2 hardware:** Required to verify real optical glyph legibility, real BLE `textContainerUpgrade` responsiveness, physical temple/ring events, real G2 4-mic PCM frame size/cadence, and phone-lock/WebView lifecycle behavior.

---

## Desktop Simulator Verification Procedure (For Manager / Desktop Host)

### Prerequisites
- macOS, Windows, or Linux desktop host with GTK3, WebKit2GTK 4.1, and ALSA installed (plus a display server or `xvfb-run` on Linux).
- Node 24.22.2/npm 11.19.1 is the tested pair. Other runtimes must satisfy all pinned package engines, including CLI `^20.17.0 || ^22.13.0 || >=23.5.0`; they are not validated by this run.

### Steps
1. Install locked dependencies:
   ```bash
   npm --prefix g2-app ci
   ```
2. Terminal 1 — start Vite dev server (binds `0.0.0.0:5173`):
   ```bash
   npm --prefix g2-app run dev
   ```
3. Terminal 2 — launch the locally pinned simulator (optionally with `--automation-port 9898` for scripted input & framebuffer capture):
   ```bash
   ./g2-app/node_modules/.bin/evenhub-simulator http://localhost:5173 --automation-port 9898
   ```
4. Verify display and touch inputs (manually or via the simulator HTTP API on `http://127.0.0.1:9898`):
   - `GET /api/ping` returns `pong`.
   - `GET /api/screenshot/glasses` shows the `576×288` initial probe text (`Taps: 0 | Scrolls: 0 | Page 1/3`).
   - `POST /api/input` with `{"action":"click"}` increments `Taps: 1`.
   - `POST /api/input` with `{"action":"down"}` advances to Page 2 (`Glyph probe`) — inspect the PNG screenshot to confirm whether `·` and `…` render cleanly or show LVGL placeholder glyphs.
   - `POST /api/input` with `{"action":"double_click"}` invokes `shutDownPageContainer(1)` (verify via `GET /api/console`).
   - Audio input listing check (simulator host mic only — **never** treat as G2 hardware mic proof):
     ```bash
     ./g2-app/node_modules/.bin/evenhub-simulator --list-audio-input-devices
     ```

---

## Physical G2 Hardware Sideloading Procedure (Manual Device Step)

### Prerequisites
- Even Realities G2 glasses paired to a smartphone running **Even App `>= 2.2.10`** (required by SDK `0.0.16`).
- Developer mode enabled in the Even companion app.
- Phone and development machine on the same LAN (or reachable via an HTTPS/WSS tunnel).

### Steps
1. Start the Vite dev server on your LAN host:
   ```bash
   npm --prefix g2-app run dev
   ```
2. Generate a sideload QR code using the locally pinned CLI (no global install):
   ```bash
   ./g2-app/node_modules/.bin/evenhub qr --url http://<YOUR_LAN_IP>:5173
   ```
3. Scan the QR code inside the Even Hub companion app on the phone paired to the G2 glasses.
4. On the glasses:
   - Confirm initial 576×288 text render and check companion WebView status mirror.
   - Single-tap temple → verify `Taps` increments.
   - Scroll up/down → verify page cycling and visually inspect Page 2 glyphs (`·`, `…`, `->`).
   - Double-tap temple → verify exit flow (note: the OS exit-confirmation dialog for `shutDownPageContainer(1)` only renders on real Beta/portal installs, not always in dev QR mode per official docs).
5. **Hardware audio frame measurement (follow-up before Milestone 2 voice integration):**
   - Only when ready to test live G2 mic capture on physical hardware: temporarily add `{ "name": "g2-microphone", "desc": "Probe G2 microphone frame size." }` to `app.json`, call `bridge.audioControl(true, AudioInputSource.Glasses)` after startup page creation, observe `audio.framesReceived`, `minByteLength`, `maxByteLength`, `lastSource`, `lastDirection`, and `lastSpeakerRole` in the companion mirror, and record the measured values in `audio-handoff-manifest.json`.
6. **Beta / Portal packaging (requires Even Realities developer account — manual login):**
   - Run `./g2-app/node_modules/.bin/evenhub login` interactively on a developer workstation, pack with `npm --prefix g2-app run pack`, and review portal creation/upload/Beta steps only after a real `24×24` compliant icon and final `package_id` are chosen. Login, upload and promotion are outside Milestone 1 and require separate authorization; no such action has been performed.

The current companion mirror shows frame count and last byte length only. Min/max/source/direction/speaker-role fields exist in controller state but are not rendered, and cadence timestamps are not collected. A separately authorized mic-enabled follow-up must expose/capture those statistics before claiming a verified hardware manifest; these instructions do not claim that the current scaffold already measures them.
