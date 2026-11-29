# 37. Milestone 6C: dedicated live-testnet deployment preparation

**PREPARED ONLY — paused for execution approval.** **M6D update:** the backend runtime is replaced by M6D integration `2154fe57ad6f2cae2655a87eb6a316e3e5898edf` (two-phase audited provisioning), then by the provider pacing patch `d196617cadfa7be5e9b7a0238a2fcd4950093461`. See [docs41](41-milestone-6d-results.md) and the updated [runbook](../deploy/m6c/README.md). Codex handled this directly. No workers, host changes, Docker pulls/builds, public listeners/tunnels, credential reads/creation, database access/provisioning, webhook writes, bot/chain/paid API calls or deployment were performed.

Runtime base: `ebce9c5d43f4a802f6fd94ae9f77fdc73d2f880a`. The prepared source bundle exports that exact tracked tree and adds only deployment files. Backend/frontend application source, dependency locks, profile registry and payment/voice behavior remain unchanged. No production non-credit profile is enabled. No push or main merge.

## Confirmed inputs and evidence boundary

The user confirms ZimaOS cloudflared2025.8.1, a dedicated Quick Tunnel for Till, and preservation of T3, Hermes and Terebi. ZimaOS host/Docker access is not available inside this T3 container; the supplied runbook includes host checks instead of asserting ports or Docker images have been validated there.

| Input | Confirmed value |
|---|---|
| Telegram bot | `@TillPaymentsDemoBot` |
| Seller receiver | `0QB9Bal8vIZizxxqqoB1FZlHlFYuOdBww0VHpTqMT54Y8axv` |
| Customer wallet | `0QDScE2Gpb1k4_hlcONP0jZ_M4wtz1Jt-YjYwakWM5lCWPz7` |
| Wallet contracts | Both funded and active WalletV5r1, operator-confirmed |

Both addresses were validated offline using the existing checksum/address parser: test-only tag0xD1, workchain0. Seller canonical receiver is `0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1`. No chain query independently confirmed balances/contracts. Customer Telegram username/onboarding and actual token-to-bot identity still need approved verification.

## Recommended topology

**One HTTPS origin is sufficient.** A dedicated Nginx gateway serves the built companion and proxies the existing root API routes and `/ws` to the backend. The same actual Quick Tunnel origin supplies `PUBLIC_BASE_URL`, `ALLOWED_ORIGINS` and frontend `VITE_API_BASE_URL`. This requires no API prefix, new backend static-file support, cross-domain arrangement or second tunnel.

- Public: `https://<generated>.trycloudflare.com/`; WSS at `/ws`; payment pages `/pay/{code}`; webhook `/telegram/webhook`.
- Private gateway/frontend: host `127.0.0.1:18680`.
- Private backend: host `127.0.0.1:18681`, one process, no reload.
- Dedicated tunnel metrics: host `127.0.0.1:18682`.
- Persistent SQLite: host `/DATA/AppData/till-demo/state/live-testnet.db`, mounted at `/var/lib/till/live-testnet.db`, with SQLite sidecars retained.
- Public config: `/DATA/AppData/till-demo/config`; private secret directory mode700 and files mode600, runtime UID10001, outside repository/build context.

Ports are proposals and must all pass host preflight. Containers use host networking to reach the existing loopback-bound `app.live` server, but each application explicitly listens only on127.0.0.1; there is no Docker port publication. Both containers run unprivileged with read-only root filesystems and reduced capabilities. Only the backend mounts private files/state. Docker base images are resolved to immutable digests during approved execution, recorded, and passed into builds. No change to existing services, tunnel configs, networks, DNS or system units is proposed.

## Reviewable files and execution procedure

The exact ZimaOS commands, sequential authorization boundaries and Mac instructions are in the [operator runbook](../deploy/m6c/README.md). Supporting files:

