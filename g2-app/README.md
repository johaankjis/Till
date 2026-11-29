# `g2-app/` — Even Hub G2 Frontend (Milestone 5C Native Parity & Bounded Motion + M5A/M5B Design System + M3 Voice + M2 Fallback + M1 Probe)

Implements the Milestone 5C native visual parity cleanup and generation-owned bounded motion system, Milestone 5A & 5B compact three-region Even G2 576×288 glasses design system, source/mock-validated native SDK style hierarchy, and serialized SDK renderer alongside the Milestone 3 voice-to-charge frontend and Milestone 2 hardcoded fallback flow using `@evenrealities/even_hub_sdk@0.0.16`, while keeping the Milestone 1 probe API (`src/probe.ts`), probe tests (`tests/probe.mock-transport.test.ts`), [`FINDINGS.md`](./FINDINGS.md), [`audio-handoff-manifest.json`](./audio-handoff-manifest.json), and [`THIRD_PARTY_NOTICES.md`](./THIRD_PARTY_NOTICES.md) unchanged.

> **Scope & evidence notice:**
> - **Milestone 5C native visual parity & bounded motion (`docs/23-glasses-design-system.md` v1.2):**
>   - **Browser-to-native visual parity cleanup (`index.html`, `src/main.ts`):** removes browser-only bold/larger hero typography, tinted green fills/shadows, green lens borders, and dashed container guides so the companion mirror and `?preview=1` lens card share the same 576×288 model geometry (`paddingLength: 8` -> `1.3889%` horizontal padding on `primary`), uniform normal monospace typography (`font-weight: 400`, single logical scale `clamp(11px, 2.4vw, 14px)`), neutral monochrome palette, and honest requested-vs-delivered style reporting. Actual native LVGL font size/line-wrap metrics and `textColor: 2` vs `textColor: 4` brightness remain explicitly labelled **uncalibrated pending Mac `evenhub-simulator` inspection**.
>   - **SDK `0.0.16` raster image (`updateImageRawData`) deferral evidence:** `@evenrealities/even_hub_sdk@0.0.16` `ImageContainerProperty` (`width: 20..200`, `height: 20..100`) and `ImageRawDataUpdate` (`imageData?: number[] | string`) forward raw bytes/base64 directly to `callEvenApp('updateImageRawData', ...)` without specifying whether the native host expects PNG, BMP, or raw 4-bit greyscale pixel packing/headers/row stride (`README.md` only shows a placeholder `imageData: [/* grayscale bytes */]` comment and notes internal LZ4 compression). Therefore, raster checkmark bitmaps are deferred pending publisher-verified image encoding documentation and Mac simulator testing, and `[OK] PAID` + discrete text/accent sequences (`Sale complete` -> `[+] Sale complete` -> `[OK] Sale complete`) are used instead.
>   - **Generation-owned finite transition sequences & companion `Animations` toggle (`src/flow-state.ts`, `src/lens-view-model.ts`, `src/storage.ts`):** implements all 7 design v1.2 transitions (`<= 300ms`, `<= 2` decorative updates after the `t=0` authoritative render, `<= 500` bytes per `textContainerUpgrade`, `<= 2,500` bytes per transition), prioritizing the 3-step `WAITING -> PAID` sequence (`0ms` / `150ms` / `300ms`, holding steady through the 4s window without extending it). Controlled by an explicit companion `Animations` toggle (`#chk-animations-enabled`), **default OFF (`false`)** pending Mac simulator validation, persisted locally per API origin (`till.g2.animations.v1::<origin>`), never sent to the backend, and automatically overridden when OS/WebView `prefers-reduced-motion: reduce` is active.
>   - **Separated financial confirmation delivery vs. decorative frame phase (`src/sdk-bridge.ts`, `src/lens-view-model.ts`):** once the exact `t=0` `CONFIRM` proposal, action prompt, and card layout (`confirmDeliveryIdentity`) have been delivered, pending or in-flight decorative frames (`> Tap to send` at `150ms`) never block tap confirmation, whereas any new/different undelivered proposal continues to block tap confirmation until delivered.
> - **Milestone 5B compact native hierarchy & static-first delivery:** tightens vertical geometry (12px gaps, aligned effective text `x=32`, 44px bottom clearance), validates native SDK `0.0.16` `textColor`, `borderWidth`, `borderColor`, `borderRadius`, and `paddingLength` fields with automatic single-attempt plain fallback, adds compact `[TILL]` branding, `[OK] PAID` static ASCII icon, honest `* Listening` vs `Sim voice` mark, and 8-cell ASCII progress bars (`[######--]`).
> - **Default charge input mode remains M2 hardcoded `prepare_charge`** for regression and demo safety.
> - **No service keys, no env credential discovery, and no long-press/contextual-menu production bindings** (hardware input validation gate remains open).
> - **Default mode (no `?preview=1`)** waits ONLY for the real Even Hub native bridge (`window.flutter_inappwebview`) and honestly reports unavailability when opened in a regular browser rather than faking hardware.
> - **Explicit browser SDK simulation (`?preview=1`)** runs the real `@evenrealities/even_hub_sdk@0.0.16` over an explicitly labelled mock native transport with on-page Tap / Scroll / Double-Tap (OS Exit) controls, pairing UI (`POST /pair`), explicit voice simulation mode selector/text/optional labelled simulated PCM frames (`SIMULATED PCM`), and user-triggered authenticated mock demo controls (`POST /demo/transactions`, `GET /demo/messages` — zero hidden auto-payment timers). Never treat browser simulation, offline voice metrics, or mock-transport tests as physical G2 hardware, native simulator, or vendor STT/LLM latency evidence.

