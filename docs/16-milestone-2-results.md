# 16. Milestone 2 implementation evidence

Evidence date: 2026-11-22. Integration branch: `milestone-2/thin-payment-flow`. Resolve its final accepted local commit with `git rev-parse HEAD`; the manager handback records the exact SHA. No push, deployment or default-branch merge was performed.

User baseline: `6202ede12a48e6452f7b3b81b810e9b85e4a8ab4`. Common clean worker base after shared contracts: `ce86b5c7346e8dad8c6f0b75b19a00030f6dd7c4`. Both remain ancestors. Original pre-hackathon baseline `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d` is preserved; subsequent implementation has its actual Git timestamps. Event eligibility remains an organizer verification task.

## Worker provenance

T3 capability/catalogue checks and thread metadata established the requested instances/models before acceptance. Workers ran in separate T3-created worktrees with exclusive ownership. No model substitution, Fable or additional worker was used. Codex managed shared interfaces, application composition, review and integration.

| Ownership | Actual T3 provider / model | Worktree / branch | Worker source commit | Accepted integration commit |
|---|---|---|---|---|
| Database/order engine | `claudeAgent` / `claude-opus-5-5` | `/home/node/.t3/worktrees/Till/t3-50bfb6af`, `t3/implement-order-engine` | `840a37e72d2dbea1cdbe43534f9d6dc7ad2b73c7` | `dcc5cb28b2f52b86ca8261b0c95f71cb99d49ee1` |
| TON/Telegram/page adapters | `opencode` / `openrouter/z-ai/glm-5.3` | `/home/node/.t3/worktrees/Till/t3-58d088de`, `t3/milestone-2-adapters` | `19acc2f112a4afbf6a73a16a0d4c8c39a3673f17` | `4340cfa2d0642f093774a965ef6812d6a6bc967c` |
| G2 client | `antigravity` / `gemini-4-neon` | `/home/node/.t3/worktrees/Till/t3-33fd6970`, `t3/glasses-charge-flow` | `142913b1210a4123a6836eac9047252381d33b8c` | `e81bc1b391dc84f3370a945451acb594e5ca9fce` |

OpenCode's underlying runtime reports `openrouter / z-ai/glm-5.3`; this is the requested OpenRouter model via the OpenCode harness, not a substituted provider/model.

Threads (metadata read by manager):

- Engine: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3Aa85589b7-b410-4833-8fe8-fc7936964341%3Adelegate-task%3A1f0ee0a5-5bd7-475b-a8c2-c1f7ebccb3c5>
- Adapters: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3Aa85589b7-b410-4833-8fe8-fc7936964341%3Adelegate-task%3A0cef2f4e-6fd8-4a02-b094-fdde35c6fa87>
- G2: <t3-thread://v2/214ef463-8ab8-4ced-aae2-db0dbf63011f/thread:delegated-task:command%3Amcp%3Aa85589b7-b410-4833-8fe8-fc7936964341%3Adelegate-task%3A92c751e2-68c2-4225-9a01-de0f539c9615>

## Implemented behavior

The confirmed hardcoded 0.5-GRAM charge to seeded `alex` creates one durable order per draft. A mock Telegram payment request carries the full order code and testnet payment-page link. An explicitly submitted fabricated transfer passes through raw transaction normalization, contiguous-history watcher verification, immutable ledger allocation and checkpoint commit before authoritative WebSocket snapshots show PAID on the G2 client state machine.

SQLite enforces permanent codes, seller membership, immutable payment evidence, duplicate protection and atomic checkpoint batches. Partial payments and top-ups settle requested amounts exactly; overpayment is recorded separately. Cancellation/expiry never reopen. Backend processing at or after expiry classifies receipts late even when chain time was earlier; outage-delayed valid payments require operator reconciliation and are never automatically credited or refunded. Dubai daily sales sum requested amounts of completed orders only.

