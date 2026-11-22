# `g2-app/` — Even Hub G2 Frontend (Milestone 3 Voice + Milestone 2 Fallback + Milestone 1 Probe)

Implements the Milestone 3 voice-to-charge frontend and preserves the Milestone 2 hardcoded fallback flow for Even Realities G2 glasses using `@evenrealities/even_hub_sdk@0.0.16`, while keeping the Milestone 1 probe API (`src/probe.ts`), probe tests (`tests/probe.mock-transport.test.ts`), [`FINDINGS.md`](./FINDINGS.md), [`audio-handoff-manifest.json`](./audio-handoff-manifest.json), and [`THIRD_PARTY_NOTICES.md`](./THIRD_PARTY_NOTICES.md) unchanged.

> **Scope & evidence notice:**
> - **Default charge input mode remains M2 hardcoded `prepare_charge`** for regression and demo safety.
> - **No service keys, no env credential discovery, and no long-press/contextual-menu production bindings** (hardware input validation gate remains open).
> - **Default mode (no `?preview=1`)** waits ONLY for the real Even Hub native bridge (`window.flutter_inappwebview`) and honestly reports unavailability when opened in a regular browser rather than faking hardware.
> - **Explicit browser SDK simulation (`?preview=1`)** runs the real `@evenrealities/even_hub_sdk@0.0.16` over an explicitly labelled mock native transport with on-page Tap / Scroll / Double-Tap (OS Exit) controls, pairing UI (`POST /pair`), explicit voice simulation mode selector/text/optional labelled simulated PCM frames (`SIMULATED PCM`), and user-triggered authenticated mock demo controls (`POST /demo/transactions`, `GET /demo/messages` — zero hidden auto-payment timers). Never treat browser simulation, offline voice metrics, or mock-transport tests as physical G2 hardware, native simulator, or vendor STT/LLM latency evidence.

## Milestone 3 Voice & Milestone 2 Runtime Flow

- **API origin (`VITE_API_BASE_URL`):** public origin only, defaults to `http://127.0.0.1:8000` (derives `ws://127.0.0.1:8000/ws`, or `wss://.../ws` for `https://`). No query-string tokens or service keys.
- **Dev server:** binds `127.0.0.1:5173` (`localhost`) by default (`vite.config.ts`). For LAN sideloading on a paired phone, explicitly pass `--host` and supply a reachable backend origin / manifest whitelist rather than phone loopback.
- **Session persistence:** `POST /pair` exchanges a 6-digit pairing code for an opaque session token persisted in `localStorage` scoped strictly by API origin (`till.g2.session.v1::<origin>`), never logged.
- **WebSocket `/ws`:** sends `{"type":"authenticate","token":"..."}` as the first frame before any commands; reconnects with bounded backoff using the same unexpired token, stops active recording and discards unfinished transient voice state and unconfirmed drafts on disconnect, hydrates without replaying old 4-second `PAID` celebrations, and surfaces static recognizable settled `PAID` state when a selected order settles while offline.
- **Voice commands & events (`docs/17-milestone-3-contracts.md`):**
  - **Simulated preview (`voice_simulation` in `?preview=1`):** Tap sends `{type:'listen_start', simulation:true, simulation_text, audio_format}`, waits for `{type:'listening', voice_id, simulation}` ACK, optionally sends explicitly labelled simulated PCM binary frames (`<= 64,000` bytes/frame, even byte alignment), shows partial/final `transcript` on `LISTENING`, and next Tap sends `listen_stop` -> `processing` -> voice-scoped `confirm` (or `error` with `stage:'voice'` for repeat recovery).
  - **Native G2 microphone (`voice_native`):** Uses verified SDK `bridge.audioControl(true, AudioInputSource.Glasses)` and `event.audioEvent.audioPcm` (`app.json` declares `g2-microphone`), strictly bounded (`<= 64,000` bytes/frame, even alignment, `<= 960,000` bytes / 30 s, 1.5 s PCM silence-after-speech stop) and stopped via `audioControl(false)` on next tap, silence/cap, error, disconnect, `SYSTEM_EXIT_EVENT`, or double-tap. Remains **gated OFF by default** (`verifiedFormatGate=false`, `liveBackendConfigured=false`) because physical G2 PCM format/cadence is unverified, and requires explicit backend voice capability (`snapshot.voice.live_configured === true`) and a non-simulated listening acknowledgement (`listening.simulation === false`), independently of payment simulation provenance without faking speech from a real mic.
  - **Confirmation, stale filtering & snapshot protection:** Reuses exact M2 explicit one-shot `confirm` with durable `draft_id` (same `draft_id` on retry) and `discard_draft` for cancellation/correction. Background snapshots (including background `PAID` or `PROBLEM` updates) never clobber active `LISTENING` / `processing` / `CONFIRM` UI; stale `voice_id` frames are ignored.
  - **Double-tap exit:** Root `DOUBLE_CLICK_EVENT` stops active recording and sends `discard_draft` FIRST, then calls `shutDownPageContainer(1)` (never cancels persisted backend orders).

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
| `npm --prefix g2-app ci --ignore-scripts` | Passed (locked install) | `locally-executed` |
| `npm --prefix g2-app run typecheck` | Passed (`tsc --noEmit`) | `locally-executed` |
| `npm --prefix g2-app run build` | Passed (`dist/` built with Vite 8.3.8) | `locally-executed` |
| `npm --prefix g2-app test` | Passed (44 unit/mock tests passed; 2 opt-in backend integration tests skipped by default, including all 8 preserved M1 probe tests and 23 M2 regression tests) | `offline/mock-tested` (mocked WS & `flutter_inappwebview` transport — **not** live backend, vendor STT/LLM, real simulator, or G2 hardware) |
| `npm --prefix g2-app run pack` | Passed (`evenhub pack app.json dist`, `g2-microphone` declared, `min_app_version 2.2.10`, 0 warnings) | `locally-executed` |
| `npm --prefix g2-app run simulate` | **Blocked** on headless Linux (`libgdk-3.so.0` and desktop GTK3/WebKit2GTK-4.1/ALSA shared libraries missing) | `blocked` |

