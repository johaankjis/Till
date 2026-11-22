# 4. Setup readiness and future procedure

Commands below describe future production setup and require manifests not supplied by Milestone 0. Milestone 1 probe directories have their own run instructions and [evidence report](14-integration-validation.md); they do not implement this backend setup. Do not infer that accounts, credentials or production dependencies have been verified from a probe build.

## Baseline and event gate

Original pre-hackathon baseline: `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d`. Preserve it in the final submission disclosure alongside subsequent documentation work. Confirm official event dates and whether pre-event architecture/documentation work needs additional disclosure; do not claim organizer approval from these notes.

## Local prerequisites

Preflight found Python 3.11.2 as `python3` (no `python` alias or pip), Node 24.22.2, npm 11.19.1 and Git 2.39.5. Milestone 1 worker and manager checks confirmed `python3 -m venv` fails because `ensurepip` is unavailable; the Python backend remains blocked on a working environment. No system package was installed. Docker, tunnel commands, Even Hub CLI/simulator commands and gitleaks were not found on PATH during preflight; later probe-specific tooling evidence is recorded separately. Docker is optional and unnecessary for the MVP.

Future setup must first supply working Python venv/pip, locally pinned Even Hub tools and one HTTPS/WSS tunnel. Verify exact runtime/SDK compatibility and record versions. Use committed locks, not ad hoc global installs.

Once manifests exist, the intended flow is:

```bash
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.lock
npm --prefix g2-app ci
cp docs/references/env.example backend/.env
```

Then follow documented local schema/provisioning commands and npm scripts once implemented. Run one backend process against persistent SQLite; never commit the populated `.env` or database. Server launch must validate testnet configuration before accepting charges.

## Verification tasks before the thin path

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
