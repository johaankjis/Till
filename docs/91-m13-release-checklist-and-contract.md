# 91. M13 release checklist and contract: release candidate and controlled testnet launch

**Owner:** manager (Claude Opus 5.5).
**Base:** `m13/integration` starts at the M12 kit commit `f3a0554` (application `8086f57`, Argon APPROVED; Mac U-1..U-4 and T-1 PASS, docs/89). Workers branch from the commit that adds this document.
**Feature freeze.** M13 adds no feature. Code changes are allowed only to close a confirmed launch blocker listed in §2.

## 1. Deployment topology (from the M7D record; not live-inspected)

This container has no access to the ZimaOS host (no `/DATA/AppData/till-demo`, no Docker socket, no SSH, no linked environment; docs/55 §8). The facts below come from docs/55, docs/56 and the M7D package. The operator re-confirms them read-only in the deploy package's stage 1.

| Item | Value |
|---|---|
| Host | ZimaOS, root shell, `TILL_ROOT=/DATA/AppData/till-demo` |
| Backend | container `till6c-backend`, image `till6c-backend:9ba6bda`, host network, `127.0.0.1:18681`, one worker |
| Companion / gateway | container `till6c-web`, Nginx, `127.0.0.1:18680`; serves the compiled companion and proxies `/health /pair /seller/* /orders/* /pay/* /telegram/* /ws` |
| Tunnel | dedicated cloudflared **Quick Tunnel** (`*.trycloudflare.com`), metrics `127.0.0.1:18682`. **The public URL changes whenever the tunnel restarts.** |
| Database | `state/live-testnet.db`, **schema v5**, one merchant (seller 1, receiver `0QB9Bal8…8axv`) |
| Secrets | `secrets/` (Telegram token, webhook secret); mounted read-only into the backend only |
| Bot | `@TillPaymentsDemoBot`, webhook to the tunnel origin |
| Record | `backups/m7d-9ba6bda/`, `source.fe29b70`: keep untouched |

## 2. Release checklist

### 2.1 P0 launch blockers

| # | Blocker | Owner | Closes when |
|---|---|---|---|
| B-1 | Watcher pacing test failed once on the Mac (`min_read_spacing_s` 1.37 < 1.40) | backend | Cause proven; production pacing guarantee shown; test not weakened and stable under CPU load |
| B-2 | No deployment package for 9ba6bda → RC with the v5 → v7 migration (the M7D package never migrates) | backend | `deploy/m13/` staged package: preflight, build, stop + verified backup + migrate, probe, web swap, observe; rollback by verified restore + M7D images; rehearsed with stand-ins on a restricted PATH |
| B-3 | Production-shaped v5 → v7 migration not rehearsed on a v5 file written by the **M7D binary itself** | backend + manager | A v5 database produced by `9ba6bda` code (orders, payments, late correction, delayed confirmation, Telegram receipts, checkpoint) migrates with an identical ledger digest; M7D refuses v7; restored backup reopens in M7D |
| B-4 | Even Hub package is a probe: `app.json` says `com.till.g2probe` / "Till G2 Probe" / 0.1.0 and requests `g2-microphone` | frontend | Release `app.json` and `.ehpk` that meet the **current** official requirements; microphone permission removed (microphone stays disabled); version 1.0.0; package identity flagged for operator decision |
| B-5 | The packaged app embeds its backend origin at build time (`VITE_API_BASE_URL`), but the Quick Tunnel origin is ephemeral | **operator** | A stable HTTPS origin (named tunnel or domain) is chosen; the package is built against it. Until then the package can only be built for a stated origin and must be rebuilt if it changes |
| B-6 | Normal (non-preview) build must expose no mock or registration control against a testnet backend | frontend (verify) + manager | Automated test on the production build plus manager browser check |
| B-7 | Submission rules (docs/82 §1): deadline, LICENSE, `.ehpk` requirement, repo visibility, history secret scan | **operator** (manager prepares) | Operator confirms on the official pages |
| B-8 | Controlled live acceptance with two merchants (docs/92) | **operator**, approval | All steps PASS |
| B-10 | Packaged-app WebView `Origin` unknown: the backend accepts only listed `https://` origins (refuses `null`); Even Hub docs do not state whether the `https://` whitelist covers `wss://` | **operator** (beta install) | Observed on a beta install; a backend change only if evidence requires it (docs/93 §2) |
| B-11 | Gateway did not proxy `/merchant/*` and `/session/logout` (found by backend) | backend (handoff) | Fixed in `deploy/m6c/nginx.conf` with tests (docs/94) |
| B-9 | Operator approval for deployment, production migration, live payments and submission | **operator** | Explicit approval |

### 2.2 Nonblocking improvements (not done in M13 unless trivial and owned)

- Ask Till splits a backend-shortened name mid-word across pages (cosmetic, docs/89).
- Remaining M12 manual UX checks E-1..E-9 (deferred by the operator).
- Live Toncenter latency against the five-merchant limit: measured during B-8, not before.
- Lens animation flicker: animations stay OFF.

