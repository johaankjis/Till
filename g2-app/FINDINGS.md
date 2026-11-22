# Milestone 1 — Assignment A: Even Hub G2 External-Integration Probe Findings

- **Owned scope:** `g2-app/` only (probe scaffold, offline mock-transport tests, audio handoff manifest, and documentation; no production payment screens or backend/voice implementation).
- **Retrieval date:** `2026-11-22`
- **Host environment:** Linux `x86_64` (`6.18.9`), Node `v24.22.2`, npm `11.19.1`, headless container (no X11/Wayland display, no GTK3/WebKit2GTK/ALSA desktop libraries).
- **Baseline commit verified before edits:** `c8268b2460356904c1e17ceeb36ca3b7a29e5c59` (branch `t3/probe-g2-sdk`).

---

## 1. Official Publisher Provenance & Pinned Versions

Community repositories (e.g., `pangoleen/awesome-even-realities-g2`) were **not** trusted as templates. All packages and starter templates come directly from Even Realities' official npm scope (`@evenrealities/*`, maintainers `whiskee.chen@evenrealities.com` and `carson.zhu@evenrealities.com`) and official GitHub organization (`github.com/even-realities`, linked by `hub.evenrealities.com` official docs).

| Artifact | Source URL | Retrieval Date | Exact Version / Commit | Evidence Method | Status |
|---|---|---|---|---|---|
| Official starter templates repo (`minimal/`, `asr/`) | `https://github.com/even-realities/evenhub-templates` | 2026-11-22 | `8cb01354f5ee914c5fab97d06e6d13b28eeb5815` (2026-08-07, MIT) | Shallow `git clone` & file inspection + GitHub API org/repo check + `hub.evenrealities.com` search cross-check | `source-inspected` |
| Even Hub TypeScript SDK | `https://registry.npmjs.org/@evenrealities/even_hub_sdk/-/even_hub_sdk-0.0.16.tgz` | 2026-11-22 | `0.0.16` (shasum `69991d85afcb3b007fbe249d5164c7b960430e28`, `minAppVersion: "2.2.10"`, `engines.node: "^20.0.0 \|\| >=22.0.0"`) | `npm view`, local `npm install`/`npm ci`, `dist/index.d.ts` inspection, Vitest mock-transport tests | `offline/mock-tested` |
| Even Hub CLI | `https://registry.npmjs.org/@evenrealities/evenhub-cli/-/evenhub-cli-0.2.0.tgz` | 2026-11-22 | `0.2.0` (shasum `c72f576a597fbb81481cbd7e6fe01c2343cded83`, `engines.node: "^20.17.0 \|\| ^22.13.0 \|\| >=23.5.0"`) | `npm view`, local install, executed `--version`, `--help`, `pack`, `qr` | `locally-executed` (local CLI commands; portal login/upload not attempted) |
| Even Hub Simulator | `https://registry.npmjs.org/@evenrealities/evenhub-simulator/-/evenhub-simulator-0.9.5.tgz` | 2026-11-22 | `0.9.5` (`gitHead: 68be23d7c743141bad2dd832b298c2919f1a2415`, optional native pkg `@evenrealities/sim-linux-x64@0.9.5`) | `npm view`, `README.md` inspection, attempted binary execution & `ldd` shared-library audit | `blocked` (runtime execution); `source-inspected` (README/spec) |
| Even Hub Developer Portal Docs | `https://hub.evenrealities.com/docs/get-started/overview` | 2026-11-22 | Live web index (`2026-11-22`) | Direct HTTP GET returned `403`; corroborated via web search index of `hub.evenrealities.com` | `source-inspected` (direct fetch `blocked` by HTTP 403) |
| Build & test devDependencies | `g2-app/package.json` & `g2-app/package-lock.json` | 2026-11-22 | `vite@5.4.21`, `typescript@5.7.3`, `vitest@3.2.7` | Pinned exact versions aligned with `minimal/package.json` (`vite ^5.4.0`, `typescript ^5.7.0`) and `even_hub_sdk@0.0.16` devDeps (`typescript ^5.7.3`, `vitest ^3.0.2`) | `locally-executed` (local build/typecheck/tests) |

