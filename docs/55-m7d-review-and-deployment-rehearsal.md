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

## 5. Mac acceptance on `9ba6bda` (operator report)

Source: the operator's report. The manager did not inspect the screenshots or logs. Mock payments and mock Telegram only.

| Reported PASS | Checklist IDs |
|---|---|
| Updated kit setup (upgrade to `9ba6bda`) | §0 |
| Startup focus on Active Queue when an alert exists | C-01 |
| Progressive editor 5 → 1 → 0.1 GRAM | E-01, E-03 (stage progression) |
| 7.5 GRAM custom amount to the 32-character customer, settled | E-08 |
| Full 32-character username | X-03 (focused form) |
| Discard focused first on the confirm card | E-08 / X-05 (default focus) |
| Mock settlement and daily accounting | E-08 |

**Order and totals:**
- **Order:** `TILL-CPP79X6CV2H3`.
- **Final summary:** 2 paid, 27.5 GRAM, 2 existing problems. That is the earlier 20 GRAM sale plus 7.5 GRAM, all on Nov 27 in Asia/Dubai.
- **The two problems** are the two `after_paid` extra payments from the M7C run. They are recorded and are not sales.

**Not reported, still open:** see §6. Paid flows are **not** to be repeated: 0.5/0.2+0.3 (M7B), 1.3 and 20 (M7C), and 7.5 GRAM to the 32-character customer (M7D).

## 6. Remaining acceptance, after 9ba6bda

**Mandatory manual checks** need the real simulator: native events, rendering and fit, network loss. None needs a payment.

| ID | Check |
|---|---|
| R-1 | Editor limits on screen (E-02, E-06): `Max 20 GRAM` / `Up: max`, `Min 0.1 GRAM` / `Down: min`, with no wrap at either end |
| R-2 | Locked screen, Edit Again and Back to Presets (E-05, E-07): Back leaves the hub amount unchanged |
| R-3 | Double-tap inside the editor exits natively, and nothing is sent (E-10) |
| R-4 | Discard on a chosen-terms card creates nothing (X-05), and Repeat Charge sends nothing before Send (X-08). Watch the payment tab and the Telegram log. |
| R-5 | Offline guard (S-05) and unpaired guard (S-06) |
| R-6 | System Status `Session active`, with no "Re-pair" (C-04) |
| R-7 | Glasses/companion parity, fit, and lag/flicker on the editor and the confirm card (E-11, P-01..P-03) |

**Optional manual checks:**
- C-02: Home focus without an alert.
- X-01: hub default.
- X-04: preset to the 32-character customer.
- X-09: the end of `[Load Older]`.
- X-03: the unfocused handle form.
- M-09: the underpaid screenshot (the flow already passed).
- S-07: expiry.

**Automated coverage only**, deliberately not repeated by hand:
- **Gesture counts and step snapping:** every tenth from 0.1 to 20 in all stages (2,430 frames, Argon).
- **Safety:** 3,000 editor-heavy random walks, plus the M7B/M7C property suites. `confirm` is sent only from Send; Discard is the default focus.
- **Mixed versions:** the pre-M7C backend.
- **Back while editing:** long press is gated off.
- **Not producible in mock:** delayed-confirmation and correction audit pages, rosters over 20, 19.999999999 GRAM. The live correction audit page is checked by deployment stage 4, and by the read-only live check L-04.

## 7. Deployment readiness (prepared, not executed)

The package is unchanged: `/home/node/artifacts/till-m7d-deploy/` targets `9ba6bda`. This commit only adds documentation.

**Operator preconditions before stage 1:**
- No pending or underpaid live orders, and no Telegram update pending. Stage 1 refuses otherwise.
- The Till tunnel is running on metrics `127.0.0.1:18682`, and the public origin answers.
- A root shell on ZimaOS. Check `df -h /DATA /var/lib/docker` first: the two image builds, the source export and the database backup need space. The script does not check disk space itself.
- Approval to run stages 1–6. The probe revokes seller sessions, so the simulator must pair again afterwards.