- [Backend image recipe](../deploy/m6c/Dockerfile.backend): exact base application code and hash-locked Python dependencies; no embedded credentials.
- [Frontend/gateway image recipe](../deploy/m6c/Dockerfile.web): locked npm build with public origin only, followed by static Nginx runtime.
- [Till-only Nginx configuration](../deploy/m6c/nginx.conf): static companion, explicit API/WSS routing, loopback listener and no shared-app upstreams.
- [Public config template](../deploy/m6c/testnet-public.template.json): exact seller receiver; actual generated origin must replace the placeholder.
- [CLI helper](../deploy/m6c/operator-functions.sh): dedicated temporary containers for existing authorized operator entrypoints.
- [Private file creation helper](../deploy/m6c/create-secrets.py): interactive hidden token input and generated webhook secret, never argv/env output; prepared but not executed.

Execution order: transfer/checksum → verify host tooling/ports/names → create dedicated directories → build backend → separately approve/start Quick Tunnel → configure actual hostname/build frontend → separately approve private token/secret setup → verify bot/testnet history → explicitly approve one-time initial checkpoint → start private backend/gateway → approve/register webhook → onboard one real Telegram customer → pair the Mac native simulator.

The actual Quick Tunnel origin cannot be fixed in advance. Starting the tunnel before the gateway leaves it with an unavailable origin until the dedicated app is ready. If the tunnel restarts, keep the same SQLite database, update public config, rebuild the frontend and re-register the webhook; do not reprovision. Existing bot message links to an expired hostname are not automatically repaired. Plan a stable single session or explicitly manage outstanding rehearsal orders before rotating URLs.

The runbook starts no paid voice integrations and leaves physical G2 microphone/animations gates at their existing defaults. `getMe` must confirm `TillPaymentsDemoBot`; `/health` confirms mode/process only, not watcher readiness or settlement. Before any charge, authenticated state must show `testnet-demo`, watcher healthy, correct receiver and one genuine registered customer with a current Telegram username. Wallet ownership alone does not create that registration. Funded/active wallets do not prove every Toncenter record is supported; unresolved history still blocks under M6B. Initial provisioning deliberately excludes older history under the existing initial-boundary contract and is never a remedy for a later blocker.

## Preparation validation and pending checks

Completed locally without credentials or services:

- Exact clean application base verified; public wallet checksums/test-only flags validated.
- All17 shell command blocks and the CLI helper passed `bash -n`; credential helper passed AST parsing only, without execution.
- Public config validated through the existing `AppConfig`/live config loader using a clearly fictitious HTTPS origin. Seller canonical receiver, separate database path, exact same-origin allowlist and `testnet-demo` mode match expectations; no database or secret was read.
- Cloudflared2025.8.1 Quick Tunnel selection and explicit config handling inspected from its [versioned command source](https://github.com/cloudflare/cloudflared/blob/2025.8.1/cmd/cloudflared/tunnel/cmd.go) and [configuration source](https://github.com/cloudflare/cloudflared/blob/2025.8.1/config/configuration.go). No installed host binary was invoked here.
- Documentation link/fence/whitespace checks and source-bundle content checks complete. Runtime regression evidence remains the unchanged M6B suite recorded in [docs36](36-milestone-6b-results.md); no application implementation changed in M6C preparation.

Pending after approval: host Docker/Python/tool versions and port availability; image pulls/builds; Nginx `-t` on the actual image; loopback listeners; real HTTPS/WSS and proxy routing; bot identity; bounded testnet history/checkpoint; token/secret-file permissions in runtime; actual webhook delivery/customer onboarding; remote-URL native Mac simulator behavior. Prior Mac display acceptance does not prove this remote route or motion timing.

**Approval requested for execution of the listed stages.** No payment transfer, paid API call, native microphone activation or modification of T3/Hermes/Terebi is included. If an integration fails, preserve the database/evidence and stop the Till processes only; never reset or enable an unapproved profile to force a demo.
