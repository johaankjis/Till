# `g2-app/` — Even Hub G2 Frontend (Milestone 5A Design System + M3 Voice + M2 Fallback + M1 Probe)

Implements the Milestone 5A static three-region Even G2 576×288 glasses design system and serialized SDK renderer alongside the Milestone 3 voice-to-charge frontend and Milestone 2 hardcoded fallback flow using `@evenrealities/even_hub_sdk@0.0.16`, while keeping the Milestone 1 probe API (`src/probe.ts`), probe tests (`tests/probe.mock-transport.test.ts`), [`FINDINGS.md`](./FINDINGS.md), [`audio-handoff-manifest.json`](./audio-handoff-manifest.json), and [`THIRD_PARTY_NOTICES.md`](./THIRD_PARTY_NOTICES.md) unchanged.

> **Scope & evidence notice:**
> - **Static-only Milestone 5A delivery:** ships static three-region native layouts with zero optional animations, decorative timers, pulse, marquee, or high-frequency loops. Browser preview styling is illustrative only (with `prefers-reduced-motion` support) and does not prove LVGL font metrics or optical G2 legibility.
> - **Default charge input mode remains M2 hardcoded `prepare_charge`** for regression and demo safety.
> - **No service keys, no env credential discovery, and no long-press/contextual-menu production bindings** (hardware input validation gate remains open).
> - **Default mode (no `?preview=1`)** waits ONLY for the real Even Hub native bridge (`window.flutter_inappwebview`) and honestly reports unavailability when opened in a regular browser rather than faking hardware.
> - **Explicit browser SDK simulation (`?preview=1`)** runs the real `@evenrealities/even_hub_sdk@0.0.16` over an explicitly labelled mock native transport with on-page Tap / Scroll / Double-Tap (OS Exit) controls, pairing UI (`POST /pair`), explicit voice simulation mode selector/text/optional labelled simulated PCM frames (`SIMULATED PCM`), and user-triggered authenticated mock demo controls (`POST /demo/transactions`, `GET /demo/messages` — zero hidden auto-payment timers). Never treat browser simulation, offline voice metrics, or mock-transport tests as physical G2 hardware, native simulator, or vendor STT/LLM latency evidence.

## Milestone 5A Static Three-Region Lens Architecture (`src/lens-view-model.ts`, `src/sdk-bridge.ts`)

- **Fixed three-region 576×288 geometry (validated via `validateEvenHubPageContainer` on locked SDK `0.0.16`):**
  - `status` (`containerID: 1`): `x: 24, y: 24, w: 528, h: 40`, `isEventCapture: 0` (1 line: mode/state/queue counter)
  - `primary` (`containerID: 2`): `x: 24, y: 94, w: 528, h: 64`, `isEventCapture: 1` (sole input-capture container; 1–2 lines: hero amount, handle, transcript, or shortage remainder)
  - `footer` (`containerID: 3`): `x: 24, y: 194, w: 528, h: 60`, `isEventCapture: 0` (1–2 lines: countdown, collision-safe ref, action cue, paid/total ratio, or daily total)
  - `borderWidth: 0`, `borderColor: 0`, `paddingLength: 0`; omits unverified `textColor`, `zOrderIndex`, `menuObject`, `imageObject`, and `listObject` fields.
- **Shared pure state-to-view-model (`src/lens-view-model.ts`):** drives both the native SDK renderer (`src/sdk-bridge.ts`) and the browser mirror / `?preview=1` simulated lens (`src/main.ts`, `index.html`). Uses pure printable ASCII by default, exact BigInt/string nano formatting without rounding or ambiguous truncation, explicit stacked layout variants for long exact amounts (`1` nano through `20 GRAM` / `19.999999999 GRAM`), 32-char Telegram usernames, huge daily totals, and collision-extended/full order codes. Ambiguous/unrenderable customer identities block lens `CONFIRM` (`Confirm blocked | Use phone`). Underpaid orders show exact remaining and paid/total amounts without claiming a remainder request was sent.
- **Serialized, latest-state-wins native renderer (`src/sdk-bridge.ts`):**
  - Single-flight `drainLoop()` prevents out-of-order concurrent `textContainerUpgrade` races (stale `WAITING` ticks cannot overwrite newer shortage `PROBLEM` or `PAID` states).
  - Last-success bookkeeping updates `committedRegions` ONLY after `textContainerUpgrade` resolves `true`; `false` or rejected upgrades schedule bounded retries (`150ms`, max 3 attempts) cancelled immediately by newer state, double-tap exit, `SYSTEM_EXIT_EVENT`, or disposal.
  - Content-only region diffing upgrades only regions whose text actually changed (`WAITING` countdown updates only `footer`; partial voice transcripts update only `primary`).
  - Bounded update cadence: partial transcripts `<= 2 Hz` (`500ms`), countdown ticks `<= 1 Hz` (`1000ms`), with immediate flush for screen transitions, final transcripts, `CONFIRM`, shortage `PROBLEM`, `PAID`, and `OFFLINE`.

