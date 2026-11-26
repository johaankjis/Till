# 55. M7D: editor review and deployment rehearsal (not deployed)

**Status:** the progressive amount editor is integrated and reviewed at `9ba6bdabd4da5c1ee0633b92f6061b544b7fa349`. The six-stage deployment package was built for that commit and rehearsed locally. **Nothing has been deployed.** The live ZimaOS runtime is still `fe29b70` on schema v5. No push or merge to `main`, and no transfer. The 0.3 GRAM live charge is approved in principle; running it needs separate approval after deployment verification.

## 1. Editor (docs/53 §2.2, docs/54)

- **Implementation:** a separate Claude Opus 5.5 worker (provider and model verified) built it in an isolated worktree, as branch `m7d/progressive-amount-editor`. It is integrated by fast-forward.
- **Scope:** frontend and docs only. No backend, protocol, schema, payment or accounting change.

**Argon review:** Antigravity / `gemini-4-argon`, provider and model verified. It reviewed exactly `9ba6bda` and returned **APPROVED with no findings**.
- It accepted all six deviations in docs/54 §3.
- It found docs48, the state diagram and the wireframes consistent with the code.
- Its raw renderer output covered 16 states plus 2,430 sweep frames on both backend kinds. Longest lines: status 22, primary 21, footer 26 (budget 28). No violations, and companion parity held in every frame.

**Manager check:** my own render of every §4B checklist state, through gestures, matches the checklist text. No command was sent from the editor. Prepare then sent exactly `prepare_charge {customer_id: 1004, amount_nano: "7500000000"}`.

| Regression at `9ba6bda` | Result |
|---|---|
| Frontend, both localhost integrations enabled | 17 files, **261 passed**, 0 skipped |
| Typecheck / build | clean / OK |
| Backend | **1143 passed** |

## 2. Deployment package

Location: `/home/node/artifacts/till-m7d-deploy/`. Operator instructions are in its `README.md`; it has its own `SHA256SUMS`.

Contents:
- `deploy.sh`, stages 1–6, plus `rollback-web`, `rollback-backend` and `status`;
- `till_m7d_check.py`, a read-only ledger checker;
- `till_m7d_probe.py`, an authenticated read-only probe;
- the operator helper pinned to `till6c-backend:9ba6bda`;
- the reviewed change list (41 paths);
- the source bundle.

The plan is docs/53 §3.3.

**What it guarantees:**
- **Schema v5:** the exact schema digest is compared, with no migration.
- **Ledger and audit evidence:** a SHA-256 digest of every row of every table except the two session tables. While the checkpoint is unmoved, every row must be identical. After verified history, append-only tables may only grow at the end.
- **Boundary and checkpoint:** the boundary must be unchanged, and the checkpoint may only move forward.
- **Gateway config:** file digests of `config/` are compared before and after.
- **Credentials:** only metadata is checked (mode, owner, size, mtime, inode), never contents.
- **Tunnel:** every cloudflared PID is preserved, and the tunnel is never rotated.
- **Webhook:** checked by read-only `getWebhookInfo`, never registered.
- **Other containers:** non-Till containers are unchanged.
- **Database file:** same inode, never replaced.
- **Preflight:** refuses open orders and pending Telegram updates.
- **Backups:** a verified whole-database backup is taken while the backend is stopped.
- **Rollback:** each half rolls back on the same database.

## 3. Local rehearsal

The harness is in `/home/node/artifacts/till-m7d-rehearsal/`.

**What was real:**
- the package scripts, checker and probe;
- a schema v5 database reconstructed in the earlier v5 rehearsal, with the audited correction applied;
- the source swap and the change-list check;
- real backend processes from each image's frozen source, in mock mode (`fe29b70` before, `9ba6bda` after), so the capability difference was observed for real;
- a real Vite build of the companion for the public origin;
- real HTTP, WebSocket and CORS checks through a gateway stand-in.

**What was stood in:**
- **Docker:** a stateful shim.
- **Nginx:** stand-in; `-t` is simulated.
- **Quick Tunnel and other processes:** a named `cloudflared` process serving `/ready`, an unrelated `cloudflared` and an unrelated container.
- **Webhook:** `getWebhookInfo` returns a canned reply.
- **Boundary:** the reconstruction has a different boundary digest, so the rehearsal copy of the checker carries that one constant changed. The shipped checker keeps the live digest `6c331a8f…5930`.
- **Probe:** it ran against the mock database, so it saw `mode=mock`, and the audit check used a mock order (`standard`). On ZimaOS it expects `testnet-demo` and `allocation_correction` for `TILL-T6VY9DN42UHQ`.

| Run | Result |
|---|---|
| Stages 1–6 | all **PASS**. Stage 1 recorded the old backend without capabilities. Stage 4 recorded all four M7C capabilities and the audit page. Stage 6 proved the preservation checks. |
| `rollback-web`, `rollback-backend` | **PASS**: previous images on the same database, ledger compare PASS, old backend again without capabilities |
| N1 Telegram update pending | refused at stage 1 (ledger preflight) |
| N2 package file altered | refused at stage 1 (checksums) |
| N3 running backend not `fe29b70` | refused at stage 1 (container gate) |
| N4 live source export drifted | refused at stage 2 (change list) |
| N5 ledger row changed after the baseline | refused at stage 4 (ledger compare) |
| N6 Till config file changed | refused at stage 6 (preservation) |
| N7 unrelated cloudflared vanished | refused at stage 6 (preservation) |
| N8 stage run out of order | refused |

**Defects the rehearsal found in the package and fixed before release:**
1. `curl … | grep -q` under `pipefail` could fail a correct CORS or asset check, because `grep` exits early and `curl` then gets SIGPIPE.
2. The same pattern in the startup fault scan could hide a fault.
3. The probe's privacy check flagged the delivery-status fields `telegram_sync_pending` and `telegram_error`, which are shown by design. It now checks only the identifier fields, which the backend removes as specified.

Also during the rehearsal, three orphaned mock-only servers from earlier integration-test runs, with temporary databases, were stopped by PID.

**Not proven by the rehearsal:**
- Docker builds on ZimaOS with the recorded base digests, and `nginx -t` on the real image;
- the real tunnel, webhook, Telegram and Toncenter;
- uid/permission behaviour on the host;
- the exact live source export. Stage 2 refuses any drift from the reviewed model.

## 4. Mac acceptance kit

The kit is `/home/node/artifacts/till-m7b-sim/`, with bundle `till-m7d-9ba6bda.bundle` and `kit.env` set to `9ba6bda`.

`CHECKLIST.md` changes:
- **§0A** lists the open items from docs/53 §1.1.
- **New §4B** has rows E-01 to E-11 for the editor.
- **M-05, X-06 and X-07** are rewritten for the new editor.

Rehearsed here (Python and simulator stand-ins): the upgrade of an existing `6c2d115` clone to `9ba6bda` passes, with locked dependencies and the simulator detected.