Notes on GitHub org verification: `https://api.github.com/orgs/even-realities` returns `login: "even-realities"`, `name: "Even Realities"`, `blog: "evenrealities.com"`, `is_verified: false` (GitHub domain-badge flag), while official `hub.evenrealities.com` documentation explicitly directs developers to `npx degit even-realities/evenhub-templates/minimal` and `even-realities/evenhub-templates/asr`.

---

## 2. SDK `0.0.16` API, Wire Protocol, Display & Input Findings

All SDK checks below were verified directly against the installed `@evenrealities/even_hub_sdk@0.0.16` (`dist/index.d.ts` and compiled `dist/index.js`) and exercised via `tests/probe.mock-transport.test.ts` over a mocked `window.flutter_inappwebview` transport.

| Finding | Source & Exact Lines | Evidence Method | Status |
|---|---|---|---|
| **Bridge wire transport:** Outbound calls invoke `window.flutter_inappwebview.callHandler('evenAppMessage', JSON.stringify({ type: 'call_even_app_method', method, data }))`. Inbound host pushes invoke `window._listenEvenAppMessage({ type: 'listen_even_app_data', method: 'evenHubEvent', data: { type, jsonData } })`. | `even_hub_sdk@0.0.16` `dist/index.d.ts:1243-1274`, `tests/probe.mock-transport.test.ts` | `source-inspected` + `offline/mock-tested` | `offline/mock-tested` |
| **Shadow-timers side effect:** `even_hub_sdk@0.0.16` declares `"sideEffects": ["./src/shadow-timers.ts", "./dist/index.js", "./dist/index.cjs"]` and binds `window.setTimeout` / `clearTimeout` / `setInterval` / `clearInterval` on module load. Headless Node test harnesses must expose timer functions on `window`. | `even_hub_sdk@0.0.16` `package.json`, runtime import probe | `offline/mock-tested` | `offline/mock-tested` |
| **Protobuf zero-value `CLICK_EVENT` omission trap (confirmed still active in `0.0.16`):** `OsEventTypeList.CLICK_EVENT === 0`. Because protobuf omits zero-valued fields on the wire, a single tap arrives as `{ sysEvent: { eventSource: 1, eventType: undefined } }`. `evenHubEventFromJson` preserves `eventType: undefined`. Handlers MUST default `undefined` to `CLICK_EVENT` **only inside** a non-null envelope check (`eventTypeOf(event.sysEvent)`), never via `event.sysEvent?.eventType ?? CLICK_EVENT`, or every `audioEvent` frame will fire the tap handler. | `evenhub-templates@8cb01354` `minimal/src/main.ts:34-45`, `asr/src/main.ts:118-129`; `even_hub_sdk@0.0.16` `dist/index.d.ts:870-884`; `tests/probe.mock-transport.test.ts` | `source-inspected` + `offline/mock-tested` | `offline/mock-tested` |
| **Display canvas & container limits:** Dual `576 × 288` monochrome 4-bit green micro-LED. `CreateStartUpPageContainer` / `RebuildPageContainer` allow `containerTotalNum` 1–12 (`textObject` max 8, `imageObject` max 4), optional `menuObject` (max 10 items, 32 UTF-8 byte label limit), and optional `zOrderIndex` (all-or-none, unique). Text brightness `textColor` is validated locally in SDK `0.0.16` to `0..4`. | `even_hub_sdk@0.0.16` `dist/index.d.ts:410-438, 515-541, 660-700, 791-863, 1123-1152`; `evenhub-simulator@0.9.5` `README.md:198-225` | `source-inspected` + `offline/mock-tested` | `offline/mock-tested` (hardware rendering `blocked`) |
| **Text size & BLE refresh limits:** Simulator v0.7.1 enforces a **999-byte text container limit** to match firmware (`README.md:224`). Official `asr/src/main.ts:60,71-72` debounces `textContainerUpgrade` writes to **120 ms** ("BLE render queue is slow") and trims display text to the last **240 characters** for default font fit. `textContainerUpgrade` performs flicker-free in-place updates; `rebuildPageContainer` flickers on hardware. | `evenhub-templates@8cb01354` `asr/src/main.ts:47-61, 71-72`; `evenhub-simulator@0.9.5` `README.md:218-225`; `hub.evenrealities.com` docs | `source-inspected` | `source-inspected` (live hardware timing `blocked`) |
| **Default `audioControl` source in SDK `0.0.16`:** Calling `bridge.audioControl(true)` or `bridge.audioControl(false)` without a second argument always serializes `"source": "glasses"` (`AudioInputSource.Glasses`). | `even_hub_sdk@0.0.16` `dist/index.d.ts:257-260, 1413-1428`; `tests/probe.mock-transport.test.ts` | `offline/mock-tested` | `offline/mock-tested` |
| **CRITICAL UX / QA CONFLICT WITH `docs/07-glasses-ui.md`:** `docs/07-glasses-ui.md` maps `Double tap` to app actions (`today's total`, `discard draft`, `cancel selected full code`, `return to idle`). However, Even Hub official templates (`minimal/src/main.ts:50-62`, `asr/src/main.ts:134-149`) and App Submission & QA Guidelines (direct manager GET now succeeded) state that root-page `DOUBLE_CLICK_EVENT` **must** invoke `bridge.shutDownPageContainer(1)` (showing the OS exit-confirmation dialog), or open an exit menu whose Exit item calls `shutDownPageContainer(1)` — the directly fetched guideline confirms the required system exit flow and rejection criteria. The worker initially received 403; the manager later fetched the full page (updated 2026-10-09). No actual portal review/submission was performed. SDK `0.0.16` provides `LONG_PRESS_EVENT` (`9`), `LONG_PRESS_RELEASE_EVENT` (`10`), and `MenuContainerProperty` (`menuObject` / `menuItemClickEvent`) as official alternatives to evaluate before Milestone 2. | `evenhub-templates@8cb01354` `minimal/src/main.ts:47-62`, `asr/src/main.ts:131-149`; `even_hub_sdk@0.0.16` `dist/index.d.ts:514-554, 880-883, 1154-1169`; `https://hub.evenrealities.com/docs/ship/app-submission` | `source-inspected` | `source-inspected`; root double-tap exit and an action menu approved, hardware gate remains |
| **Glyph support (`·`, `…`, `→`):** Simulator v0.7.0 enables `LV_USE_FONT_PLACEHOLDER` with the `g2` lvgl feature for unknown glyphs (`README.md:234-236`). Whether `·`, `…`, and `→` (used in `docs/07-glasses-ui.md`) render cleanly on G2 firmware font vs placeholder boxes is **unverified** until run on simulator and real G2 hardware. | `evenhub-simulator@0.9.5` `README.md:79-84, 234-236`; `g2-app/src/probe.ts` glyph probe page | `source-inspected` | `blocked` (needs simulator/hardware visual check) |
| **Android WebView background/lock suspension:** Directly fetched lifecycle docs state Android WebView may be suspended under memory pressure; audio stops **if suspended**, rather than on every lock. iOS WebView state survives per the docs. QR Local Testing and Beta Testing have different lock behavior; validate locked-phone operation in Beta. | `https://hub.evenrealities.com/docs/build/background-lifecycle` (updated 2026-06-22) | `source-inspected` | `source-inspected` (real phone lock test `blocked`) |
| **Compiled SDK obfuscation:** `even_hub_sdk@0.0.16` compiles `dist/index.js` / `dist/index.cjs` through `javascript-obfuscator@4.1.0` (`package.json`), so TypeScript types (`dist/index.d.ts`) and runtime black-box tests are the primary inspection surfaces. | `even_hub_sdk@0.0.16` `package.json`, `dist/index.js` | `source-inspected` | `source-inspected` |

