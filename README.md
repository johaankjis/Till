# Till

Even G2 seller terminal, currently a **local simulated testnet payment flow**. Hardcoded charge → seller confirmation → durable order → mock Telegram request → fabricated testnet transaction → WebSocket payment state on the G2 client. No voice parsing, signing, custody, mainnet or production menu bindings.

## Local setup

Tested host: Linux x64, Python 3.11.2, Node 24.22.2, npm 11.19.1. Python dependencies are hash-locked in `backend/requirements.lock`; frontend dependencies use npm's lockfile.

```sh
uv venv --seed --python python3 --no-python-downloads backend/.venv
backend/.venv/bin/python -m pip install --require-hashes -r backend/requirements.lock
npm --prefix g2-app ci
```

uv 0.13.7 was available in the development environment. Its isolated seeding bypasses this host's missing `ensurepip`; no system packages were installed. On a host with working ensurepip, `python3 -m venv backend/.venv` is an alternative first command. No globally installed Python packages are required.

## Run (two terminals)

Backend, from `backend/`:

```sh
.venv/bin/python -m app.cli provision
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The explicit provisioning command displays a one-use five-minute pairing code. Keep it private and enter it in the preview; only its hash is stored. To issue another, run `.venv/bin/python -m app.cli pair`. To revoke seller sessions, run `.venv/bin/python -m app.cli revoke`. All commands and the server must use the same `DATABASE_PATH` (default `./till.db` relative to the backend working directory). Preserve this database/code registry and its ignored `.mock-chain.json` / `.mock-telegram.json` sidecars across restarts. These sidecars contain fabricated demo service state, not real chain evidence; missing history with an existing checkpoint blocks new charges instead of resetting it.

Frontend, from repository root:

```sh
npm --prefix g2-app run dev
```

Open `http://127.0.0.1:5173/?preview=1`. This is explicitly **SDK simulation**, not real glasses or a running native simulator. Backend origin defaults to `http://127.0.0.1:8000`; configure public `VITE_API_BASE_URL` only if needed. Never put service credentials in Vite variables. Companion/device use requires a reachable allowed backend origin and manual verification; a phone's loopback is not your development host.

1. Pair using the locally displayed code.
2. Tap from IDLE to prepare the hardcoded **0.5 GRAM → @alex** draft. This creates no order yet.
3. Tap CONFIRM to create one order and its mock Telegram request.
4. Use the preview's explicitly simulated payment controls to enqueue a matching transaction. The backend watcher verifies and allocates that fabricated chain record before broadcasting the updated snapshot.
5. Observe partial/top-up or PAID state and the mock request/receipt log. Reconnect restores the authoritative order state.

All payment links in default mock mode use a synthetic, unowned testnet receiver. **Do not send funds to it.** No real Telegram token, chain key or wallet is needed. Live application mode is currently disabled; the adapters require separate service/device verification before enabling real traffic. Root double-tap follows native OS exit mode 1; exiting does not cancel persisted orders. Context-menu/long-press bindings remain deferred until hardware validation.

## Checks

```sh
cd backend
.venv/bin/python -m pytest -q
```

From repository root:

```sh
npm --prefix g2-app run typecheck
npm --prefix g2-app test
npm --prefix g2-app run build
npm --prefix g2-app run pack
```

Run the combined client/server acceptance test (requires the Python venv):

```sh
TILL_RUN_INTEGRATION=1 npm --prefix g2-app test
```

This enables the otherwise-skipped test which provisions an isolated temporary database, starts a localhost Uvicorn subprocess, drives the actual G2 client state machine through HTTP/WebSocket, checks partial/top-up PAID and offline settlement hydration, then stops the subprocess. Telegram/chain/SDK hardware remain simulated. Default frontend tests need no running backend.

Tests of fabricated transactions, mock Telegram and SDK transport are offline evidence, not live wallet/device acceptance. Native simulator execution remains blocked on this container's GTK/WebKit/ALSA dependencies. See [Milestone 2 implementation evidence](docs/16-milestone-2-results.md), [earlier integration evidence](docs/14-integration-validation.md) and [shared contracts](docs/15-milestone-2-contracts.md).

## Architecture and payment rules

One FastAPI process owns authenticated WebSockets, a SQLite order/immutable payment ledger, polling and notification synchronization. Money is exact integer nano internally and decimal-string nano in JSON. Permanent full order codes are retained in storage and payment links; glasses display collision-safe shortened references. Backend processing after expiry is conservatively classified late even if chain time was earlier. Dubai daily sales count completed requested amounts, excluding extras and unmatched funds.

The default application never reads existing external service credentials. The mock demo endpoints require the paired seller's bearer token. Orders, partial funds, deduplication and checkpoints survive in SQLite; no wallet private keys are accepted or stored.

## What existed before Nov 23

Original pre-hackathon documentation baseline: `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d`.
Approved architecture documentation: `c8268b2460356904c1e17ceeb36ca3b7a29e5c59`.
Milestone 2 input baseline, containing prior integration probes/docs: `6202ede12a48e6452f7b3b81b810e9b85e4a8ab4`.

All subsequent implementation/probe/documentation commits remain in Git history and must be disclosed with their actual timestamps. Event build-window eligibility is not established by these notes. The G2 scaffold adapts the official Even starter; its MIT notice is retained in [third-party notices](g2-app/THIRD_PARTY_NOTICES.md). The repository has not yet selected a license for original Till code.