## Milestone 5A, 5B & 5C Three-Region Lens Architecture & Bounded Motion (`src/lens-view-model.ts`, `src/flow-state.ts`, `src/sdk-bridge.ts`)

- **Compact three-region 576×288 geometry & validated SDK `0.0.16` styles (validated via `validateEvenHubPageContainer`):**
  - `status` (`containerID: 1`): `x: 32, y: 20, w: 512, h: 36`, `paddingLength: 0`, `textColor: 2`, `borderWidth: 0`, `isEventCapture: 0` (1 line: `[TILL] | MOCK`, mode/state, or queue counter)
  - `primary` (`containerID: 2`): `x: 24, y: 68, w: 528, h: 88`, `paddingLength: 8` (effective text `x = 32`, matching `status`/`footer`), `textColor: 4`, `isEventCapture: 1` (sole input-capture container; 1–2 lines: dominant action, hero amount, handle, transcript, or shortage remainder). On `CONFIRM` (`styles.variant === 'confirm-card'`), adds a subtle native card outline (`borderWidth: 1`, `borderColor: 5`, `borderRadius: 8`, `paddingLength: 8`); all other screens use `styles.variant === 'plain'` (`borderWidth: 0`, `borderColor: 0`, `borderRadius: 0`).
  - `footer` (`containerID: 3`): `x: 32, y: 168, w: 512, h: 76`, `paddingLength: 0`, `textColor: 2`, `borderWidth: 0`, `isEventCapture: 0` (1–2 lines: daily totals, action cue, 8-cell countdown/paid progress bar, collision-safe ref, or paid/total ratio; 44px bottom clearance)
  - Omits unsupported or unverified font-size, alignment, custom-draw, `zOrderIndex`, `menuObject`, `imageObject`, and `listObject` fields.
