# 3. Tech stack and dependency contract

One FastAPI process owns HTTP, WebSocket, Telegram integration and a background watcher. Use one persistent SQLite database and one server worker; no distributed queue or multiple Uvicorn workers in MVP.

| Layer | Approved choice |
|---|---|
| Glasses | TypeScript + Vite + Even Hub SDK; validate official minimal/ASR templates |
| Device testing | Even Hub simulator; verify device parity separately |
| Backend | Python 3.11, FastAPI, Uvicorn |
| Storage | Standard-library `sqlite3`, foreign keys enabled, one schema initialization script |
| Speech | Deepgram streaming; explicitly configured optional Whisper fallback |
| Parser | Anthropic API tool output followed by deterministic validation |
| Bot | Async `python-telegram-bot`; pin a tested release rather than assuming v21 |
| Chain | Read-only toncenter testnet adapter, response/pagination fixture-verified |
| Checkout | Server-rendered payment page, QR and verified raw wallet links |
| Public access | One HTTPS/WSS tunnel for local work; one host with persistent disk if needed |
| Packaging | Optional Even Hub CLI package build |

No SQLModel, Docker, TON Pay, React checkout, wallet-signing library or automated payer in MVP. Test transfers are signed manually in the customer wallet. Provider account access, SDK package names, model availability, quotas and host storage/WebSocket support are verification tasks.

Milestone 1 STT probe pins `@deepgram/sdk` 5.20.0 and `ws` 8.23.0 in its own npm lock. These were exercised against a local mock on Node 24.22.2, not against Deepgram. This independent Node harness does not change the Python backend decision; its Python environment/client remain blocked or untested. See [integration evidence](14-integration-validation.md).

Even probe pins SDK 0.0.16, CLI 0.2.0 and simulator 0.9.5 from the official scope. Typecheck/build/pack and eight SDK mock-transport tests pass; native simulator startup is blocked by desktop library dependencies. Toolchain dev-dependency advisories require reassessment before production. A successful `.ehpk` build is not a portal/device acceptance test.

## Reproducibility

- Python 3.11: create environment with `python3 -m venv`; declare direct dependencies in `backend/pyproject.toml` and install a committed `backend/requirements.lock` with exact direct/transitive versions using pip. Document the lock-generation command/tool version when selected; do not hand-invent versions during contract review.
- JavaScript: commit `g2-app/package.json` and `package-lock.json`; use `npm ci`. Pin SDK, simulator and CLI locally and invoke through npm scripts, with no global installs.
- Record exact validated Python, Node and npm versions in setup documentation and version files after the first compatibility probe. Current preflight Python 3.11.2 / Node 24.22.2 / npm 11.19.1 are observations, not a tested compatibility matrix.
- Choose and pin only one configured STT path initially; include optional fallback SDK dependencies only when that path is validated.
- Commit one canonical `docs/references/env.example`, copied to ignored `backend/.env`. Local database and secrets must be ignored before implementation starts.
- Fresh-clone verification must use locked dependencies and the documented initialization procedure.

## Planned layout (not yet implemented)

```text
g2-app/                 # app.json, package.json, package-lock.json, src/
backend/                # pyproject.toml, requirements.lock, app/, templates/, tests/
scripts/                # local seller provisioning, schema initialization, pairing/revocation
docs/references/env.example
README.md               # judge setup and pre-hackathon disclosure
```

Milestone 0 created no application directories or dependency manifests. Milestone 1 introduces isolated probes only; their evidence and implementation boundaries are tracked in the [integration report](14-integration-validation.md). Full-code and financial contracts are defined in [architecture](02-architecture.md), [payments](05-payment-flow.md) and [API](08-api-reference.md).