---

## 3. Official ASR Template Audit (`even-realities/evenhub-templates/asr`)

Inspected from `https://github.com/even-realities/evenhub-templates` at commit `8cb01354f5ee914c5fab97d06e6d13b28eeb5815` (retrieved `2026-11-22`).

### Source-Line Inventory

| File & Lines | Observed Behavior / API |
|---|---|
| `asr/app.json:9-11` | Declares `"permissions": [{ "name": "g2-microphone", "desc": "Capture audio from the glasses mic for live transcription." }]`. Intentionally omits `"network"` permission because `evenhub pack` rejects an empty `whitelist` array (`asr/README.md:43-49`, `asr/src/asr/stt.ts:20-23`). |
| `asr/package.json:13-21` | Template specifies `@evenrealities/even_hub_sdk: ^0.0.10`, `@evenrealities/evenhub-cli: ^0.1.12`, `@evenrealities/evenhub-simulator: ^0.7.2`, `typescript: ^5.7.0`, `vite: ^5.4.0`. |
| `asr/src/main.ts:19-41` | Awaits `waitForEvenAppBridge()`, creates a single `576×288` `TextContainerProperty` (`containerID: 1`, `isEventCapture: 1`) via `createStartUpPageContainer(...)`, checking `created !== 0`. |
| `asr/src/main.ts:47-61` | Debounces `bridge.textContainerUpgrade(...)` to **120 ms** due to BLE render queue throughput. |
| `asr/src/main.ts:65-91` | Calls `startSttStream(...)` (blank stub throws by design) and, only if `stt` initializes, calls `await bridge.audioControl(true)` to open the G2 mic. Note: opens mic immediately at startup rather than push-to-talk. |
| `asr/src/main.ts:97-107` | Single tap (`toggleMic`) calls `bridge.audioControl(micOn)` to pause/resume PCM delivery while leaving the STT client open; warns that providers closing idle streams require explicit teardown/reopen. |
| `asr/src/main.ts:110-116, 161` | `cleanup()` calls `bridge.audioControl(false)`, `stt?.close()`, `unsubscribe()` on `SYSTEM_EXIT_EVENT`, `ABNORMAL_EXIT_EVENT`, or `window` `beforeunload`. |
| `asr/src/main.ts:126-159` | Inside `bridge.onEvenHubEvent(event => ...)`: reads `const pcm = event.audioEvent?.audioPcm` (L140-141) and forwards `Uint8Array` directly to `stt.sendPcm(pcm)`. Uses guarded `eventTypeOf()` (L126-129) so `audioEvent` frames never trigger `CLICK_EVENT`. Checks `DOUBLE_CLICK_EVENT` (L146-149) before `CLICK_EVENT` (L151-154). |
| `asr/src/asr/stt.ts:3-4, 32-45` | Documents `"The G2 mic emits PCM s16le @ 16 kHz, mono via bridge.audioControl(true). Each onEvenHubEvent callback with audioEvent.audioPcm delivers a chunk."` Exports `SttClient { sendPcm(chunk: Uint8Array): void; close(): void }`. `startSttStream` throws `'STT provider not implemented...'`. |
| `asr/README.md:38, 53-56` | Confirms PCM s16le @ 16 kHz mono via `event.audioEvent.audioPcm` (`Uint8Array`), 120 ms render debounce, 240-character display trim, and double-tap → `shutDownPageContainer(1)`. |

