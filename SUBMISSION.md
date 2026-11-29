# Till — Hackathon Submission

| | |
|---|---|
| **Project** | Till — Get paid without looking down. |
| **Event** | Even Realities × TVM Ventures × Daos Hub — Heads Up |
| **Track** | Crypto & DeFi (TON) |
| **Demo video** | https://youtu.be/Dt0KvejPJ_I |
| **Repository** | https://github.com/johaankjis/Till |
| **Network** | TON **testnet** only |

## Short description

Till turns Even Realities G2 smart glasses into a hands-free payment terminal. The merchant prepares a charge on the lens, the customer gets a Telegram payment request and pays from Tonkeeper on the TON testnet, and the glasses confirm **PAID** automatically. Funds go straight to the merchant's wallet, and Till never holds them.

## Detailed description

Till is a heads-up point-of-sale for people who take payments with their hands and eyes busy.
1. **Charge.** On the G2 lens, the merchant picks *New Charge*, chooses a customer and an amount, and confirms on a card where **Discard is focused by default**, so a stray tap never sends a charge.
2. **Request.** Till's Telegram bot sends the customer a payment request: who is charging, how much, and a unique order code with a payment link.
3. **Pay.** The link opens Tonkeeper with the merchant's own receiving address, the exact amount and the order code. The customer approves the transfer in their own wallet.
4. **Settle.** Till's watcher reads the merchant wallet's public testnet history, verifies it and matches the order. The lens shows **[OK] PAID**, the Telegram message becomes a receipt, and the companion dashboard updates the day's totals.

**Ask Till** adds voice. The merchant can say *"Charge Alex three gram"* or *"How much did I take today?"*. Voice only fills in the charge form and answers questions from read-only data; every payment still needs the explicit confirm-and-send gesture.

## Problem

Card readers and phone wallets make merchants stop, look down and hand over a device. Accepting crypto is harder still: addresses, amounts, comments and block explorers. Small merchants who already talk to customers on Telegram have no simple, hands-free way to request and confirm TON payments.

## Solution

Till puts the whole checkout on the glasses and in the customer's existing apps:
- **Telegram** carries the request and the receipt.
- **Tonkeeper** carries the payment.
- **The TON testnet** carries the proof.
- **The glasses** show the result, so the merchant stays heads-up and in conversation with the customer.

## Target audience

Café counters, market and pop-up stalls, delivery and service workers: small merchants who take payments while serving people and already reach their customers on Telegram.

## Technical implementation

- **Glasses app and companion** (`g2-app/`):
  - TypeScript and Vite on the Even Hub SDK 0.0.16.
  - A native lens UI for the 576×288 monochrome display, driven by tap, scroll and double-tap.
  - A companion web dashboard for pairing, customers, transactions, today's totals and settings.
- **Backend** (`backend/`):
  - Python 3.11 and FastAPI in one process, with WebSocket snapshots.
  - A SQLite ledger: append-only payments enforced by triggers, exact integer nano amounts, schema v7 with versioned migrations.
  - Multi-merchant isolation: up to five merchants per process, each with its own customers, orders, checkpoint and totals.
- **Watcher:**
  - Paced, read-only Toncenter v3 reads.
  - Each account's history is verified link by link back to an audited checkpoint.
  - Partial, top-up, excess, late and after-paid transfers are classified and explained, never skipped.
- **Voice** (local kit):
  - Streaming speech-to-text (Deepgram) and an LLM intent parser (Anthropic Claude or OpenRouter-hosted models).
  - Strict local validation: customers are resolved from the merchant's own list, and amounts use exact decimal parsing.
- **Quality:**
  - About 2,000 backend tests and about 700 frontend tests, including integration tests against a real local backend.
  - Staged deployment scripts with verified backups and rehearsals.
  - An independent model review of every release candidate.

## Even Realities integration

- Built on the official **Even Hub SDK**, CLI and simulator. Manifest `g2-app/app.json`: *Till 1.0.0*, `network` permission only.
- A lens-first interaction design for G2:
  - glanceable status rows;
  - confirm cards with safe default focus;
  - collision-safe short order references;
  - animations off by default.
- Validated in the **Even Hub simulator** against the live testnet backend. Physical G2 hardware has not been validated.

## Telegram and TON integration

- **Telegram Bot API:** customer onboarding through deep links, payment requests, and in-place receipt updates. The webhook is protected by a secret token.
- **TON testnet:**
  - Tonkeeper deep links (`ton://transfer`, `app.tonkeeper.com`) carry the merchant address, the exact amount and the order code.
  - Settlement is verified from public Toncenter v3 data.
  - Mainnet addresses are refused.
- **Live result:** a 0.1 testnet GRAM payment from Tonkeeper settled end to end through the simulator and the deployed backend (order `TILL-P7QG9EAAD465`).

## Security and non-custodial design

- **Funds** move directly from the customer's wallet to the merchant's receiving address. Till never holds, pools or forwards them.
- **No signing:** Till has no signing capability and no blockchain write path, and it never asks for or stores private keys or seed phrases. Seed-phrase-like and key-like input is refused.
- **Monitoring** uses public chain data only.
- **Voice** cannot create, confirm or pay an order.
- **Credentials and access:** credentials are read only from protected files and never logged. Merchant access uses one-use pairing codes and hashed sessions and keys.

Evidence with source references: [SECURITY.md](SECURITY.md).

## What was demonstrated (and what was not)

- ✅ **Real TON testnet payments** through the Even Hub simulator, the deployed Till backend, Telegram and Tonkeeper.
- ✅ **Real AI voice (Ask Till)** with the Mac microphone, in an **isolated, simulated payment environment** (mock chain and mock Telegram).
- ❌ **Physical G2 glasses** and the G2 microphone: not validated.
- ❌ **Mainnet / real money:** not supported.

## Current limitations

- Testnet only, prototype, not audited.
- Voice is disabled in the deployed testnet build, so Ask Till is unavailable there.
- Merchants are provisioned by the operator, with no self-service sign-up; up to five per backend process.
- A brand-new, never-used receiving wallet cannot yet be onboarded. The second live merchant hit this limit, so two-merchant live acceptance is incomplete.
- The demo uses a temporary Cloudflare Quick Tunnel URL. A stable domain is needed before an Even Hub `.ehpk` package can be published.
- The ledger is append-only, so per-record deletion is not supported.

## Links

- Demo video: https://youtu.be/Dt0KvejPJ_I
- Repository: https://github.com/johaankjis/Till
- Setup and architecture: [README.md](README.md)
- Security: [SECURITY.md](SECURITY.md)
- Even Hub store drafts: [`release/evenhub/`](release/evenhub/)