### 2.3 Deferred (not in this release)

- Physical G2 validation; physical G2 microphone; live paid voice (STT/Claude).
- More than five merchants per process; mainnet; self-service registration in testnet.

## 3. Frozen interfaces

No wire, schema or capability change. Schema stays **v7**. `order_detail.exceptions` stays as docs/88 §2.1. Snapshot, `/health`, `/seller/readiness`, `orders_page`, voice and Ask Till frames are unchanged. Any change needed for a blocker goes through the manager first.

## 4. Backend worker (claudeAgent / `claude-opus-5-5`, branch `m13/backend`)

1. **B-1 pacing.** Reproduce the 1.37 s reading (e.g. the M12 test under CPU load or repeated runs). Explain the cause. If the production pacer can let two real request starts come closer than the spacing, fix the pacer. The existing assertion in `test_m12_watcher_readiness.py` must not be edited. Add `test_m13_*` evidence (stress or deterministic clock) that request starts are spaced ≥ 1.5 s.
2. **B-3 rehearsal.** A tool or test that creates a v5 database with the `9ba6bda` code (from `git` objects, read-only, in a temporary directory), populates it through that code, migrates with the RC binary, and compares digests and row counts; plus the M7D-refuses-v7 and restore checks.
3. **B-2 package.** `deploy/m13/`: `deploy.sh` (stages, `rollback`, `status`), a read-only checker and probe, an operator helper, `README.md`. Base it on the M7D package (`/home/node/artifacts/till-m7d-deploy/`, read-only). Keep its guarantees: tool gate (ZimaOS has no `xargs`/`diff`), preflight refuses open orders and pending Telegram updates, verified backup while stopped, config/secret metadata-only snapshots, tunnel PIDs preserved, webhook read-only, other containers untouched. New: explicit `migrate --backup-verified` to v7, readiness table check (seller 1 never `UNVERIFIED`), first `merchant-key` audit row, **rollback = verified restore + M7D images** (same-database rollback is impossible after migration). Rehearse locally with stand-ins on a restricted PATH. No real host, Docker, network or secret.
4. **Checks to report:** merchant checkpoints and attribution independent; five-merchant limit stated in the readiness output or docs; Telegram prerequisites (token/webhook secret files, webhook URL equals the public origin) checked read-only by the package.

**Owns:** `backend/app/` recursively; `backend/tools/`; new `backend/tests/test_m13*.py`; new `deploy/m13/`.

## 5. Frontend worker (opencode / `openrouter/z-ai/glm-5.3`, branch `m13/frontend`)

1. **B-4 package.** Read the current official Even Hub packaging and submission requirements (SDK/CLI docs in `node_modules/@evenrealities/*`, and the public Even Hub developer pages). Produce a release `app.json`: name "Till", version `1.0.0`, **no microphone permission**, any required network/origin declaration. Keep `package_id` unless the requirements force a change, and flag it for the operator. `npm run pack` must produce a valid `.ehpk` offline.
2. **B-6.** A `tests/m13-*.test.ts` proving that a production build configured with a remote HTTPS origin and no `?preview=1` cannot show mock controls, registration or developer controls, and that the voice gate stays closed (no microphone).
3. **Pairing and account management.** Verify the console-key pairing flow and sign-out/re-pair against the real local backend in testnet mode; report.
4. **SDK compatibility.** Confirm SDK `0.0.16`, CLI `0.2.0`, simulator `0.9.5` and `min_app_version`/`min_sdk_version` against current requirements; report any required upgrade **without** upgrading (`package*.json` is protected; ask first).
5. **Store metadata** in `release/evenhub/`: `listing.md` (name, short and long description, category, supported functionality stated honestly, hardware limitations), `privacy.md` text for the store, `onboarding.md` (install and merchant onboarding), and `screenshots.md` (the list of required screenshot sizes and the states to capture). Do not claim physical G2, microphone or mainnet.

**Owns:** `g2-app/src/` recursively; `g2-app/index.html`; `g2-app/app.json`; new `g2-app/tests/m13*.test.ts`; new `release/evenhub/`.

## 6. Manager

Owns `docs/`, `FILE_OWNERSHIP.md`, the kit and the published packages under `/home/node/artifacts/`, and screenshots (`docs/m13-screenshots/`). Integrates backend then frontend, audits every commit's file list, runs the full verification (docs/91 §2 and the brief's Phase 4), commissions the Argon review of the exact RC SHA, and writes docs/92 (controlled live acceptance plan) and docs/93 (submission readiness and privacy).

## 7. Restrictions

Offline only. No mainnet. No testnet transfer. No production database, migration or deployment. No Telegram or Toncenter call. No paid API. No secret read or printed. No push or merge to `main`. No Even Hub submission. Animations OFF. Physical G2 microphone disabled. M7D `9ba6bda` untouched.
