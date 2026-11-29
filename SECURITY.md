# Security

Till is a **hackathon prototype that runs on the TON testnet only.** It is not audited and must not be used with real funds.

## Reporting a vulnerability

Please do not open a public issue for security problems. Use GitHub's private vulnerability reporting ("Report a vulnerability" on the repository's **Security** tab), or contact the maintainer through their GitHub profile.

## Non-custodial design

The claims below were verified against the application code on the release branch (M14). Each one cites the code that enforces it.

| Claim | Evidence |
|---|---|
| **Customer funds go directly to the merchant's own wallet.** The payment page builds the Tonkeeper / `ton://transfer` link from the order's merchant receiving address, with the exact remaining amount and the order code as the comment. | `backend/app/payment_page.py:123-143` (testnet seller only, address from the seller record); `backend/app/payments.py:135-161` (`payment_links`) |
| **Till does not hold, pool or route funds.** No Till-controlled wallet appears in the payment path. Each merchant's receiving address is fixed at provisioning and cannot be changed afterwards. | `backend/app/schema.sql:127-133` (`sellers_no_delete`, `sellers_receiver_immutable`); `backend/app/main.py:837` (`wallet_immutable`) |
| **Till cannot sign transactions.** The backend has no TON or signing library. Its runtime dependencies are FastAPI, Uvicorn, httpx, websockets, qrcode and pydantic (`backend/requirements.lock`). No code builds, signs or broadcasts a transaction. The customer signs in their own wallet app. | `backend/pyproject.toml`, `backend/requirements.lock`; `g2-app/package.json` (only the Even Hub SDK at runtime) |
| **No private keys or seed phrases are collected.** The wallet field accepts only a public testnet address. Input that looks like a seed phrase (12+ words) or a raw 64- or 128-hex private key is refused without being echoed, and mainnet-flagged addresses are rejected. Operator inputs get the same check, which also refuses Till console keys and Telegram bot tokens. | `backend/app/merchants.py:102-143` (`validate_wallet`, `refuse_secret_like`); `g2-app/src/merchant-api.ts:114` |
| **Payment monitoring uses public blockchain data.** The watcher only sends HTTPS `GET` requests to the public Toncenter testnet API (`transactions`, `accountStates`), with redirects refused and responses bounded. An optional Toncenter API key only raises rate limits; it is not used in the demo deployment. | `backend/app/watcher.py:351-352`, `:433`, `:452` |
| **Payments are verified, not trusted.** A transfer is accepted only from finalized, ordinary, non-aborted transactions whose account history links back to an audited checkpoint. Anything unusual blocks that merchant's charges instead of being skipped. | `backend/app/payments.py:241-336` (`_normalize_record`); `backend/app/watcher.py:215-255` (account head checks) |
| **The payment ledger is append-only.** Database triggers forbid updating or deleting payment records and seller identities. | `backend/app/schema.sql:127-133`, `:192` (`payments_no_update`); `backend/app/schema_v6_merchants.sql:45-70` |
| **Voice cannot authorize or execute payments.** A voice result only pre-fills the New Charge form. An order is created only by `confirm` with the draft id that `prepare_charge` issued on the same connection, after the on-lens confirm card (Discard focused by default) and an explicit Send. Ask Till answers only from read-only database queries and has no path to prepare, confirm or cancel. | `backend/app/main.py:1140-1155`; `backend/app/voice.py:1-8`; `backend/app/assistant_runtime.py:1-5`; `backend/app/assistant_queries.py:1-5`; `backend/tests/test_voice_session.py` (`test_session_has_no_order_side_effects`, `test_partial_only_cannot_authorize`) |

## Security boundaries

- **Merchant access.** The glasses pair through a one-use, 5-minute pairing code issued by the operator, and receive a 24-hour session token. The companion console uses a per-merchant console key. Only SHA-256 hashes of codes, sessions and keys are stored (`backend/app/auth.py`). Sessions are revocable, and suspending a merchant stops its watcher and access.
- **Origins.** In testnet mode, the backend accepts browser and WebSocket requests only from configured `https://` origins and refuses the `null` origin (`backend/app/main.py:736`, `backend/app/config.py`).
- **Telegram.** The webhook is registered with a secret token. Requests without the matching `X-Telegram-Bot-Api-Secret-Token` header are refused (`backend/app/main.py:925`).
- **Credentials.** Telegram, Deepgram, Anthropic, OpenRouter and Toncenter keys are read only from explicit `0600` files that the operator passes on the command line. They are never read from environment variables or configuration, and never logged. The deployment mounts its secrets read-only into the backend container only.
- **Mock and testnet are separated.** Mock payment and Telegram controls exist only in mock mode. Testnet mode disables them, and the production build hides developer controls (`g2-app/tests/m13-release.test.ts`).
- **Voice.** Live voice runs only in the local Mac kit against a mock database. It requires explicit authorization flags and enforces a persistent US$5 spend cap. The deployed build requests no microphone permission (`g2-app/app.json`).
- **Spending.** Till never moves funds. The worst a compromised server could do is show wrong order states or send misleading Telegram messages; it cannot spend from any wallet.

## Data Till stores

- Merchant name, time zone and public receiving address.
- Customers' Telegram usernames and chat IDs.
- Orders, payments and provisioning audit records.
- Hashes of keys and sessions.

Till never stores audio, private keys, seed phrases, location or analytics. See [`release/evenhub/privacy.md`](release/evenhub/privacy.md).

## Known limitations

- Prototype, testnet only, not audited.
- Not validated on physical G2 hardware.
- The demo's public URL is a Cloudflare Quick Tunnel, which changes whenever the tunnel restarts.
- A receiving wallet that has never been used cannot be onboarded (docs/94 §10).

## Repository hygiene

`.gitignore` excludes environment files, databases, secrets and key folders, backups, logs and build outputs. Before publication, the full Git history (every ref) was scanned with Gitleaks 8.30.1, plus targeted pattern checks. The results are in `docs/95-m14-publication-readiness.md`.