### ASR Template Limitations & Unknowns

1. **Real G2 hardware frame duration / byte count is NOT specified** in `asr/src/main.ts`, `asr/src/asr/stt.ts`, `asr/README.md`, or `even_hub_sdk@0.0.16` `dist/index.d.ts`. Only `@evenrealities/evenhub-simulator@0.9.5` `README.md:111-115` specifies a chunk size (**100 ms / 3,200 bytes / 1,600 samples**). Real G2 hardware chunk cadence/size MUST remain recorded as **`unknown`** in `audio-handoff-manifest.json` until measured on physical G2 hardware.
2. **STT API key anti-pattern in template:** `asr/src/main.ts:13` reads `import.meta.env.VITE_STT_API_KEY` directly in the client WebView. Per Till's Milestone 0 architecture contract (`docs/02-architecture.md`, `docs/08-api-reference.md`), Till must **never** embed STT credentials in `g2-app/`; G2 audio must stream over Till's authenticated backend WebSocket (`/ws`).
3. **No desktop browser mic fallback:** Desktop `navigator.mediaDevices.getUserMedia` is NOT equivalent to Even Hub `bridge.audioControl(true, AudioInputSource.Glasses)` (BLE/native decode pipeline, `direction`, `speakerRole`, real G2 4-mic array). Do not substitute desktop browser audio as G2 mic evidence.
4. **Network whitelist requirement:** When Till's production `g2-app/` connects to the backend HTTPS/WSS origin, `app.json` must include `{ "name": "network", "desc": "...", "whitelist": ["https://<host>", "wss://<host>"] }` with a non-empty whitelist, or `evenhub pack` will reject it.

See `g2-app/audio-handoff-manifest.json` for the machine-readable handoff contract.

---

## 4. Simulator (`0.9.5`) & CLI (`0.2.0`) Compatibility Audit

### What Actually Ran in This Environment

