# 22. Milestone 4 live-readiness results

Evidence date: 2026-11-22. Integration branch: `milestone-4/live-testnet-readiness`. User base `milestone-3/voice-to-charge` at `5a7f2fd92f0d798ab415a5d6476dbe01ca9474d6` was verified clean. Shared worker base: `ad4a893e8f5422274a2cbcf0590433ecfe9d438f`. Implementation reference: `89fa74c8159d500fb0503f47921709ac81187c09`; final documentation/integration SHA is recorded in the manager handback. M3/default branches and original baseline `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d` are preserved. Probes, fixtures and dependency locks are unchanged.

**Outcome:** live testnet operation is prepared behind explicit operator gates, while the original offline fallback still passes. No live service/paid API/wallet/tunnel/system-installation gate was crossed. Actual live demo acceptance remains pending. Browser rendering is blocked on this host; HTTP/DOM delivery and mocked client tests are not visual verification.

## Worker provenance

T3 catalogue and completed runtime metadata verified the requested instances/models. All workers used T3-created isolated worktrees and committed only owned paths. Codex owned shared interfaces, explicit live application composition, authenticated routing, integration/regression review and the consolidated setup checklist. No extra workers, substitutions, Fable, push, deployment or default-branch merge.

| Ownership | Actual provider / model | Worktree / branch | Source commit | Accepted integration commit |
|---|---|---|---|---|
| Reliability/configuration | `claudeAgent` / `claude-opus-5-5` | `/home/node/.t3/worktrees/Till/t3-42cdc4fa`, `t3/m4-config-readiness` | `39e95b3d22973e778de19d25198ed3c5bc978f36` | `1d27fb23112f0a2adf3f98af3d1879fa0ffcc129` |
| External adapter readiness | `opencode` / `openrouter/z-ai/glm-5.3` (OpenRouter runtime `z-ai/glm-5.3`) | `/home/node/.t3/worktrees/Till/t3-5151643a`, `t3/live-checks-readiness` | `34633aafe4c4d95460de92aa74d138ad869fbaf5` | `69933f27d8323c29844deb30ad19d4def896369e` |
| G2 companion | `antigravity` / `gemini-4-neon` | `/home/node/.t3/worktrees/Till/t3-9600f0df`, `t3/pairing-feedback-preview` | `43032a372e1255be5f4f655e9789d6608d00f100` | `5a9c58ecd8dbc9ee1adace196bf84f261a7e21e6` |

Threads:

- Reliability: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A614ea9c8-bc55-4b5b-8e7c-ec0b94fa0241%3Adelegate-task%3Af4190089-caef-48fb-b8fe-cbf72b88f493>
- Adapters: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A614ea9c8-bc55-4b5b-8e7c-ec0b94fa0241%3Adelegate-task%3A97bd33ca-c841-4991-a5cb-4e0eb16883ad>
- G2: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3A614ea9c8-bc55-4b5b-8e7c-ec0b94fa0241%3Adelegate-task%3Afc3fc92f-ccce-4fbd-9a89-1fa836a53992>

## Accepted changes and review

- Frozen public configuration validates mode/network, HTTPS public base/origins, non-synthetic checksum-valid test-only receiver, explicit ownership acknowledgement, separate persistent database and bounded polling. Receiver flags/acknowledgements are guards, not ownership proof or verified network reachability.
- Readiness diagnostics are safe configuration/local-state reports. `configured`, watcher `healthy`, payment provenance and voice capability are distinct; no provider is automatically declared live-verified. Missing Telegram setup/watcher health blocks live charges.
- Order-engine review and seeded lifecycle/restart invariants found no demonstrated engine defect. Existing engine/schema were preserved. Underpayments, top-ups, overpayments, terminal states, immutable ledger, confirmation deduplication and atomic checkpoint recovery remain covered. Processing at/after expiry still records a late payment even if chain time was earlier; no automatic reopening/refund/allocation.
- Manager added `app.live` with explicitly authorized provision/serve, public-config diagnosis, private pairing/revocation, secure regular credential files, captured initial account boundary and immutable receiver/database validation before service calls. Separately authorized webhook registration and safe getWebhookInfo diagnostics make operator setup explicit. It cannot sign or send wallet funds. A live database has no mock history sidecars or seeded fabricated customer. Mock transaction/message endpoints return 404 in testnet-demo.
- Live private-chat onboarding requires the Telegram webhook secret header; numeric sender/chat identity and `/start s_1` membership feed the existing engine. Hardcoded live preparation requires exactly one registered customer with a username and previews that actual name. Explicit voice proposals can name a known customer when several exist. Confirmation revalidates current membership/username.
- Adapter checks separate Telegram read-only account access from separately authorized send/edit, and TON read-only history inspection from ledger/checkpoint mutation. Deepgram static checks remain blocked. A manager-added `app.speech_check` separately requires paid-call authorization and consent before sample/key access; it validates exact PCM provenance, streams at declared real-time playback pace and checks strict finalization, without printing speech or creating orders. Its live branch has not been executed.
- Manager review unified private-file handling, rejected nonfinite/unbounded HTTP timeouts, refused Telegram redirects/inherited proxies and made malformed history identities safe diagnostic findings. Existing transport tests retain their assertions; they intercept the hardened private opener.
- Frontend now distinguishes SDK transport, backend payment mode and speech provenance. It masks/clears pairing input, avoids secret echo, distinguishes origin rejection from expired sessions, exposes reconnect feedback/control and hides mock payment actions in testnet-demo. Native audio gates stay off; no contextual-menu/long-press gesture binding was enabled. Root double-tap retains OS exit mode 1 and capture/draft cleanup.