## Clear Distinction: Mock Transport vs. Real Simulator vs. Real Hardware

- **Offline mock transport (`tests/*.test.ts` and `?preview=1`):** Runs the real compiled `@evenrealities/even_hub_sdk@0.0.16` `EvenAppBridge` against an in-memory mock of `window.flutter_inappwebview.callHandler('evenAppMessage', ...)` and `window._listenEvenAppMessage(...)`. Proves SDK serialization, protobuf zero-value `CLICK_EVENT` handling, `audioControl` / `audioEvent.audioPcm` routing, scroll/exit ordering, state transitions, binary PCM bounds, and exact BigInt/string formatting. Does **not** prove LVGL rendering, glyph availability, BLE throughput, vendor STT/LLM latency, or physical G2 microphone cadence.
- **Desktop simulator (`@evenrealities/evenhub-simulator@0.9.5`):** Native Tauri/LVGL desktop app. Requires desktop GUI/audio libraries (macOS, Windows, or Linux with GTK3 + WebKit2GTK-4.1 + ALSA).
- **Physical Even G2 hardware:** Required to verify real optical glyph legibility, real BLE `textContainerUpgrade` responsiveness, physical temple/ring events, real G2 4-mic PCM format/frame size/cadence (required before unlocking `verifiedFormatGate`), and phone-lock/WebView lifecycle behavior.

---

## Integrated flow verification and device gates

- **M2 localhost integration (preserved):** `TILL_RUN_INTEGRATION=1 npm --prefix g2-app test` runs [`tests/backend.integration.test.ts`](./tests/backend.integration.test.ts) against the local mock backend (requires `backend/.venv`).
- **M3 voice localhost integration (separate opt-in):** `TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test` runs [`tests/voice.backend.integration.test.ts`](./tests/voice.backend.integration.test.ts) against the integrated M3 backend voice routes using `backend/.venv` (passed in the manager checkout). Chain, Telegram, STT/parser, and native SDK transport remain simulated.
- **Desktop simulator:** start backend and Vite on loopback, then run `./g2-app/node_modules/.bin/evenhub-simulator http://localhost:5173 --automation-port 9898` on a desktop host with GTK/WebKit/ALSA support.
- **Physical G2 testing:** requires Even App >=2.2.10, paired G2 hardware, reachable HTTPS/WSS backend origin, manifest network whitelist, and physical G2 PCM cadence measurement before enabling `verifiedFormatGate` + `liveBackendConfigured`. See [M3 contracts](../docs/17-milestone-3-contracts.md), [M2 evidence](../docs/16-milestone-2-results.md), and [historical M1 evidence](../docs/14-integration-validation.md).

Manager integration added `snapshot.voice.live_configured` as the explicit backend microphone capability, independent of simulated payment provenance. It defaults false and does not override the local verified-format/native-hook gates. Both localhost integration flags were run together after integration; see [M3 results](../docs/18-milestone-3-results.md).
