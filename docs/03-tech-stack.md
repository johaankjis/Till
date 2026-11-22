# 3. Tech stack and dependency contract

One FastAPI process owns HTTP, WebSocket, Telegram integration and a background watcher. Use one persistent SQLite database and one server worker; no distributed queue or multiple Uvicorn workers in MVP.

Milestone 2 implements this process using the hash-locked Python environment and [runbook](../README.md). Speech/AI entries below describe the final MVP plan, not active Milestone 2 integrations. M2 payment composition only enables mock testnet mode. M4 adds explicit testnet-demo composition via the [operator entrypoint](21-live-demo-setup.md), with offline speech preserved by default. M3 adds offline voice and explicit injected Deepgram/Claude transports; defaults read no service credentials.

| Layer | Approved choice |
|---|---|
| Glasses | TypeScript + Vite + Even Hub SDK; validate official minimal/ASR templates |
| Device testing | Even Hub simulator; verify device parity separately |
| Backend | Python 3.11, FastAPI, Uvicorn |
| Storage | Standard-library `sqlite3`, foreign keys enabled, one schema initialization script |
| Speech | Deepgram streaming; explicitly configured optional Whisper fallback |
| Parser | Anthropic API tool output followed by deterministic validation |
| Bot | Async adapter with injected mock transport; bounded standard-library HTTPS transport available for future authorized testing |
| Chain | Read-only toncenter testnet adapter, response/pagination fixture-verified |
| Checkout | Server-rendered payment page, QR and verified raw wallet links |
| Public access | One HTTPS/WSS tunnel for local work; one host with persistent disk if needed |
| Packaging | Optional Even Hub CLI package build |

No SQLModel, Docker, TON Pay, React checkout, wallet-signing library or automated payer in MVP. Test transfers are signed manually in the customer wallet. Provider account access, SDK package names, model availability, quotas and host storage/WebSocket support are verification tasks.

Milestone 1 STT probe pins `@deepgram/sdk` 5.20.0 and `ws` 8.23.0 in its own npm lock. These were exercised against a local mock on Node 24.22.2, not against Deepgram. This independent Node harness does not change the Python backend decision; the separate M3 Python STT adapter is mock/loopback tested, with live recognition still unverified. See [integration evidence](14-integration-validation.md).

Even probe pins SDK 0.0.16, CLI 0.2.0 and simulator 0.9.5 from the official scope. Typecheck/build/pack and eight SDK mock-transport tests pass; native simulator startup is blocked by desktop library dependencies. Toolchain dev-dependency advisories require reassessment before production. A successful `.ehpk` build is not a portal/device acceptance test.

Milestone 2 frontend upgrades Vite to 8.3.8 and Vitest to 5.1.1, retaining the SDK/CLI/simulator versions and original probe tests. Node 24.22.2/npm 11.19.1 are tested; Vitest now requires Node `^22.12.0 || ^24.0.0 || >=26.0.0`. The combined harness also pins Node 24 type declarations. Earlier Vite 5 advisory observations remain historical evidence, not the current lockfile state.

## Reproducibility

- Python 3.11: use the uv-seeded local environment in the runbook; direct dependencies are in `backend/pyproject.toml`, exact transitive versions and hashes in `backend/requirements.lock`. Generate with uv 0.13.7 using `uv pip compile backend/pyproject.toml --python backend/.venv/bin/python --generate-hashes -o backend/requirements.lock`; install with pip `--require-hashes`.
- JavaScript: commit `g2-app/package.json` and `package-lock.json`; use `npm ci`. Pin SDK, simulator and CLI locally and invoke through npm scripts, with no global installs.
- Record exact validated Python, Node and npm versions in setup documentation and version files after the first compatibility probe. Python 3.11.2 / Node 24.22.2 / npm 11.19.1 passed the M2 local checks; other combinations remain unverified.
- Choose and pin only one configured STT path initially; include optional fallback SDK dependencies only when that path is validated.
- `docs/references/env.example` lists active public environment settings. M2 does not auto-load `.env`; no service credentials are required. Local database, mock sidecars and secrets are ignored.
- Fresh-clone verification must use locked dependencies and the documented initialization procedure.

## Implemented M2 layout

```text
g2-app/                 # app.json, package.json, package-lock.json, src/
backend/                # pyproject.toml, requirements.lock, app/, tests/
                        # administration: python -m app.cli; HTML renderer in app/payment_page.py
docs/references/env.example
README.md               # judge setup and pre-hackathon disclosure
```

Milestone 0 created no application directories or dependency manifests. Milestone 1 introduces isolated probes only; their evidence and implementation boundaries are tracked in the [integration report](14-integration-validation.md). Full-code and financial contracts are defined in [architecture](02-architecture.md), [payments](05-payment-flow.md) and [API](08-api-reference.md).