| Check / Command | Scope | Result | Classification |
|---|---|---|---|
| `npm ci` (after lockfile generation) | `g2-app/` pinned lockfile (`Node v24.22.2`, `npm 11.19.1`) | Passed (exit 0); benign npm 11 `allowScripts` notice for `esbuild@0.21.5` (uses prebuilt `@esbuild/linux-x64`) | `locally-executed` (local toolchain) |
| `npm run typecheck` (`tsc --noEmit`) | `g2-app/src` + `g2-app/tests` | Passed (exit 0, 0 errors) | `locally-executed` (local toolchain) |
| `npm run build` (`tsc --noEmit && vite build`) | Production bundle (`dist/index.html` 1.30 kB, `dist/assets/index-*.js` 86.04 kB) | Passed (exit 0) | `locally-executed` (local toolchain) |
| `npm test` (`vitest run`) | 8 tests in `tests/probe.mock-transport.test.ts` against real `@evenrealities/even_hub_sdk@0.0.16` over mock `flutter_inappwebview` | Passed (8/8 tests, exit 0) | `offline/mock-tested` (NOT real simulator or hardware) |
| `./node_modules/.bin/evenhub --version` | `@evenrealities/evenhub-cli@0.2.0` | `0.2.0` (exit 0) | `locally-executed` |
| `./node_modules/.bin/evenhub pack app.json dist -o probe.ehpk --json` | `.ehpk` WASM packaging & npm `minAppVersion` check | Passed (exit 0): `{"size":36940,"package_id":"com.till.g2probe","version":"0.1.0","min_app_version":"2.2.10","warnings":[],"ok":true}` | `locally-executed` (local packaging + npm version lookup) |
| `XDG_CONFIG_HOME=<scratch> ./node_modules/.bin/evenhub qr --url http://127.0.0.1:5173 --json` | Dev-server QR generator | Passed (exit 0): `{"url":"http://127.0.0.1:5173","ok":true}` | `locally-executed` |
| `./node_modules/.bin/evenhub-simulator --help` | `@evenrealities/evenhub-simulator@0.9.5` (`@evenrealities/sim-linux-x64@0.9.5`) | **FAILED (exit 127):** `error while loading shared libraries: libgdk-3.so.0: cannot open shared object file: No such file or directory` | `blocked` |

### Exact Missing Shared Libraries for Linux x64 Simulator (`ldd` Output)

`@evenrealities/sim-linux-x64@0.9.5` ships a native Tauri / GTK3 / WebKit2GTK-4.1 / ALSA desktop executable (`node_modules/@evenrealities/sim-linux-x64/bin/evenhub-simulator`). `ldd` reported 11 missing system shared libraries in this container:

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

Per probe boundaries (no global/system installs), system packages were **not** installed. Simulator rendering, LVGL glyph output, touch input dispatch, and simulator audio events remain **`blocked`** in this headless container.

### Simulator Automation API Note (For Desktop/Manager Runs)

`evenhub-simulator@0.9.5` (`README.md:134-166`) includes a built-in HTTP automation API (`--automation-port <PORT>`, base URL `http://127.0.0.1:<PORT>`) with:
- `GET /api/ping` (`pong`)
- `GET /api/screenshot/glasses` (`576×288` RGBA PNG of LVGL framebuffer)
- `GET /api/screenshot/webview` (native WebView PNG)
- `GET /api/console?since_id=<N>` / `DELETE /api/console`
- `POST /api/input` (`{"action":"up"|"down"|"click"|"double_click"|"long_press"|"long_press_release"|"context_menu"}`)

Note: Simulator `README.md:105` explicitly warns that **device status events are not emitted** (profiles/status are hardcoded), **display font/list behavior can differ from hardware**, and **image size limits are not strictly enforced**.

### Toolchain Hygiene Observations