- **Shared pure state-to-view-model (`src/lens-view-model.ts`):** drives both the native SDK renderer (`src/sdk-bridge.ts`) and the browser mirror / `?preview=1` simulated lens (`src/main.ts`, `index.html`). Uses pure printable ASCII by default, exact BigInt/string nano formatting without rounding or ambiguous truncation, explicit stacked layout variants for long exact amounts (`1` nano through `20 GRAM` / `19.999999999 GRAM`), 32-char Telegram usernames, huge daily totals, and collision-extended/full order codes. Ambiguous/unrenderable customer identities block lens `CONFIRM` (`Confirm blocked | Use phone`). Underpaid orders show exact remaining and paid/total amounts without claiming a remainder request was sent.
  - **Compact `[TILL]` brand & dominant `IDLE` hierarchy:** `status` shows `[TILL] | <MODE>`, `primary` shows the dominant action (`Tap to charge` or `Tap to speak`), and `footer` keeps daily count/total secondary.
  - **8-cell ASCII progress bars (`[######--]`, 10 chars):**
    - `WAITING`: derived from authoritative backend `created_at` and `expires_at` (`floor(clamp(remainingMs, 0, totalMs) * 8 / totalMs)`), updated on the existing `<= 1 Hz` countdown tick with zero extra timers. Omitted when timestamps are invalid/expired or when a collision-extended full-code ref requires the second footer line.
    - `PROBLEM` (underpaid shortage) & `WAITING` (dismissed underpaid): derived via exact `BigInt` integer floor division `floor((received_nano * 8n) / amount_nano)` clamped to `0..8` (so `19.999999999 / 20 GRAM` renders bucket `7`, never prematurely full). Omitted when long exact amounts/handles or collision-extended refs require both footer lines.
  - **Static ASCII state markers:** `[OK] PAID | <MODE>` and `[OK] PAID settled | <MODE>` for instant payment recognition without unverified Unicode or `imageObject` bitmaps; `* Listening | <MODE>` only when real native microphone capture is active and non-simulated (`Sim voice` remains explicitly labelled in simulation).
  - **Milestone 5C finite transition sequences (`docs/23-glasses-design-system.md` v1.2 §4):**
    - All 7 transitions render complete authoritative financial/action data at `t=0ms`, use at most `2` decorative updates within `<= 300ms`, stay within `<= 500` UTF-8 bytes per `textContainerUpgrade` and `<= 2,500` UTF-8 bytes per transition, and fall back to a single `t=0ms` static frame when companion `Animations` is OFF (default) or OS `prefers-reduced-motion: reduce` is active:
      1. `IDLE -> CONFIRM` (`idle_to_confirm`): `0ms` card rebuild + proposal + `Tap to send`; `150ms` footer decorative prompt `> Tap to send` (1 decorative update).
      2. `IDLE -> LISTENING` (`idle_to_listening`): `0ms` `Wait for ready`; `150ms` `Wait for ready [.]`; `300ms` `Wait for ready [..]` while waiting for listening ACK, immediately replaced by authoritative listening/transcript state on arrival (up to 2 decorative updates).
      3. `CONFIRM -> WAITING` (`confirm_to_waiting`): `0ms` plain rebuild + `Waiting | <MODE>` + exact amount/handle + countdown/ref/bar; `180ms` `Waiting [+] | <MODE>` order-created acknowledgement without claiming Telegram delivery (1 decorative update).
      4. `WAITING` countdown / progress refresh (`waiting_tick`): `<= 1 Hz` whole-second countdown and 8-cell bar refresh via `textContainerUpgrade` on `footer` only when changed (0 decorative timers).
      5. `WAITING -> PROBLEM` underpaid update (`underpaid_update`): `0ms` `Payment short | <MODE>` + exact remaining/received/total + 8-cell bar; `150ms` `! Payment short | <MODE>` status accent without animating money values (1 decorative update).
      6. `WAITING -> PAID` (`waiting_to_paid`, highest priority): `0ms` `[OK] PAID | <MODE>`, exact amount + `@customer`, and `Sale complete` (or ref + `Sale complete`); `150ms` footer `[+] Sale complete`; `300ms` footer `[OK] Sale complete`, then static through `4000ms` (2 decorative updates; never replays on reconnect hydration).
      7. `PAID -> IDLE / WAITING` at `4000ms` (`paid_to_target`): `4000ms` authoritative target screen; `4150ms` (`+150ms`) single settling accent (`> Tap to charge` on `IDLE` or `> Waiting | <MODE>` on `WAITING`) without extending the 4-second celebration window (1 decorative update).
    - **Generation ownership & immediate cancellation:** incrementing `motionGeneration` cancels pending decorative timers immediately on state/order/draft replacement, tap confirmation/dismissal, scroll, WS disconnect/reconnect, toggling `Animations` OFF, OS `prefers-reduced-motion: reduce`, root double-tap exit, `SYSTEM_EXIT_EVENT`, or disposal.
