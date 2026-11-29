<p align="center">
  <img src="docs/assets/till-logo.png" alt="Till logo" width="200">
</p>

# Till — Get paid without looking down.

**A hands-free payment terminal for Even Realities G2 smart glasses.** A merchant prepares a charge on the glasses, Till sends the customer a payment request in Telegram, the customer pays from Tonkeeper on the TON **testnet**, and the glasses show **PAID** as soon as the transfer is verified on-chain. The merchant never looks down at a phone or a till.

> 🎬 **Demo video:** [youtu.be/Dt0KvejPJ_I](https://youtu.be/Dt0KvejPJ_I)
> 🏁 Built for the Even Realities × TVM Ventures × Daos Hub **Heads Up** hackathon. **Testnet only. Not production software. No real money.**

[![Till demo video](https://img.youtube.com/vi/Dt0KvejPJ_I/hqdefault.jpg)](https://youtu.be/Dt0KvejPJ_I)

---

## What was actually demonstrated

| Claim | Status | How |
|---|---|---|
| Real TON **testnet** payments | ✅ Demonstrated | Even Hub **simulator** on a Mac, connected to the deployed Till backend. The customer paid 0.1 testnet GRAM from Tonkeeper; Till verified it on-chain and marked the order PAID (order `TILL-P7QG9EAAD465`). |
| Real AI voice interaction (Ask Till) | ✅ Demonstrated, **in isolation** | Mac microphone → live speech-to-text and an LLM intent parser, running against a **simulated payment environment** (mock chain and mock Telegram). Voice was never connected to the testnet deployment. |
| Physical G2 glasses | ❌ Not validated | All glasses UI ran in the official Even Hub simulator. The G2 microphone permission is not requested. |
| Mainnet / real money | ❌ Not supported | Till refuses mainnet addresses and only builds testnet payment links. |

## The problem

Counter staff, market stall holders, delivery riders and hospitality workers take payments while their hands and eyes are busy. Card terminals and phone wallets make them stop, look down and hand over a device. Crypto payments are worse: copying addresses, checking amounts and refreshing explorers.

**Till lets the merchant stay heads-up.** Charges are prepared and confirmed on the glasses, the customer pays on their own phone, and confirmation arrives on the lens.

**Target audience:** small merchants and mobile sellers who want to accept TON payments from customers they already talk to on Telegram, starting with café counters, pop-up stalls and service businesses.

## How it works

1. **Prepare on the glasses.** On the G2 lens: *New Charge → customer → amount → Prepare*. A confirmation card appears with **Discard focused by default**; the merchant scrolls down and taps **Send** deliberately.
2. **Telegram payment request.** Till's bot (`@TillPaymentsDemoBot`) messages the customer: who is charging, how much, and a unique order code, with a payment link.
3. **Pay with Tonkeeper.** The link opens Tonkeeper with the merchant's own receiving address, the exact amount and the order code as the transfer comment. The customer approves the transfer in their own wallet.
4. **Automatic settlement.** Till's watcher reads the merchant wallet's **public** testnet history, verifies the transaction chain, matches the order code and amount, and settles the order. Partial, top-up, excess, late and after-paid transfers are recorded and explained, never silently dropped.
5. **Receipt and dashboard.** The lens shows **[OK] PAID**, the Telegram message is updated to a receipt, and the merchant's companion dashboard updates the day's totals, customers and transaction history.

### Ask Till (voice assistant)

**Ask Till** is the first row on the lens home screen. The merchant can say *"Charge Alex three gram"*, *"Actually make that five"*, or *"How much did I take today?"*.
- A spoken charge only **pre-fills** the New Charge form. Every order still needs **Prepare → confirm card → Send**. Voice can never create, confirm or pay an order.
- Customer names are resolved locally against the merchant's own customer list; an unknown or ambiguous name produces a clarification, never a guess.
- Questions are answered from **read-only** database queries with templated text, never with free model output.

In the deployed testnet build, voice is **off**: the microphone is not requested and Ask Till is unavailable. Live voice runs only in the local Mac kit against mock payments.

## Architecture

```mermaid
flowchart LR
  subgraph Merchant
    G2["Even G2 lens UI<br/>(Even Hub simulator)"]
    C["Companion web app<br/>dashboard · pairing · settings"]
  end
  subgraph Server["Till backend (FastAPI, one process)"]
    API["HTTP + WebSocket API<br/>sessions · orders · snapshots"]
    DB[("SQLite ledger<br/>append-only payments,<br/>audited checkpoints")]
    W["Watcher<br/>read-only chain verification"]
    BOT["Telegram bot<br/>requests · receipts"]
    V["Voice (local kit only)<br/>STT → intent → form proposal"]
  end
  subgraph Customer
    TG["Telegram"]
    TK["Tonkeeper wallet"]
  end
  TON[("TON testnet")]
  TC["Toncenter v3 API<br/>(public data)"]

  G2 <-->|WebSocket| API
  C <-->|HTTPS| API
  API --- DB
  W --- DB
  BOT -->|Bot API| TG
  TG -->|payment link| TK
  TK -->|"signs & sends transfer<br/>directly to merchant wallet"| TON
  TON --> TC
  W -->|"GET (read-only)"| TC
  V -.->|"pre-fills New Charge only"| API
```

**Funds never pass through Till.** The customer's wallet sends GRAM straight to the merchant's own receiving address. Till only reads public chain data to confirm that it happened. See [SECURITY.md](SECURITY.md).

### Deployment used for the demo

A single ZimaOS home server runs the backend (Docker, host network, loopback only) and an Nginx gateway that serves the compiled companion app. A Cloudflare Quick Tunnel provides the HTTPS origin for the simulator, Telegram's webhook and the payment pages. Deployment scripts and rehearsals are in [`deploy/m13/`](deploy/m13/).

## Technology stack

| Layer | Technology |
|---|---|
| Glasses app | TypeScript, Vite, [Even Hub SDK](https://www.npmjs.com/package/@evenrealities/even_hub_sdk) `0.0.16`, Even Hub CLI `0.2.0`, Even Hub simulator `0.9.5` |
| Companion dashboard | TypeScript, the same Vite build, served by Nginx |
| Backend | Python 3.11, FastAPI, Uvicorn, WebSockets, SQLite (WAL, append-only ledger triggers, schema v7) |
| Blockchain | TON **testnet**; Toncenter API v3 (read-only); Tonkeeper `ton://transfer` / `app.tonkeeper.com` links |
| Messaging | Telegram Bot API (webhook with secret token) |
| Voice (local kit) | Deepgram streaming speech-to-text; LLM intent parsing with Anthropic Claude or OpenRouter-hosted models; deterministic local validation |
| Testing | pytest (~2,000 backend tests), Vitest (~700 frontend tests, including real-backend integration) |
| Operations | Docker, Nginx, Cloudflare Quick Tunnel, staged deployment scripts with verified backups |

## Run it locally (offline, free, no keys)

This runs the full merchant flow with a **mock** chain and **mock** Telegram. No wallet, token or paid API is used, and the seeded receiver is a synthetic, unowned testnet address. **Do not send funds to it.**

**Requirements:** Python 3.11, Node.js 22.12+ or 24 (tested with Node 24.22), npm.

```sh
git clone https://github.com/johaankjis/Till.git && cd Till
python3.11 -m venv backend/.venv
backend/.venv/bin/python -m pip install --require-hashes -r backend/requirements.lock
npm --prefix g2-app ci
```

**Terminal 1: backend** (mock mode, local database):

```sh
cd backend
export TILL_MODE=mock TON_NETWORK=testnet DATABASE_PATH="$PWD/till-demo.db" \
       PUBLIC_BASE_URL=http://127.0.0.1:8000 ALLOWED_ORIGINS=http://127.0.0.1:5173,http://localhost:5173
.venv/bin/python -m app.cli provision --database "$DATABASE_PATH"   # once; prints a one-use pairing code
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**Terminal 2: glasses app and companion**:

```sh
VITE_API_BASE_URL=http://127.0.0.1:8000 npm --prefix g2-app run dev -- --host 127.0.0.1 --port 5173
```

Then either:
- open `http://127.0.0.1:5173/?preview=1` in a browser for a simulated lens with developer payment controls; or
- run the official simulator: `(cd g2-app && npx evenhub-simulator http://127.0.0.1:5173/)`.

Pair with the code printed by `provision` (or issue a new one with `.venv/bin/python -m app.cli pair --database "$DATABASE_PATH"` from `backend/`, using the same exported variables). Then: *New Charge → @alex → amount → Prepare → Down → Send*, and use the preview's **simulated payment** control to settle it.

The configuration keys are documented in [`.env.example`](.env.example). The application does not load `.env` files automatically, and no credential is ever read from the environment.

### Tests

```sh
(cd backend && .venv/bin/python -m pytest -q)
npm --prefix g2-app run typecheck
npm --prefix g2-app test
TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npm --prefix g2-app test   # starts a real local backend
npm --prefix g2-app run build
```

### Live testnet and live voice (operators only)

- **Testnet deployment:** [`deploy/m13/README.md`](deploy/m13/README.md) and the public config template [`docs/references/testnet-public.example.json`](docs/references/testnet-public.example.json). Credentials (Telegram bot token, webhook secret) are separate `0600` files mounted read-only and never placed in configuration or environment variables.
- **Live voice:** `python -m app.voice_kit serve` on a **mock** database. It requires explicit flags (`--enable-live-voice --authorize-paid-api --verified-audio-format`) and `0600` key files, and enforces a persistent US$5 spend cap. It refuses testnet databases.

## Repository layout

| Path | Contents |
|---|---|
| `g2-app/` | Glasses lens UI, companion dashboard, Even Hub manifest (`app.json`), frontend tests |
| `backend/app/` | API, order engine, ledger, watcher, Telegram bot, voice and Ask Till |
| `backend/tests/` | Backend test suite and recorded testnet fixtures |
| `deploy/` | Docker/Nginx configuration and the staged ZimaOS deployment package |
| `release/evenhub/` | Even Hub store listing, privacy text, onboarding and screenshot plan |
| `docs/` | Design contracts, milestone reviews and operational runbooks |
| `probes/` | Early SDK, speech-to-text and TON API probes |

## Limitations and hackathon disclosures

- **Testnet only.** No mainnet support; mainnet-flagged addresses are refused.
- **Simulator only.** Physical Even G2 glasses and the G2 microphone are not validated.
- **Voice is local-only.** Real AI voice was demonstrated with the Mac microphone against mock payments. It is disabled in the deployed testnet build, so Ask Till is unavailable there.
- **Operator-provisioned merchants.** There is no self-service sign-up on testnet; up to five merchants per backend process.
- **Receiving wallets must already be active.** A brand-new, never-used wallet cannot yet be onboarded (docs/94 §10).
- **Two-merchant live acceptance is incomplete.** Merchant A passed end to end on testnet. Merchant B was blocked by the never-used-wallet limitation above.
- **Ephemeral public URL.** The demo uses a Cloudflare Quick Tunnel; a stable domain is required before an Even Hub package (`.ehpk`) can be published.
- **Data retention.** The payment ledger is append-only by design; individual records cannot be deleted (see [`release/evenhub/privacy.md`](release/evenhub/privacy.md)).
- **Build window.** Pre-hackathon baseline: commit `ce3fb97` (planning documents only). All later work is in the public Git history with its real timestamps. AI coding agents were used extensively during development; every change went through tests and independent review recorded in `docs/`.
- **License:** MIT — see [LICENSE](LICENSE). The G2 scaffold's MIT notice is kept in [`g2-app/THIRD_PARTY_NOTICES.md`](g2-app/THIRD_PARTY_NOTICES.md).

## More

- [SUBMISSION.md](SUBMISSION.md): hackathon submission text
- [SECURITY.md](SECURITY.md): security boundaries and the non-custodial design
- [docs/](docs/README.md): design and review history