- `npm install` reported `5 vulnerabilities (2 moderate, 1 high, 2 critical)` inside transitive dev dependencies (`vite@5.4.21` / `esbuild` / `vitest` tree inherited from aligning with official `minimal` template's `vite ^5.4.0`). Before Milestone 2 production work, evaluate upgrading Vite/Vitest to current patched major releases and re-verifying against `@evenrealities/even_hub_sdk@0.0.16` and `evenhub pack`.
- `npm 11` emitted `npm warn install-scripts` for `esbuild@0.21.5`; `vite` and `vitest` worked without running that script because `@esbuild/linux-x64` was installed directly.

---

## 5. Unresolved Blockers & Manual Verification Checklist (Manager Handoff)

1. **Desktop Simulator Run (`blocked` in headless Linux container):**
   - **Prerequisite:** macOS, Windows, or Linux desktop host with GTK3 + WebKit2GTK-4.1 + ALSA (and display server / Xvfb) + the tested Node 24.22.2/npm 11.19.1 pair (or separately verify every pinned package engine before selecting another runtime).
   - **Procedure:** See `g2-app/README.md` ("Desktop Simulator Verification Procedure").
   - **Verify:**
     - `createStartUpPageContainer` returns `0` (`success`) and renders `576×288` text container.
     - Single click increments `Taps`, scroll up/down cycles probe pages, double click invokes `shutDownPageContainer(1)`.
     - Capture `GET /api/screenshot/glasses` on Page 2 (`Glyph probe`) to verify whether `·` (`U+00B7`) and `…` (`U+2026`) render properly or show LVGL placeholder boxes (if placeholders appear, switch `docs/07-glasses-ui.md` to ASCII fallbacks `.` / `...` / `->`).
2. **Physical Even G2 Hardware & Companion App Verification (`blocked` — manual device step):**
   - **Prerequisites:** Physical Even Realities G2 glasses, phone with Even App `>= 2.2.10` (SDK `0.0.16` floor), developer mode enabled in Even App, LAN reachability (or HTTPS/WSS tunnel) between dev host and phone.
   - **Procedure:** See `g2-app/README.md` ("Physical G2 Hardware Sideloading Procedure").
   - **Verify:**
     - `evenhub qr --url http://<LAN-IP>:5173` loads `g2-app/` on paired G2 glasses.
     - Confirm actual glyph rendering (`·`, `…`, `->`), line wrapping, and 3-line readability on physical micro-LED optics.
     - Confirm real G2 microphone frame shape on physical hardware (in a dedicated mic-enabled check with `g2-microphone` in `app.json` and `bridge.audioControl(true, AudioInputSource.Glasses)`): record actual `audioPcm.byteLength`, arrival cadence (ms), `source`, `direction`, and `speakerRole`, then update `audio-handoff-manifest.json` (`real_g2_hardware`) from `unknown` to `locally-executed`.
     - Confirm phone-lock and foreground/background WebView behavior (`FOREGROUND_ENTER_EVENT`, `FOREGROUND_EXIT_EVENT`, WebSocket disconnect/reconnect, and audio capture suspension).
     - Confirm real temple vs Even R1 ring (`EventSourceType`) tap/scroll/double-tap/long-press delivery.
3. **Even Hub Portal Account & Packaging Prerequisites (credential-dependent — NOT executed):**
   - `evenhub login`, `evenhub create`, `evenhub upload`, and beta-channel testing (`shutDownPageContainer(1)` system exit dialog only renders on real installs / Beta builds per official docs) require an Even Realities developer account and interactive login.
   - Confirm final `package_id` availability (`evenhub pack --check` after login) and `24×24` `#F4F4F4`/transparent 2×2-block-aligned PNG icon before portal upload (`evenhub-cli@0.2.0` `README.md:266-282`).
4. **Milestone 0 → Milestone 2 Input Contract Decision (for Manager):**
   - The user approved root double-tap exit and an explicit action menu; see `docs/07-glasses-ui.md`. This resolves the design conflict between `docs/07-glasses-ui.md` (in-app double-tap actions) and the pinned template exit convention and directly verified QA guidance (root-page double-tap → `shutDownPageContainer(1)`). Candidate options enabled by SDK `0.0.16`: move exit to an explicit OS contextual menu (`MenuContainerProperty`) or remap Till secondary actions to `LONG_PRESS_EVENT` / contextual menu items while keeping root double-tap compliant with QA.

## Manager review clarification

The manager reran typecheck, build, all eight mock-transport tests and local packaging successfully, and reproduced the missing-library simulator failure. Local CLI execution is labelled `locally-executed` above; it is not a live simulator/device result. The manager subsequently fetched full QA and background pages directly: source evidence now confirms the system-exit rule and corrects Android behavior to conditional suspension. Physical device and portal review outcomes remain untested; see `docs/14-integration-validation.md` for follow-up evidence.