- **Serialized, latest-state-wins native renderer with style rebuilds, plain fallback & confirmation safety (`src/sdk-bridge.ts`):**
  - Single-flight `drainLoop()` serializes both `rebuildPageContainer` (when transitioning between `plain` and `confirm-card` border variants) and `textContainerUpgrade` (for content updates), preventing out-of-order races.
  - **Automatic single-attempt plain fallback:** if styled `createStartUpPageContainer` returns non-zero or if `rebuildPageContainer` is absent, returns `false`, or rejects, the renderer latches `styleFallbackActive = true`, preserves the last successfully delivered style, omits `textColor` on subsequent content updates and immediately falls through in the same drain iteration to `textContainerUpgrade` so critical text updates continue without a rebuild loop. An already drawn border/brightness may persist after a failed rebuild; fallback is not proof of native style reset. Plain startup can be selected through controller option `enableNativeStyles=false`.
  - **Delivered-proposal confirmation guard (separated from decorative phase):** tracks `committedConfirmDeliveryIdentity` (`draft_id`, `amount_nano`, `asset`, `@customer`, primary text, canonical action prompt, payment mode, plus `confirm-card` style delivery or active plain fallback). Native `CONFIRM` taps are blocked until the `t=0` proposal and card layout are confirmed delivered, and remain blocked whenever a new/different proposal is still in flight, but are **never** blocked by pending or in-flight decorative `CONFIRM` frames (`> Tap to send`).
  - Last-success bookkeeping updates `committedRegions`, `committedStyleVariant`, and `committedConfirmDeliveryIdentity` ONLY after confirmed bridge success, while tracking UTF-8 payload byte budgets (`lastUpgradePayloadBytes`, `maxUpgradePayloadBytes`, `totalPayloadBytes`); failed upgrades schedule bounded retries (`150ms`, max 3 attempts) cancelled immediately by newer state, double-tap exit, `SYSTEM_EXIT_EVENT`, or disposal.
  - Content-only region diffing and bounded update cadence: partial transcripts `<= 2 Hz` (`500ms`), countdown ticks `<= 1 Hz` (`1000ms`), with immediate flush for screen transitions, final transcripts, `CONFIRM`, shortage `PROBLEM`, `PAID`, and `OFFLINE`.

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
| `npm --prefix g2-app test` | Passed (84 unit/mock tests passed; 2 opt-in backend integration tests skipped by default — 8 preserved M1 probe, 23 M2 regression, 13 M3 voice, 10 M4 readiness, 12 worker M5A visual/view-model/renderer tests, 5 manager M5A race/expiry tests, 6 worker M5B style/rebuild/fallback/progress/motion tests, 1 manager last-success fallback regression, and 6 worker M5C parity/motion/scheduler/confirm-safety/budget tests) | `offline/mock-tested` (mocked WS & `flutter_inappwebview` transport — **not** live backend, vendor STT/LLM, real simulator, or G2 hardware) |
| `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test` | Passed (10 test files / 86 tests passed against local mock backend via `backend/.venv`) | `localhost-integration` (mock chain, mock Telegram, offline simulated voice, mock SDK transport) |
| `npm --prefix g2-app run pack` | Passed (`evenhub pack app.json dist`, `g2-microphone` declared, `min_app_version 2.2.10`, 0 warnings) | `locally-executed` |
| `npm --prefix g2-app run simulate` | **Blocked** on headless Linux (11 desktop GTK3/WebKit2GTK-4.1/ALSA shared libraries missing; listed below) | `blocked` |
| Headless browser preview (`preview_open` / Chromium) | **Blocked** on this headless Linux host (20 Chromium/X11/NSS/ATK/ALSA shared libraries missing; no system installation performed) | `blocked` |

## Clear Distinction: Mock Transport vs. Real Simulator vs. Real Hardware

