# 95. M14 publication readiness: secret audit, non-custodial verification, repository hygiene

**Owner:** manager (Claude Opus 5.5), handled directly (no worker). **Base:** `m13/integration` `fbffc9d` (application identical to RC `11d7ef4`, deploy scripts `87a4f38`). **No product change.** The ZimaOS deployment was not touched.

## 1. Secret audit

**Tools:**
- Gitleaks 8.30.1, the official release binary, SHA-256 verified against the release checksums.
- Targeted pattern checks (`manual_scan.py`, kept outside the repository).

**Coverage:**

| Scope | What was scanned | Result |
|---|---|---|
| Git history, every ref | `gitleaks git --log-opts=--all`: all 237 commits that change content, reachable from all 110 local branches, the 6 `origin/*` refs and the 338 T3 checkpoint refs. The other 320 commits are empty checkpoints and the 20 merges add no content of their own. | 2 findings, both **false positives** (below) |
| Every file version ever committed | All 1,226 unique blobs reachable from any ref, extracted and scanned with `gitleaks dir`. This also covers merge resolutions. | 7 findings, all the same 2 false positives in earlier versions of the same files |
| Working tree | `git status --ignored`: no untracked files. The only ignored outputs are `g2-app/out.ehpk`, `g2-app/dist/`, `probes/stt/out/`, the venv and `node_modules`. | Nothing private outside Git |
| Release artifacts | `/home/node/artifacts/till-m13-recovery-2/` (deployment package and bundle) and the Mac kit `till-m7b-sim/` (archives expanded) | 1 finding: the same README false positive inside the bundle |

**False positives:** in every case, the matched text is shown here redacted.
- `deploy/m6c/README.md` (and earlier `README.md` versions): the prose phrase "Deepgram/Anthropic configuration" matched the generic-api-key rule.
- `docs/references/env.example`: an empty `TONCENTER_API_KEY=` template line; the rule matched across into the next line.

**Targeted checks across all 1,226 blobs:**

| Check | Result |
|---|---|
| Telegram bot tokens (`<digits>:<35 chars>`) | 0 |
| Anthropic (`sk-ant-`), OpenRouter (`sk-or-`), generic `sk-` keys | 0 |
| Deepgram key assignments, webhook-secret assignments | 0 real. 1 match is a test constant in `test_m11_support.py`, a synthetic value. |
| PEM private keys, AWS and GitHub tokens, bearer headers | 0 |
| Till merchant console keys (`till_mk_…`) | 0 |
| Seed-phrase-like sequences (24 words) | 0 |
| 64-hex strings (619) | All classified: SHA-256 digests and lockfile hashes (370), raw testnet addresses (151), transaction hashes and recorded fixture identities (98). None appears in a key, secret or seed context. |
| Databases, `.env`, logs, PEM/key files, backups, `.ehpk` | None ever committed |
| Screenshots | 56 PNGs from the mock (SIMULATION) companion. The console-key screenshot is masked, and the seed screenshot shows only the refusal message. |
| Emails | Only placeholder domains (`example.*`, `testnet.example`), plus 2 public npm-maintainer addresses of the Even Hub SDK in `g2-app/FINDINGS.md`. Those are redacted in the current tree and remain in history. |
| Production details | The receiving address is a public testnet address that appears in every payment link by design. The bot name `@TillPaymentsDemoBot` is public. No Quick Tunnel URL, chat ID, IP address or ZimaOS credential is present; the only tunnel hostnames and private IPs are example values in tests. |
| Personal data | The repository owner's own Telegram handle `@johaan_jis` is used deliberately as a demo customer name in voice tests and examples (19 commits). It is not a credential; publication is the owner's decision. Fixture customers (`alex`, `bob`, `maria_*`) are synthetic. |

**Verdict:** no real credential, private key, seed phrase, live database or customer record exists in any ref. Publication is **not** blocked by the secret audit, and nothing needs rotating.

## 2. Non-custodial verification

Verified in the code; the details are in `SECURITY.md`.

- **Funds go to the merchant:** payment links are built only from the order's seller `wallet_address`, testnet sellers only (`payment_page.py:123-143`, `payments.py:135-161`).
- **No custody:** receivers cannot be changed (`schema.sql:130`, `main.py:837`), and there is no Till wallet anywhere.
- **No signing:** no TON SDK, NaCl or ed25519 library and no key handling in `backend/requirements.lock`, `pyproject.toml` or `g2-app/package.json`, and no code that builds or broadcasts a transaction.
- **No keys collected:** seed and private-key refusal (`merchants.py:102-143`, `merchant-api.ts:114`).
- **Public data:** HTTPS GET only to `testnet.toncenter.com` v3 (`watcher.py:351-452`). The deployment passes no Toncenter key.
- **Voice cannot pay:** the only order path is `confirm` with the server-issued draft id (`main.py:1140-1155`). Voice and Ask Till have no draft and are read-only (`voice.py`, `assistant_runtime.py`, `assistant_queries.py`). Tests: `test_voice_session.py`.

## 3. Repository hygiene (this milestone)

- **`.gitignore`:** now also excludes `secrets/`, `keys*/`, `*.console-key`, `*.token`, `*.secret`, `*.pem`, `*.key`, `*.p12`, `*.mnemonic`, `backups/`, `state/`, `*.log`, `*.bak`, `*.ehpk`, `node_modules/`, `dist/`, `.vite/`, `.till/` and `till-voice-keys/`. No tracked source file is ignored.
- **Example configuration:**
  - `.env.example` (mock mode, no credentials);
  - `docs/references/testnet-public.example.json` (placeholders);
  - `deploy/m6c/testnet-public.template.json`.
- **Removed from the tree:** the tracked macOS `.DS_Store`, which only recorded a folder named `docs`.
- **README setup:** smoke-tested from the documented commands. `app.cli provision` printed a pairing code, Uvicorn served `/health` in mock mode, and `app.cli pair` issued a new code.
- **New documents:** `README.md` (rewritten, with logo and demo video), `SECURITY.md`, `SUBMISSION.md`, and the logo `docs/assets/till-logo.png` (EXIF stripped).
- **LICENSE:** none yet. Recommendation: **MIT**. It matches the Even Hub template's MIT notice that is already kept, and is the usual choice for hackathon code. Adding it is the owner's decision.

## 4. Remaining publication items (owner)

1. Choose a LICENSE (recommended: MIT).
2. Decide whether `@johaan_jis` may stay in tests and examples. It already appears in commits that would become public; removing it from history would need a history rewrite, which is not approved.
3. Approve the visibility change (private → public) after reviewing this report.
4. Event items (docs/93 §6): confirm the deadline, track and eligibility, then submit the DoraHacks entry with the video and repository URLs.