## Combined verification

The manager reran combined checks after all accepted code changes. Final exact integration-SHA runs are recorded in the handback. External services/hardware were simulated or mocked throughout these checks.

| Check | Outcome / scope |
|---|---|
| `cd backend && .venv/bin/python -m pytest -q` | **528 passed**, plus 87 subtests; 410 previous tests retained, focused M4 additions |
| `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test` | **56 passed** across 9 files, including both actual localhost frontend/backend flows |
| Default frontend tests | 54 unit/mock tests; 2 localhost integration tests opt-in |
| Frontend typecheck | Passed |
| `npm --prefix g2-app run pack` | Production build and local Even package passed; SDK 0.0.16, companion floor 2.2.10, zero packaging warnings; no upload/install |
| `npm --prefix g2-app audit --ignore-scripts` | 0 vulnerabilities reported by the registry advisory check |
| Default `app.live_checks` / `app.speech_check` commands | Both return blocked/exit 2 without credential/network access |

One existing Starlette TestClient/httpx deprecation warning remains. The backend suite includes an actual loopback Uvicorn subprocess test: partial payment, shutdown/restart, top-up, another restart, durable PAID/session/checkpoint and no duplicate sale. Live composition tests use the real app/engine with explicitly mocked Toncenter/Telegram HTTP methods; they prove wiring and recovery, not remote acceptance. Original TON and STT probes remain separate offline/mock fixture regressions: 6 TON and 27 STT tests pass unchanged.

## Browser and simulator evidence

The frontend worker started temporary loopback backend/Vite servers and checked HTTP page/TypeScript delivery, pairing error non-echo and CORS. It then attempted the requested T3 browser validation: `preview_status` returned `available:false`; `preview_open` failed before rendering:

> Preview automation open failed: This host is missing libraries T3's browser needs (libglib-2.0.so.0, libgobject-2.0.so.0, libnspr4.so, libnss3.so, libnssutil3.so, libgio-2.0.so.0, libatk-1.0.so.0, libatk-bridge-2.0.so.0, libdbus-1.so.3, libX11.so.6, libXcomposite.so.1, libXdamage.so.1, libXext.so.6, libXfixes.so.3, libXrandr.so.2, libgbm.so.1, libxcb.so.1, libxkbcommon.so.0, libasound.so.2, libatspi.so.0).

Read-only checks found no system browser binary and confirmed 20 missing shared libraries for cached Chromium. The pinned native Even simulator separately lacks 11 GTK/WebKit/ALSA libraries. No system packages were installed; no browser screenshots or native rendering evidence exist. Temporary servers/data and tabs were cleaned up. [Frontend instructions](../g2-app/README.md) describe supported-desktop preparation; actual platform compatibility must be verified there.

Visual acceptance therefore remains **blocked on this host**, not passed. Use an available supported desktop/browser, or explicitly approve system-level browser/runtime setup before attempting it here. Native optics, BLE throughput, temple/ring inputs, OS exit dialog and physical G2 PCM cadence remain hardware checks.

## Operator handoff and unresolved gates

The single authoritative procedure is [live demo setup](21-live-demo-setup.md), with [per-adapter commands](20-live-adapter-checks.md). In order:

1. Supply/verify a Till-owned public testnet receiver, a Telegram/testnet-wallet phone and supported desktop/G2 availability. No receiver/tool availability has been assumed.
2. Fill the public JSON template; diagnose it. Prepare a separate persistent live database and approved reachable HTTPS/WSS/origins/manifest setup. A new tunnel/deployment/system installation needs approval.
3. Approve a bounded testnet read, inspect the receiver window and capture/provision its initial boundary before any orders/payments. Never reset existing history/checkpoints.
4. Supply authorized bot/webhook credentials through protected files or the T3 secure-secret mechanism. Approve/read-only account checks separately from send/edit. Start the explicit live runtime, configure and verify its HTTPS secret-authenticated webhook, onboard the real test customer and pair privately.
5. Confirm one order, inspect Telegram/page/wallet receiver, exact remainder and full comment **without signing**. Obtain separate approval for a small operator-signed testnet transfer, then verify ledger/PAID/receipt/reconnect/restart. The narrow normalizer may block valid wallet transactions; actual target-wallet success/settlement semantics remain unverified. Never weaken checks or fake a receipt to bypass that blocker.
6. Approve paid speech/parser checks only with consented audio, policy/account/model review and exact capture evidence. The actual Deepgram finalization acknowledgement and Claude strict nullable-schema/header/tool compatibility still require live verification. No live provider latency was measured in M4. Whisper is unavailable, with no substitution.
7. Visually verify browser preview on a supported host and validate hardware input/audio/lifecycle before enabling native gates. Preserve the offline SDK/voice/payment fallback and clearly label any recorded simulation.

Organizer eligibility, TON/GRAM terminology, target-wallet support, license/portal/Beta/hosting prerequisites and pre-event build disclosure remain external questions. This milestone does not claim a completed live demonstration.