The 0.3 GRAM live charge (L-07 to L-09) needs separate approval after stage 6 and the read-only checks L-01 to L-06.

## 8. M7D Mac acceptance complete; deployment approved (2026-11-26)

The operator reports all seven mandatory checks PASS on `9ba6bda`:

| ID | Result |
|---|---|
| R-1 | PASS: minimum and maximum limits, no wrapping |
| R-2 | PASS: Edit Again, and Back to Presets |
| R-3 | PASS: native double-tap exit |
| R-4 | PASS: Discard and Repeat Charge safety |
| R-5 | PASS: offline, unpaired and re-pairing |
| R-6 | PASS: Session active, watcher healthy |
| R-7 | PASS: glasses and companion match, no visible clipping, no noticeable lag or flicker |

The optional items in §6 remain unverified by hand. They are covered by automated tests as listed there.

The owner approved the six-stage deployment of `9ba6bdabd4da5c1ee0633b92f6061b544b7fa349` on ZimaOS, followed by the read-only live checks L-01 to L-06. The 0.3 GRAM charge (L-07 to L-09) still needs separate approval.

**Execution path.** This T3 container has no access to the ZimaOS host:
- no `/DATA/AppData/till-demo`;
- no Docker socket;
- no SSH credentials;
- no linked T3 environment.

So the operator runs each stage in a ZimaOS root shell, as with every earlier live change, and the manager verifies each stage's log before the next one.

## 9. ZimaOS stage 1 stop and package revision 2 (2026-11-26)

**Operator report.** Stage 1 stopped safely at line 164 with `xargs: command not found` (exit 127). ZimaOS has neither `xargs` nor BusyBox.
- Package checksums had passed.
- 132 GB is free.
- The database is untouched.

**What that attempt had done before stopping:**
- read-only checks;
- created `backups/m7d-9ba6bda/`;
- recorded the current web image name and backend image ID there.

There was no probe, no session revocation and no container change.

**Cause.** The config/secrets snapshot used `find | sort -z | xargs`. The local rehearsal had a full GNU userland, so it could not catch this.

**Revision 2.** Still target `9ba6bda`, with no application code change and no verification removed or weakened.
- **Unproven commands replaced:**
  - `find | xargs sha256sum` and `xargs stat` are replaced by `python3 -I` with `os.walk`. Config files keep their content digests. Secret files are still only `lstat`'d for mode, owner, size, mtime and inode, never read.
  - `diff` is replaced by `difflib` from the Python standard library.
  - `ls | grep` is replaced by a shell glob.
  - `grep -Eo | head` for the asset path is replaced by a Python regex.
- **New tool gate.** Each stage first checks for exactly the external commands the script uses: `awk basename cat chmod cmp cp curl date dirname docker grep gzip head id install mv python3 sed seq sha256sum sleep sort stat tail tar wc`. If any is missing, it stops before changing anything. Every one was used by earlier live runs on this host. `gzip` is used through `tar -xzf`, as in the live `restart.sh`.
- **Rehearsal on a restricted PATH** holding only those tools, plus `bash` and the Docker/curl stand-ins. This caught one more hidden dependency (`gzip`, via `tar -xzf`), now gated.
  - Stages 1–6, both rollbacks and `status` pass.
  - N1–N8 pass again.
  - N9: a missing tool stops stage 1 before the work folder is created.
  - N10, the exact ZimaOS retry state: stage 1 refuses while the partial work folder exists, and passes after it is renamed.
- **Unchanged:** the source bundle, change list, ledger checker, probe and operator helper are byte-identical to revision 1.
- **Published package:** `deploy.sh`, the probe, helper, change list and bundle are byte-identical to the rehearsed copies. The checker differs only in the documented rehearsal boundary constant.

**Package location:** `/home/node/artifacts/till-m7d-deploy/`. The `SHA256SUMS` manifest has SHA-256 `927577e67d0772038165a3d0c414c9f48cc2b648e36356d0271e6ddf87b8c175`. Retry steps are in its README: rename the partial work folder (never delete it), replace the staging folder, and start again at stage 1.