- **Offline mock transport (`tests/*.test.ts` and `?preview=1`):** Runs the real compiled `@evenrealities/even_hub_sdk@0.0.16` `EvenAppBridge` against an in-memory mock of `window.flutter_inappwebview.callHandler('evenAppMessage', ...)` and `window._listenEvenAppMessage(...)`. Proves SDK serialization, three-region `validateEvenHubPageContainer` compliance, serialized latest-state-wins `rebuildPageContainer` + `textContainerUpgrade` upgrades, automatic single-attempt plain fallback, separated `confirmDeliveryIdentity` vs decorative frame phases, generation-owned finite motion sequences (`<= 300ms`, `<= 2` decorative updates, `<= 500B` per upgrade / `<= 2,500B` per transition), protobuf zero-value `CLICK_EVENT` handling, `audioControl` / `audioEvent.audioPcm` routing, scroll/exit ordering, state transitions, binary PCM bounds, and exact BigInt/string formatting. Does **not** prove LVGL rendering, glyph availability, BLE throughput, vendor STT/LLM latency, or physical G2 microphone cadence.
- **Desktop simulator (`@evenrealities/evenhub-simulator@0.9.5`):** Native Tauri/LVGL desktop app. Requires desktop GUI/audio libraries (macOS, Windows, or Linux with GTK3 + WebKit2GTK-4.1 + ALSA). **User Mac verification confirmed M5A screens (`IDLE`, `CONFIRM`, `WAITING`, `PROBLEM` underpaid, `OFFLINE`, and `PAID` settlement); Milestone 5B/5C compact coordinates, native `textColor` / `CONFIRM` card outline (`rebuildPageContainer`), 8-cell progress bars, and optional Milestone 5C finite transitions (`Animations` toggle ON) remain pending Mac simulator calibration.**
- **Physical Even G2 hardware:** Required to verify real optical glyph legibility, real BLE `textContainerUpgrade` / `rebuildPageContainer` responsiveness, physical temple/ring events, real G2 4-mic PCM format/frame size/cadence (required before unlocking `verifiedFormatGate`), and phone-lock/WebView lifecycle behavior.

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

### Milestone 5B & 5C Native Simulator Smoke & Calibration Checklist (macOS `evenhub-simulator`)

1. **Compact 3-region geometry, effective text alignment (`x=32`, 12px gaps) & LVGL font calibration:**
   - Confirm `status` (`32, 20, 512, 36`), `primary` (`24, 68, 528, 88`, `paddingLength: 8`), and `footer` (`32, 168, 512, 76`) render with tight vertical spacing, aligned left text column (`x=32`), and 44px bottom clearance across `OFFLINE`, `IDLE`, `LISTENING` (simulated voice), `CONFIRM`, `WAITING`, `PROBLEM` (underpaid), and `PAID`.
   - Measure actual native LVGL character count per line and vertical line height inside `evenhub-simulator` to calibrate whether `LENS_SINGLE_LINE_BUDGET = 26` and the uniform browser font scale match native line-wrap metrics.
2. **Native brightness & `CONFIRM` card outline (`rebuildPageContainer`):**
   - Check whether `textColor: 2` (`status`, `footer`) vs `textColor: 4` (`primary`) produces distinct greyscale brightness levels in the native LVGL simulator.
   - Enter `CONFIRM` and verify whether `rebuildPageContainer` renders the subtle card outline on `primary` (`borderWidth: 1, borderColor: 5, borderRadius: 8, paddingLength: 8`) and cleanly removes the border (`borderWidth: 0`) when transitioning to `WAITING` or `IDLE`, while preserving tap/scroll/double-tap capture. If the host rejects `rebuildPageContainer`, confirm `#sim-meta` reports `style fallback: content-only` with the last delivered style preserved and text updates continue via `textContainerUpgrade`.
3. **Compact `[TILL]` brand, 8-cell ASCII progress bars & `[OK] PAID` (Animations OFF default):**
   - Verify `IDLE` renders `[TILL] | MOCK`, dominant `Tap to charge`, and secondary daily totals with `Animations` unchecked (`OFF`) by default.
   - Verify `WAITING` renders the 8-cell countdown bar (`[########]`) updating at `<= 1 Hz`.
   - Submit a partial payment (`POST /demo/transactions`) and verify `PROBLEM` (`Payment short | MOCK`) renders the exact `BigInt` 8-cell paid-progress bar (`[#####---] | ...AB12CD`), never claims `"Requesting remainder"`, and deterministically re-surfaces after a WS drop/reconnect.
   - Submit the top-up payment and verify `[OK] PAID | MOCK` displays for 4 seconds and returns to `IDLE`, `WAITING` tap still prepares a separate draft, and root double-tap opens the OS exit dialog (`shutDownPageContainer(1)`).
