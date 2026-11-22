# 4. Setup readiness and future procedure

Use the implemented [Milestone 2 runbook](../README.md) for the local mock application. Milestone 1 probes retain their independent instructions and [evidence report](14-integration-validation.md). Real accounts, credentials and device behavior are not verified by a local build.

## Baseline and event gate

Original pre-hackathon baseline: `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d`. Preserve it in the final submission disclosure alongside subsequent documentation work. Confirm official event dates and whether pre-event architecture/documentation work needs additional disclosure; do not claim organizer approval from these notes.

## Local prerequisites

System Python 3.11.2 has no pip/ensurepip. Milestone 2 resolved this with existing `uv 0.13.7`: a project-local `uv venv --seed --python python3 --no-python-downloads backend/.venv` provides isolated pip, followed by hash-checked lock installation. Backend dependency imports/tests now work without system/global package changes. Node 24.22.2/npm 11.19.1 are tested. Native Even simulator libraries and actual hardware remain unavailable; Docker is unnecessary.

Local mock setup needs no account, tunnel, service key or wallet. Remote/companion verification still needs a reachable HTTPS/WSS backend, configured CORS/origin allowlist and the nonempty Even manifest network whitelist. The current local preview does not prove that device configuration.

From repository root, the implemented setup is:

```bash
uv venv --seed --python python3 --no-python-downloads backend/.venv
backend/.venv/bin/python -m pip install --require-hashes -r backend/requirements.lock
npm --prefix g2-app ci
```

M3 adds no backend dependency or lock changes. Its default offline voice mode needs no key, audio file or device. Follow the root runbook for the preview mode selector, both integration-test flags and the labelled offline latency script. Live voice must be explicitly injected/configured after capture/provider verification; no automatic credential discovery.

Then follow the root runbook's explicit provisioning command and server/preview commands. Run one backend process against persistent SQLite. The application reads documented public environment settings, not `.env` files automatically; no secret file is needed for mock mode. The default ASGI entrypoint rejects non-mock configuration without explicit live transports/authorization; every composition rejects non-testnet networks. M4 adds a separate [operator procedure](21-live-demo-setup.md) for testnet-demo, with a separate receiver/database and independent paid-speech gates.

## Remaining verification tasks before live operation

1. Even Hub: obtain official minimal/ASR template URLs; verify registration, manifest origin whitelist, SDK events, raw audio format, simulator tap/audio and supported runtime versions.
2. Wallets: prepare separate seller/customer testnet accounts; verify the current wallet testnet procedure, faucet availability and limits. Fund small 0.5-GRAM demo transfers, allowing for fees. Never enter seeds/private keys into Till.
3. Eligibility: ask whether Telegram Bot API is permitted and Tonkeeper testnet qualifies if Gram Wallet has no usable testnet support.
4. Chain: get testnet API access via the current official process; inspect a real incoming transfer, decoded comment, success/bounce fields and contiguous history pagination. Capture the initial account head before enabling charges.
5. Bot: create a test bot and verify onboarding, numeric chat/user IDs, inline HTTP button behavior and webhook secret handling. Use only your own test accounts.
6. AI: verify selected STT/parser account access, exact model IDs, strict-output behavior, credits and latency. Do not infer Anthropic API availability from T3's coding-model catalogue. Never silently substitute models/providers.
7. Network/host: verify public HTTPS/WSS, WebView origins, reconnect behavior, phone-lock/background behavior and persistent storage. Keep a local operator procedure for outages.

## Provisioning and pairing

Use local administration to initialize schema, provision the single immutable testnet receiver and issue a one-use five-minute pairing code. No public seller setup/creation endpoint. Pairing gives a seller-scoped 24-hour token; revocation/reissue is local. See [API](08-api-reference.md) for rate limits and authentication.

## Secret and data hygiene

Add ignore rules before storing credentials, sessions or payment data. Secrets belong only on the backend; redact tokens/codes from logs. Preserve the database across restarts and demos; never reset recovery checkpoints to hide gaps. Before submission, verify a suitable secret scanner and inspect history. No claim that `.env` was ignored from the original first commit: the baseline has no `.gitignore`.
