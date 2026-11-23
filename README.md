# Till

Even G2 seller terminal with an **explicit offline voice-to-charge simulation** and the preserved M2 hardcoded fallback. Tap → scripted transcript → deterministic charge proposal → seller confirmation → durable order → mock Telegram request → fabricated testnet transaction → WebSocket payment state. Native microphone, Deepgram and Claude API integration have source/mock evidence and remain behind live-verification gates. No signing, custody, mainnet or production menu bindings. Milestone 4 adds an explicitly gated testnet payment entrypoint, separate receiver/database validation and readiness diagnostics; live acceptance remains pending operator checks.

Milestone 5C adds native-first parity cleanup and finite text feedback, especially immediate `[OK] PAID` with optional150/300ms accents. See [M5C results and Mac validation instructions](docs/29-milestone-5c-results.md) and [design v1.2](docs/23-glasses-design-system.md). The companion **Animations** checkbox defaults OFF, persists locally, and respects OS reduced-motion. Prior M5A native results were operator-reported; new typography/brightness/borders/motion require Mac calibration. No continuous animation or native image encoding is assumed.


Milestone 6 currently records [review reconciliation and the gated live execution checklist](docs/30-milestone-6-execution-plan.md). Mac native simulator validation is operator-reported complete; animation timing and physical microphone remain unverified. M6A reliability corrections and M6B audited-history infrastructure have offline regression evidence; receiver, phone/wallet, public route and direct API prerequisites remain pending. No live calls have been made. [M6B results and migration procedure](docs/36-milestone-6b-results.md) cover schema v2 and the empty production non-credit allowlist.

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

**Existing schema-v1 database:** stop Till and take/verify a consistent whole-database backup before running the explicit offline migration from `backend/`: `.venv/bin/python -m app.cli migrate --database /absolute/path/till.db --backup-verified`. New databases start at v2. Migration preserves the ledger, orders and checkpoint; it does not fabricate historical evidence or reset recovery. See [migration details](docs/36-milestone-6b-results.md#migration-and-startup).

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

All payment links in default mock mode use a synthetic, unowned testnet receiver. **Do not send funds to it.** No real Telegram token, chain key or wallet is needed. Live application mode requires the separate approved M4 startup procedure and service/device verification; it never activates from a payment-mode environment setting alone. Root double-tap follows native OS exit mode 1; exiting does not cancel persisted orders. Context-menu/long-press bindings remain deferred until hardware validation.

## Prepare a live testnet demonstration (Milestone 4)

Follow the [consolidated operator checklist](docs/21-live-demo-setup.md) and [M4 evidence report](docs/22-milestone-4-results.md). It covers receiver ownership, a separate immutable database/checkpoint, HTTPS/WSS and origins, private credential files, Telegram webhook onboarding, explicit live/paid-call authorizations and manual wallet/device gates. Start with `python -m app.live diagnose --config /absolute/path/testnet-public.json` from `backend/`; diagnosis reads only that public configuration and makes no external check. The [public JSON template](docs/references/testnet-public.example.json) must be filled deliberately and contains no credential values.

The default run instructions above remain offline. Testnet-demo disables simulated transaction/message endpoints and never uses the synthetic receiver or mock sidecars. SDK simulation, speech simulation and payment provenance are independent: confirming simulated speech against a live-payment backend creates a real testnet request. Real integration acceptance is recorded separately from tests. No live check, tunnel, wallet action or installation was performed by the setup entrypoint merely being added.

## Voice simulation (Milestone 3)

In the `?preview=1` page, pair as above, choose **M3 Simulated Voice Preview (Explicit Text Simulation)** in the input-mode selector and supply `Twelve gram to at Alex`. Tap to enter LISTENING, optionally send explicitly simulated PCM with the preview control, then tap to stop. The scripted transcript produces `12 GRAM -> @alex`; a separate confirmation tap creates the order. Use the existing demo-payment panel to simulate `12000000000` nano and observe PAID. No continuous microphone capture or live recognizer is involved.

Try `Twelve, no, fifteen gram to at Alex` for 15 GRAM. Without the username, the corrected amount cannot produce a charge. Invalid currency, ambiguous amount, unknown username or >20-GRAM voice amount shows an error; dismiss and repeat. Use the explicit Discard draft control before recording a replacement proposal. Disconnect discards unfinished drafts. Select **M2 Hardcoded 0.5 GRAM Fallback (Default)** to restore the original 0.5-GRAM flow.

The current entry point keeps native format/live-backend gates false. `g2-microphone` is declared in the manifest, but default and preview modes never open it. Native hooks use the pinned SDK and are mock-tested, not hardware-validated. Before enabling native mode, measure the real capture format/cadence, explicitly configure frontend gates and backend provider injection, and verify reachable HTTPS/WSS plus manifest origins. `snapshot.voice.live_configured` describes voice availability independently of the payment `simulation` flag. No service credentials are read by default; optional live providers accept explicit constructor arguments and require separate authorized verification.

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
TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test
```

These flags enable both otherwise-skipped M2 and M3 tests. Each provisions an isolated temporary database, starts a localhost Uvicorn subprocess, drives the actual G2 client state machine through HTTP/WebSocket, checks the hardcoded or voice-confirm-payment path, and stops the subprocess. M2 additionally checks partial/top-up PAID and offline settlement hydration. Telegram/chain/SDK hardware remain simulated. Default frontend tests need no running backend.

Tests of fabricated transactions, mock Telegram and SDK transport are offline evidence, not live wallet/device acceptance. Native simulator execution remains blocked on this container's GTK/WebKit/ALSA dependencies. See [Milestone 3 results](docs/18-milestone-3-results.md), [Milestone 2 implementation evidence](docs/16-milestone-2-results.md), [earlier integration evidence](docs/14-integration-validation.md) and [shared contracts](docs/15-milestone-2-contracts.md).

## Architecture and payment rules

One FastAPI process owns authenticated WebSockets, a SQLite order/immutable payment ledger, polling and notification synchronization. Money is exact integer nano internally and decimal-string nano in JSON. Permanent full order codes are retained in storage and payment links; glasses display collision-safe shortened references. Backend processing after expiry is conservatively classified late even if chain time was earlier. Dubai daily sales count completed requested amounts, excluding extras and unmatched funds.

Reproduce labelled offline stage timings (temporary in-process test state, no orders or service calls):

```sh
backend/.venv/bin/python backend/scripts/measure_offline_voice.py
```

The default application never reads existing external service credentials. The mock demo endpoints require the paired seller's bearer token. Orders, partial funds, deduplication and checkpoints survive in SQLite; no wallet private keys are accepted or stored.

## What existed before Nov 23

Original pre-hackathon documentation baseline: `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d`.
Approved architecture documentation: `c8268b2460356904c1e17ceeb36ca3b7a29e5c59`.
Milestone 2 input baseline, containing prior integration probes/docs: `6202ede12a48e6452f7b3b81b810e9b85e4a8ab4`.

All subsequent implementation/probe/documentation commits remain in Git history and must be disclosed with their actual timestamps. Event build-window eligibility is not established by these notes. The G2 scaffold adapts the official Even starter; its MIT notice is retained in [third-party notices](g2-app/THIRD_PARTY_NOTICES.md). The repository has not yet selected a license for original Till code.