## Milestone 3 Voice & Milestone 2 Runtime Flow

- **API origin (`VITE_API_BASE_URL`):** public origin only, defaults to `http://127.0.0.1:8000` (derives `ws://127.0.0.1:8000/ws`, or `wss://.../ws` for `https://`). No query-string tokens or service keys.
- **Dev server:** binds `127.0.0.1:5173` (`localhost`) by default (`vite.config.ts`). For LAN sideloading on a paired phone, explicitly pass `--host` and supply a reachable backend origin / manifest whitelist rather than phone loopback.
- **Session persistence:** `POST /pair` exchanges a 6-digit pairing code for an opaque session token persisted in `localStorage` scoped strictly by API origin (`till.g2.session.v1::<origin>`), never logged.
- **WebSocket `/ws`:** sends `{"type":"authenticate","token":"..."}` as the first frame before any commands; reconnects with bounded backoff using the same unexpired token, stops active recording and discards unfinished transient voice state and unconfirmed drafts on disconnect, hydrates without replaying old 4-second `PAID` celebrations, surfaces static recognizable settled `PAID` state when a selected order settles while offline, and deterministically matches authoritative underpaid shortages after reconnect.
- **Voice commands & events (`docs/17-milestone-3-contracts.md`):**
  - **Simulated preview (`voice_simulation` in `?preview=1`):** Tap sends `{type:'listen_start', simulation:true, simulation_text, audio_format}`, waits for `{type:'listening', voice_id, simulation}` ACK, optionally sends explicitly labelled simulated PCM binary frames (`<= 64,000` bytes/frame, even byte alignment), shows partial/final `transcript` on `LISTENING`, and next Tap sends `listen_stop` -> `processing` -> voice-scoped `confirm` (or `error` with `stage:'voice'` for repeat recovery).
  - **Native G2 microphone (`voice_native`):** Uses verified SDK `bridge.audioControl(true, AudioInputSource.Glasses)` and `event.audioEvent.audioPcm` (`app.json` declares `g2-microphone`), strictly bounded (`<= 64,000` bytes/frame, even alignment, `<= 960,000` bytes / 30 s, 1.5 s PCM silence-after-speech stop) and stopped via `audioControl(false)` on next tap, silence/cap, error, disconnect, `SYSTEM_EXIT_EVENT`, or double-tap. Remains **gated OFF by default** (`verifiedFormatGate=false`, `liveBackendConfigured=false`) because physical G2 PCM format/cadence is unverified, and requires explicit backend voice capability (`snapshot.voice.live_configured === true`) and a non-simulated listening acknowledgement (`listening.simulation === false`), independently of payment simulation provenance without faking speech from a real mic.
  - **Confirmation, stale filtering & snapshot protection:** Reuses exact M2 explicit one-shot `confirm` with durable `draft_id` (same `draft_id` on retry) and `discard_draft` for cancellation/correction. Background snapshots (including background `PAID` or `PROBLEM` updates) never clobber active `LISTENING` / `processing` / `CONFIRM` UI; stale `voice_id` frames are ignored.
  - **Double-tap exit:** Root `DOUBLE_CLICK_EVENT` stops active recording, cancels pending render timers, and sends `discard_draft` FIRST, then calls `shutDownPageContainer(1)` (never cancels persisted backend orders).

## Provenance & Pinned Toolchain