4. **Milestone 5C bounded motion sequences (`Animations` toggled ON in companion UI):**
   - Enable `#chk-animations-enabled` in the companion UI (`http://localhost:5173/`) and verify it persists across reload for the current API origin.
   - Verify `IDLE -> CONFIRM` (`0ms` `Tap to send` -> `150ms` `> Tap to send`) and confirm a tap between `0ms` and `150ms` confirms immediately without being blocked by the pending decorative frame.
   - Verify `CONFIRM -> WAITING` (`0ms` `Waiting | MOCK` -> `180ms` `Waiting [+] | MOCK`), `WAITING -> PROBLEM` (`0ms` `Payment short | MOCK` -> `150ms` `! Payment short | MOCK`), and `WAITING -> PAID` (`0ms` `[OK] PAID | MOCK` + `Sale complete` -> `150ms` `[+] Sale complete` -> `300ms` `[OK] Sale complete`, holding steady through `4000ms` before `PAID -> IDLE` settling `> Tap to charge` at `4150ms`) render cleanly without flicker or dropped tap events.
   - Toggle `Animations` back OFF (or enable OS `prefers-reduced-motion: reduce`) during an active transition and verify remaining decorative frames cancel immediately while the static screen remains complete.

---

## Integrated flow verification and device gates

- **M2 localhost integration (preserved):** `TILL_RUN_INTEGRATION=1 npm --prefix g2-app test` runs [`tests/backend.integration.test.ts`](./tests/backend.integration.test.ts) against the local mock backend (requires `backend/.venv`).
- **M3 voice localhost integration (separate opt-in):** `TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test` runs [`tests/voice.backend.integration.test.ts`](./tests/voice.backend.integration.test.ts) against the integrated M3 backend voice routes using `backend/.venv`. Chain, Telegram, STT/parser, and native SDK transport remain simulated.
- **Physical G2 testing:** requires Even App >=2.2.10, paired G2 hardware, reachable HTTPS/WSS backend origin, manifest network whitelist, and physical G2 PCM cadence measurement before enabling `verifiedFormatGate` + `liveBackendConfigured`. See [M4 contracts](../docs/19-milestone-4-contracts.md), [M3 contracts](../docs/17-milestone-3-contracts.md), [M2 evidence](../docs/16-milestone-2-results.md), and [historical M1 evidence](../docs/14-integration-validation.md).

Manager integration added `snapshot.voice.live_configured` as the explicit backend microphone capability, independent of simulated payment provenance. It defaults false and does not override the local verified-format/native-hook gates. Both localhost integration flags were run together after integration; see [M3 results](../docs/18-milestone-3-results.md).

M4 manager integration: use [the consolidated setup](../docs/21-live-demo-setup.md) for testnet-demo, independently of SDK preview. [M4 results](../docs/22-milestone-4-results.md) record 56 combined frontend tests and the blocked browser/simulator gates; no visual/device pass is claimed.

Manager M5A review added tests/corrections for canceled-retry liveness, cadence during an in-flight write, full-proposal delivery before native confirmation, exit queue termination and exact deadline presentation. Combined frontend total in M5A was 73 (71 default plus two opt-in integrations), now 79 in M5B (77 default plus two opt-in integrations). See [M5A results and Mac sync instructions](../docs/25-milestone-5a-results.md) and [M5B handoff](../docs/26-milestone-5b-handoff.md); backend and live-service contracts remain unchanged.

M5B integration uses accepted mock-host container properties to update the SDK preview card immediately; companion mirror explicitly labels requested styles. See [M5B results and Mac smoke instructions](../docs/27-milestone-5b-results.md) for the final 80-test integration and fallback boundaries. Milestone 5C adds 6 frontend parity, transition-sequence, confirmation-safety, motion-control, and exact-formatting tests (86 combined tests: 84 default unit/mock + 2 opt-in localhost integrations); native Mac simulator visual calibration remains pending.