Pairing is local, one-use and hash-stored; session authentication precedes WebSocket commands. Reconnect restores authoritative orders, preserving full-code navigation without replaying old PAID celebrations. Glasses render shortened collision-safe ASCII references; storage, links and commands retain full codes. Root double-tap requests native exit mode 1. Voice and contextual-menu bindings are deferred.

Manager integration corrected first-send chat identity, mock Unix timestamps, log projection, terminal keyboard removal, changing-remainder QR/links, uint64 chain identifiers and exact received aggregates above signed int64. Mock chain/Telegram state persists in ignored sidecars next to SQLite; fabricated history is durable before checkpoints advance. Missing history with an existing checkpoint fails closed. Preserve database and sidecars across restarts.

Only mock application mode is enabled. The seeded receiver is synthetic and unowned: **do not send funds**. Service credentials are neither needed nor discovered. Standard-library real HTTP transports exist behind explicit constructor injection but are not enabled in the app. No private keys, signing, custody or mainnet access.

## Reproduction and evidence

Follow the [root runbook](../README.md). Python 3.11.2 uses a uv 0.13.7 seeded project environment with hash-checked dependencies; this resolves missing system ensurepip without system packages. Node 24.22.2/npm 11.19.1 are tested. SDK 0.0.16/CLI 0.2.0/simulator 0.9.5 remain pinned; Vite 8.3.8/Vitest 5.1.1 replace the earlier affected dev toolchain.

| Check | Result / scope |
|---|---|
| `cd backend && .venv/bin/python -m pytest -q` | 234 tests; engine, adapter and manager/application coverage with fabricated chain/Telegram/HTTP |
| `TILL_RUN_INTEGRATION=1 npm --prefix g2-app test` | 32 tests; includes actual localhost Uvicorn + frontend HTTP/WebSocket integration |
| `npm --prefix g2-app run typecheck` | TypeScript check passes |
| `npm --prefix g2-app run build` | Vite production build passes |
| `npm --prefix g2-app run pack` | Local Even package build passes; no upload/install |
| `npm --prefix g2-app audit --ignore-scripts` | Registry advisory scan; final outcome recorded in manager handback |

The combined test starts a temporary isolated backend, provisions/pairs, drives the actual frontend flow/client, verifies confirm idempotence, partial/top-up PAID lens state and offline-settlement reconnect hydration, and cleans up. This is real localhost HTTP/WebSocket evidence with simulated external services; it is not a browser rendering, native simulator or physical device test. Existing M1 probes and fixtures remain unchanged. Backend TestClient emits an upstream HTTPX deprecation warning; the localhost integration additionally exercises real sockets.

## Remaining verification gates

- Supported desktop simulator or physical G2: rendering, optical legibility, input timing, native exit dialog, BLE and phone-lock/background/reconnect behavior. This container lacks simulator GTK/WebKit/ALSA libraries. No system packages were installed.
- Companion networking: reachable HTTPS/WSS, configured CORS/origin allowlist and nonempty manifest network whitelist. Current manifest/local preview does not establish remote/device compatibility.
- Till-owned public testnet receiver, phone/Telegram/testnet wallet: verify receiver, exact remainder and full comment handoff before any separately authorized manual transfer. Never send funds to the synthetic receiver.
- Authorized Telegram account/token and real webhook transport composition; live request/edit semantics and retry behavior. Crash after send but before acknowledgement can duplicate a notification; external exactly-once delivery is not claimed.
- Target-wallet transaction success/settlement semantics, genuine Till-coded incoming fixture, live pagination/restart and service limits. Narrow fail-closed normalization may block unsupported valid records; no complete wallet-settlement policy is claimed.
- Actual G2 audio/cadence, STT/parser access and latency remain future scope. No voice pipeline, production sticker endpoint or menu gesture implementation was added.
- Even portal identity/icon/Beta checks, hosting persistence, repository license and hackathon build-window eligibility remain unverified.