- **Official template source:** [`even-realities/evenhub-templates/minimal`](https://github.com/even-realities/evenhub-templates/tree/8cb01354f5ee914c5fab97d06e6d13b28eeb5815/minimal) @ commit `8cb01354f5ee914c5fab97d06e6d13b28eeb5815` (retrieved `2026-11-22`).
- **Official ASR template inspected (reference only, not vendored):** [`even-realities/evenhub-templates/asr`](https://github.com/even-realities/evenhub-templates/tree/8cb01354f5ee914c5fab97d06e6d13b28eeb5815/asr) @ commit `8cb01354f5ee914c5fab97d06e6d13b28eeb5815`.
- **Pinned local packages (`package.json` + `package-lock.json`, no global installs):**
  - `@evenrealities/even_hub_sdk@0.0.16` (`minAppVersion: 2.2.10`)
  - `@evenrealities/evenhub-cli@0.2.0`
  - `@evenrealities/evenhub-simulator@0.9.5`
  - `typescript@5.7.3`, `vite@8.3.8`, `vitest@5.1.1` (`npm audit --ignore-scripts` reports 0 vulnerabilities; `vitest@5.1.1` requires Node `^22.12.0 || ^24.0.0 || >=26.0.0`)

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
| `npm --prefix g2-app ci --ignore-scripts` | Passed (locked install reused) | `locally-executed` |
| `npm --prefix g2-app run typecheck` | Passed (`tsc --noEmit`) | `locally-executed` |
| `npm --prefix g2-app run build` | Passed (`dist/` built with Vite 8.3.8) | `locally-executed` |
| `npm --prefix g2-app test` | Passed (71 unit/mock tests passed; 2 opt-in backend integration tests skipped by default — 8 preserved M1 probe, 23 M2 regression, 13 M3 voice, 10 M4 readiness, 12 worker M5A visual/view-model/renderer tests, and 5 manager race/expiry tests) | `offline/mock-tested` (mocked WS & `flutter_inappwebview` transport — **not** live backend, vendor STT/LLM, real simulator, or G2 hardware) |
| `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test` | Passed (10 test files / 73 tests passed against local mock backend via `backend/.venv`) | `localhost-integration` (mock chain, mock Telegram, offline simulated voice, mock SDK transport) |
| `npm --prefix g2-app run pack` | Passed (`evenhub pack app.json dist`, `g2-microphone` declared, `min_app_version 2.2.10`, 0 warnings) | `locally-executed` |
| `npm --prefix g2-app run simulate` | **Blocked** on headless Linux (11 desktop GTK3/WebKit2GTK-4.1/ALSA shared libraries missing; listed below) | `blocked` |
| Headless browser preview (`preview_open` / Chromium) | **Blocked** on this headless Linux host (20 Chromium/X11/NSS/ATK/ALSA shared libraries missing; no system installation performed) | `blocked` |

## Clear Distinction: Mock Transport vs. Real Simulator vs. Real Hardware

- **Offline mock transport (`tests/*.test.ts` and `?preview=1`):** Runs the real compiled `@evenrealities/even_hub_sdk@0.0.16` `EvenAppBridge` against an in-memory mock of `window.flutter_inappwebview.callHandler('evenAppMessage', ...)` and `window._listenEvenAppMessage(...)`. Proves SDK serialization, three-region `validateEvenHubPageContainer` compliance, serialized latest-state-wins upgrades, protobuf zero-value `CLICK_EVENT` handling, `audioControl` / `audioEvent.audioPcm` routing, scroll/exit ordering, state transitions, binary PCM bounds, and exact BigInt/string formatting. Does **not** prove LVGL rendering, glyph availability, BLE throughput, vendor STT/LLM latency, or physical G2 microphone cadence.
- **Desktop simulator (`@evenrealities/evenhub-simulator@0.9.5`):** Native Tauri/LVGL desktop app. Requires desktop GUI/audio libraries (macOS, Windows, or Linux with GTK3 + WebKit2GTK-4.1 + ALSA). **Milestone 5A native visual acceptance is pending Mac simulator execution.**
- **Physical Even G2 hardware:** Required to verify real optical glyph legibility, real BLE `textContainerUpgrade` responsiveness, physical temple/ring events, real G2 4-mic PCM format/frame size/cadence (required before unlocking `verifiedFormatGate`), and phone-lock/WebView lifecycle behavior.

## Milestone 4 Readiness: Provenance Separation & Connection Feedback

- **Three independent runtime axes** are explicitly separated in the UI (`index.html` / `src/main.ts`) and lens summaries (`src/flow-state.ts`):
  1. **SDK / Display Transport:** `Browser SDK Simulation (?preview=1)` vs. `Even Hub Native Bridge (SDK 0.0.16)` vs. `Native Bridge Unavailable`. Browser preview is explicitly distinguished from the native desktop simulator (`evenhub-simulator`) and physical G2 hardware.
  2. **Backend Payment Mode:** derived from the authoritative WebSocket `snapshot` (`mock` / `simulation:true` vs. `testnet-demo` / `simulation:false` vs. `unknown`). Mock `/demo/*` buttons are automatically disabled with an explanatory notice when connected to a `testnet-demo` backend.
  3. **Charge Input & Backend Voice Capability:** M2 hardcoded fallback remains the default (`hardcoded_m2`), M3 browser voice simulation (`voice_simulation`) is explicitly labelled `simulation:true`, native G2 microphone gates remain OFF by default, and backend voice capability (`snapshot.voice.live_configured`) is displayed independently of payment simulation provenance.
- **Pairing & WebSocket feedback (`src/api.ts`, `src/ws-client.ts`, `src/flow-state.ts`):**
  - `#pair-code-input` is masked (`type="password"`, `inputmode="numeric"`, `autocomplete="one-time-code"`), cleared immediately on submit, and never echoed in UI errors or logs. Session tokens are origin-scoped in `localStorage` and never displayed.
  - WebSocket origin rejection (`4403`) is distinguished from auth rejection (`4401`) so a backend `ALLOWED_ORIGINS` mismatch preserves the saved session token and gives actionable allowlist guidance instead of forcing a re-pair.
  - Offline disconnects surface close-code explanations, retry attempt/backoff countdown, a `Reconnect Now` action, and `STALE` snapshot markers.
- **Verified input mappings (unchanged & preserved):** Tap = prepare / listen / stop / confirm / dismiss; Scroll Up/Down = cycle open orders or problems (wrap) or discard `CONFIRM` draft; Double-Tap = stop active voice, discard unconfirmed draft, then open OS Exit dialog (`shutDownPageContainer(1)`, leaving persisted backend orders intact); Long-Press and Contextual Menu remain intentionally unbound.

## Supported Desktop Simulator Installation Instructions

`@evenrealities/evenhub-simulator@0.9.5` is already pinned in `g2-app/package.json` / `package-lock.json` (`@evenrealities/sim-linux-x64/bin/evenhub-simulator` on Linux x64), so no extra npm packages are needed. However, it is a native Tauri/GTK/WebKit/LVGL desktop binary and cannot run on minimal headless Linux containers without desktop shared libraries.

### Missing Shared Libraries Verified in This Headless Linux x64 Environment

Running `ldd g2-app/node_modules/@evenrealities/sim-linux-x64/bin/evenhub-simulator | grep "not found"` in this environment confirmed **11 missing shared libraries** (no system installation was performed here):

- `libgdk-3.so.0`
- `libgdk_pixbuf-2.0.so.0`
- `libcairo.so.2`
- `libgobject-2.0.so.0`
- `libglib-2.0.so.0`
- `libwebkit2gtk-4.1.so.0`
- `libgtk-3.so.0`
- `libsoup-3.0.so.0`
- `libgio-2.0.so.0`
- `libjavascriptcoregtk-4.1.so.0`
- `libasound.so.2`

### Operator Setup on a Supported Desktop Workstation

> **Important:** Run these steps only on a desktop workstation where system package installation is approved (do **not** run inside restricted headless CI/agent sandboxes).

1. **Debian / Ubuntu Linux (x64, desktop or Xvfb):**
   ```bash
   sudo apt-get update
   sudo apt-get install -y \
     libgtk-3-0 \
     libwebkit2gtk-4.1-0 \
     libsoup-3.0-0 \
     libgdk-pixbuf-2.0-0 \
     libcairo2 \
     libglib2.0-0 \
     libasound2
   ```
   Package names vary by distribution/release (including t64 variants); verify them before approving installation.
   Verify all libraries resolve (`ldd g2-app/node_modules/@evenrealities/sim-linux-x64/bin/evenhub-simulator | grep "not found"` returns empty). On a headless Linux workstation with desktop libs installed, wrap launch with `xvfb-run -a`.

2. **macOS (Apple Silicon / Intel):**
   Verify the pinned simulator package supports your macOS release/architecture. WebKit and CoreAudio are supplied by macOS; this platform was not executed here. Run `npm --prefix g2-app ci --ignore-scripts` so npm resolves the macOS optional simulator binary package.

3. **Windows (x64):**
   Verify Microsoft Edge WebView2 Runtime is installed and the pinned package supports your Windows release (not tested here), then run `npm --prefix g2-app ci --ignore-scripts`.

4. **Launching the Simulator Against Local Backend + Frontend:**
   ```bash
   # Terminal 1: run from backend/, matching the root runbook database location
   cd backend
   .venv/bin/python -m app.cli provision
   # Enter the privately displayed pairing code in the companion; do not record it
   ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173 \
     .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

   # Terminal 2: Vite dev server on 127.0.0.1:5173
   npm --prefix g2-app run dev

   # Terminal 3: Even Hub Desktop Simulator (loads non-preview "/" with real native bridge)
   ./g2-app/node_modules/.bin/evenhub-simulator http://localhost:5173 --automation-port 9898
   ```
   Verify simulator automation readiness (optional):
   ```bash
   curl -s http://127.0.0.1:9898/api/status
   ```
   When running inside `evenhub-simulator`, open `http://localhost:5173/` (without `?preview=1`) so the app connects through the simulator's native bridge rather than the browser mock transport.

### Milestone 5A Native Simulator Smoke Checklist (macOS `evenhub-simulator`)

1. **Three-region geometry & clipping:** Confirm `status` (`y24`), `primary` (`y94`), and `footer` (`y194`) render cleanly inside 576×288 with no overlap, vertical clipping, or bottom cutoff across `OFFLINE`, `IDLE`, `LISTENING` (simulated voice), `CONFIRM`, `WAITING`, `PROBLEM` (underpaid), and `PAID`.
2. **Long exact data & stacked variants:** Verify `0.000000001 GRAM`, `19.999999999 GRAM`, a 32-char `@username`, and an overpayment (`Extra ... GRAM`) stay legible and untruncated on two lines.
3. **Underpaid shortage convergence (regression check):** From `WAITING` while the 1-second countdown is ticking, submit a partial payment (`POST /demo/transactions`). Confirm the native lens immediately switches to `Payment short | MOCK` showing exact remaining & paid/total (never stuck on `WAITING`, never claiming `"Requesting remainder"`), can be dismissed/scrolled, and deterministically re-surfaces after a simulated WS drop/reconnect.
4. **Top-up `PAID` & clean teardown:** Pay the remainder to verify 4-second `PAID` transition -> `IDLE`, confirm `WAITING` tap still prepares a separate draft, and test root double-tap (`shutDownPageContainer(1)` OS exit dialog) without stale timer updates.

---

## Integrated flow verification and device gates

- **M2 localhost integration (preserved):** `TILL_RUN_INTEGRATION=1 npm --prefix g2-app test` runs [`tests/backend.integration.test.ts`](./tests/backend.integration.test.ts) against the local mock backend (requires `backend/.venv`).
- **M3 voice localhost integration (separate opt-in):** `TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test` runs [`tests/voice.backend.integration.test.ts`](./tests/voice.backend.integration.test.ts) against the integrated M3 backend voice routes using `backend/.venv`. Chain, Telegram, STT/parser, and native SDK transport remain simulated.
- **Physical G2 testing:** requires Even App >=2.2.10, paired G2 hardware, reachable HTTPS/WSS backend origin, manifest network whitelist, and physical G2 PCM cadence measurement before enabling `verifiedFormatGate` + `liveBackendConfigured`. See [M4 contracts](../docs/19-milestone-4-contracts.md), [M3 contracts](../docs/17-milestone-3-contracts.md), [M2 evidence](../docs/16-milestone-2-results.md), and [historical M1 evidence](../docs/14-integration-validation.md).

Manager integration added `snapshot.voice.live_configured` as the explicit backend microphone capability, independent of simulated payment provenance. It defaults false and does not override the local verified-format/native-hook gates. Both localhost integration flags were run together after integration; see [M3 results](../docs/18-milestone-3-results.md).

M4 manager integration: use [the consolidated setup](../docs/21-live-demo-setup.md) for testnet-demo, independently of SDK preview. [M4 results](../docs/22-milestone-4-results.md) record 56 combined frontend tests and the blocked browser/simulator gates; no visual/device pass is claimed.

Manager M5A review added tests/corrections for canceled-retry liveness, cadence during an in-flight write, full-proposal delivery before native confirmation, exit queue termination and exact deadline presentation. Combined frontend total is now 73 (71 default plus two opt-in integrations). See [M5A results and Mac sync instructions](../docs/25-milestone-5a-results.md); backend and live-service contracts remain unchanged.
