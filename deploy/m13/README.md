# Till M13 deployment package: M7D 9ba6bda (schema v5) → release candidate (schema v7) — DO NOT RUN UNTIL APPROVED

Target: the commit in `TARGET_SHA` (filled in when the package is published with `mkpkg.sh`). Plan: docs/90 §3–§4 and docs/91 §2.1 B-2.
The package replaces the backend image (`till6c-backend:9ba6bda` → `till6c-backend:<RC short SHA>`) and the companion/gateway image (`till6c-web:<RC short SHA>`). It **migrates** the live database from schema v5 to v7 once, offline, after a verified whole-database backup.

It never provisions a merchant, resets a checkpoint, rotates the tunnel, registers the webhook, reads a secret's contents, deletes a database, prunes images, kills processes by pattern, or touches a non-Till container or cloudflared process. Issuing seller 1's console key is a separate, explicitly flagged step.

## Before you start

- **Approval.** Live deployment, the production migration and live payments need Johaan's explicit approval (docs/90, docs/91 B-9).
- **Quiet period.** Stage 1 and stage 3 refuse while an order is pending or underpaid, or a Telegram receipt update is pending. Let orders settle or expire first.
- **Downtime.** Stage 3 stops the backend for about a minute (backup, migration, checks, start).
- **Sessions.** The stage 1 probe runs against M7D, which has no logout route, so it revokes every seller-1 session. Pair the simulator again afterwards. The RC probe (stages 4 and 6) logs out only its own session.
- **Telegram prerequisites (checked in stage 1, metadata only):**
  - `secrets/telegram.token` and `secrets/telegram-webhook.secret` exist, are regular non-empty files, and have mode 0600 or 0400;
  - `config/testnet-public.json` has `PUBLIC_BASE_URL` equal to `config/public-origin.txt`;
  - `app.live webhook-info` (read-only `getWebhookInfo`) reports `status: checked`, `url_matches_config: true` and `has_delivery_error: false`. It never prints the URL itself: `url_matches_config` compares the registered URL with the config's `PUBLIC_BASE_URL` + `/telegram/webhook`, and the previous check proves `PUBLIC_BASE_URL` is the public origin. Together they bind the webhook to `<public origin>/telegram/webhook`. Stages 4 and 6 repeat both checks.
- **Merchant limit.** At most **five merchants per process** at the 5 s poll interval (docs/90 §2). Stages 1, 3, 4 and 6 and `status` print the merchant count and a `WARNING` above five.
- **Gateway routes.** Stage 2 refuses unless the RC's `deploy/m6c/nginx.conf` proxies the merchant console routes (`/merchant/*`, `/session/logout`) and still does not publish `/merchants` (self-service registration). Stages 5 and 6 confirm it through the public origin: an unauthenticated `/merchant/me` must get the backend's 401.

## Run

Copy this folder to `/tmp/till-m13-staging` on ZimaOS. In a root shell (`sudo -i`):

```sh
cd /tmp/till-m13-staging && sha256sum -c SHA256SUMS
bash deploy.sh 1 2>&1 | tee -a deploy.log   # preflight; live keeps serving
bash deploy.sh 2 2>&1 | tee -a deploy.log   # extract, verify change list and gateway routes, build both images offline
bash deploy.sh 3 2>&1 | tee -a deploy.log   # stop, verified v5 backup, migrate v5 -> v7, readiness, audit, backup-check, start RC
bash deploy.sh 4 2>&1 | tee -a deploy.log   # probe: watcher, totals, capabilities, audit page, ledger, webhook
bash deploy.sh 5 2>&1 | tee -a deploy.log   # companion/gateway swap, merchant console routes
bash deploy.sh 6 2>&1 | tee -a deploy.log   # 120 s polling, one restart, preservation proof
```

Each stage prints `STAGE n PASS` and refuses to run before the previous one passed. Stop at the first `STOP:` line and send `deploy.log` plus `/DATA/AppData/till-demo/backups/m13-<short>/`. No secret is written there.

### What stage 6's preservation proof checks

It compares the stage 1 snapshot with now, lists **every** difference, then stops if any of them is fatal.

- **Config file digests, secret file metadata and the database inode:** must be identical. Secret contents are never read.
- **cloudflared:** every stage 1 process must still run with the same role, and the Till tunnel (metrics `127.0.0.1:18682`) must be exactly the stage 1 PID.
  - A new Till-role process stops the stage.
  - A new other cloudflared process is checked by its arguments only, which are never printed. If any argument references Till (`:18680`, `:18681`, `:18682`, or the public origin's host), the stage stops. Otherwise it is listed as `NOTE: … not started or touched by this package (left running)`.
- **Non-Till containers:** every stage 1 container must be present with the same ID, name and state. New ones are listed as `NOTE` (ID and name).

Stage 6 can be rerun after such a stop (stage 5 passed, the RC running). It keeps earlier `after-*` snapshots as `after-*.failed-<time>`, and it stops and starts the backend once more.

### What stage 3 checks

1. Ledger preflight on the running M7D. Then stop it and confirm: no handle, no WAL.
2. Backup with `cp -p` while stopped. The backup must have the same SHA-256 as the stopped file, pass `integrity_check`, and have `user_version` 5. Its digest is recorded in `backup.sha256`.
3. Read-only baseline of every row (`till_m13_check.py facts`).
4. `python -m app.cli migrate --backup-verified` with the **RC image**. The output must start with `Schema v7 ready` and report both ledger digests `(identical)`.
5. `till_m13_check.py migrated` confirms:
   - every v5 row is byte-identical (`till_schema_meta` may only gain rows);
   - exactly the five v7 tables were added;
   - each merchant has one profile;
   - there is no credential or audit row yet;
   - the boundary and checkpoints are unchanged.
6. `diagnose`: the stderr readiness table must show seller 1 as `audited` or `legacy_unattested`, `eligible`, with its checkpoint `present`. It is **never `unverified`**.
7. `audit`: no record yet.
8. `backup-check` against the verified v5 backup. Expect **exit 3**: a restore would drop only the tables the migration added. Any other difference stops the stage.
9. Swap the source exports, start the RC, and read the startup readiness table in the backend log (same rule as step 6).

## Optional: seller 1's console key (separate, explicit)

```sh
bash deploy.sh key --issue-seller-1-console-key 2>&1 | tee -a deploy.log
```

This stage runs only after stage 6, and only with the flag. It creates the new directory `/DATA/AppData/till-demo/keys-m13-<short>/` (mode 0700, owned by the runtime user) and runs `merchant-key --merchant 1 --key-file …/seller-1.console-key`. The key is written once to a NEW 0600 file and is **never printed**; Till stores only its hash. The stage then checks that `audit --merchant 1` shows exactly one `merchant-key` record.

Hand the key to the merchant privately and never paste it into chat or a log. A second run refuses. Rotating the key later is an operator decision, made with `till_python -m app.live merchant-key --merchant 1 --key-file NEW` (see `operator-functions.sh`).

## Onboarding merchant B (operator-run; documented only; the package never runs it)

This needs `--authorize-live-services` (it reads the testnet chain) and the separate approval for live acceptance (docs/91 B-8). It follows docs/86 §3 and docs/90 §3 step 8.

```sh
export TILL_ROOT=/DATA/AppData/till-demo; . /DATA/AppData/till-demo/source/deploy/m6c/operator-functions.sh
# 1. Read-only plan. It binds the name, the RECEIVING address (never a seed phrase or key), the zone
#    and the captured head.
till_python -m app.live merchant-plan --config /run/till-config/testnet-public.json --authorize-live-services \
    --name "Merchant B" --wallet <testnet receiving address> --timezone <IANA zone>
# 2. Review the printed disclosure with the merchant, then provision exactly that plan. The console key goes to
#    a NEW 0600 file in a NEW directory owned by the runtime user (uid 10001), mounted only for this command.
install -d -o 10001 -g 10001 -m 0700 "$TILL_ROOT/keys-merchant-b"
docker run --rm --init --network host --read-only --cap-drop ALL --security-opt no-new-privileges \
    --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
    --mount "type=bind,src=$TILL_ROOT/state,dst=/var/lib/till" \
    --mount "type=bind,src=$TILL_ROOT/config,dst=/run/till-config,readonly" \
    --mount "type=bind,src=$TILL_ROOT/secrets,dst=/run/till-secrets,readonly" \
    --mount "type=bind,src=$TILL_ROOT/keys-merchant-b,dst=/run/till-keyout" \
    -e "TILL_APP_COMMIT=$(cat "$TILL_ROOT/source/RUNTIME_BASE_SHA")" --entrypoint python "$(till_image)" \
    -m app.live merchant-provision --config /run/till-config/testnet-public.json --authorize-live-services \
    --name "Merchant B" --wallet <same address> --timezone <same zone> \
    --confirm-merchant <value printed by merchant-plan> --key-file /run/till-keyout/merchant-b.console-key
# 3. Check: one provisioning audit record, and merchant B audited.
till_audit --merchant 2
till_merchants
```

The running backend adds the new merchant's watcher on its next poll cycle. No restart is needed. Check `bash deploy.sh status`: it warns above **five merchants**. Hand over the key file and the `https://t.me/<bot>?start=m_<slug>` link privately (docs/86 §3, step 5).

## Recovery: stage 3 stopped after the migration (`resume-3`)

Package 11d7ef4's stage 3 mounted the backup-check copy READ-ONLY. The backup is a WAL-mode SQLite file, and even a read-only open must create a `-shm` beside it. So `backup-check` refused (`BLOCKED (backup_refused)`, exit 2, empty stdout) and the gate stopped with a `JSONDecodeError`. This happened **after** a verified migration and **before** the source swap. The database is the migrated v7 file, the M7D container is stopped, and the service is down.

Fixed packages mount the dedicated copy in `backups/m13-<short>/check/` read-write. The copy is owned by the runtime user, and `backups/m13-<short>/backup/` is never mounted. The copy is compared byte for byte with the verified backup before and after the check. Only SQLite's `-shm`/`-wal` side files may appear beside it. The gate reads the exit code and stderr first.

`bash deploy.sh resume-3` continues exactly that state and **never migrates again**. It refuses unless **all** of these hold:
- stage 2 passed and stage 3 did not;
- `backup.sha256` verifies;
- `migrate.txt` starts with `Schema v7 ready` and reports both digests `(identical)`;
- `migrated.txt` ends with `RESULT: PASS`;
- `baseline.json` (and `baseline-v5.json`) are present;
- the running source export is M7D;
- `source.new-<short>` is the target, with this package's helper;
- the RC images match their stage 2 ids, and the M7D images match theirs;
- `till6c-backend` is the stopped M7D container (no handle, no WAL);
- the live file is schema v7 and equals `baseline.json` row for row.

It then:
1. keeps the failed `backup-check-3.json*` files renamed `*.failed-<time>`;
2. reruns readiness and audit read-only, then the fixed backup-check and its strict gate;
3. swaps the source exports, starts the RC, and records stage 3.

Stages 4–6 follow unchanged. `bash deploy.sh rollback` also works from this state: it restores the verified v5 backup and starts M7D.

**A recovery package keeps the original target.** `TARGET_SHA`, the bundle and the change list stay those of the published RC, because the host's work folder, `source.new-<short>` and the images are keyed on it. Only the scripts come from the fix commit. The manager builds it with:

```sh
bash deploy/m13/mkpkg.sh --scripts-from <fix commit> <published RC commit> <new output dir>
```

The package carries `SCRIPTS_SHA` (covered by `SHA256SUMS`), and every stage prints it with the target. `deploy.sh` binds itself to the host state in five ways:
- the work folder `backups/m13-<short>` is keyed on `TARGET_SHA`;
- the stage marks must be present;
- the image ids recorded in stage 2 must match, along with their revision label;
- `source.new-<short>/RUNTIME_BASE_SHA` must equal `TARGET_SHA`;
- the bundle file name must match `TARGET_SHA`.

The bundle is byte-identical to the published package's. Compare its `SHA256SUMS` line.

## Rollback

After a migration, rollback **restores the verified v5 backup**. Same-database rollback is impossible: M7D refuses schema v7.

```sh
bash deploy.sh rollback 2>&1 | tee -a deploy.log
```

Steps:

1. Stop the RC backend.
2. Run `backup-check` (RC image) against the verified v5 backup and print every difference.
   - If a restore would discard anything besides the migration's own tables and session rows (for example payments, orders or customers recorded since the backup), the rollback stops.
   - In that case, reconcile real testnet payments from the chain first (docs/90 §4). Then rerun with `bash deploy.sh rollback --accept-loss`.
3. Keep the v7 file (and any `-wal`/`-shm`) **renamed** as `live-testnet.db.v7-rolled-back-<time>`. It is never deleted.
4. Copy back the verified backup and verify it byte for byte against the v5 baseline.
5. Swap the source exports back (the RC export is kept, renamed).
6. Start `till6c-backend:9ba6bda` (the image id recorded in stage 1) and probe it.
7. If stage 5 ran, also start the recorded previous companion image.

Rollback also works when stage 3 stopped midway (backend stopped, before or after the migration). `bash deploy.sh rollback-web` reverts only the companion; the M7D companion has no merchant console.

## Retry after a stop

A stop before stage 3 changed nothing but the work folder (and, in stage 2, the new source export and images). Stage 1 refuses while `backups/m13-<short>/` exists. Keep it for evidence by renaming it, never deleting it:

```sh
mv /DATA/AppData/till-demo/backups/m13-<short> /DATA/AppData/till-demo/backups/m13-<short>.failed-$(date -u +%Y%m%dT%H%M%SZ)
```

Also rename `source.new-<short>` if stage 2 created it. Images built by stage 2 must be inspected, not overwritten: stage 2 refuses an existing tag.

## Tools

Each stage first checks for exactly the external commands the script uses:

`basename cat chmod cmp cp curl date dirname docker grep gzip head id install mv python3 sed seq sha256sum sleep stat tail tar wc`

All of them were used by earlier live runs on this host. ZimaOS has no `xargs`, `diff` or BusyBox, so the script uses none of them. If a command is missing, the stage stops before changing anything. The package was rehearsed with a PATH holding exactly these tools.

## Files

| File | Purpose |
|---|---|
| `deploy.sh` | the stages, `resume-3`, `key`, `rollback`, `rollback-web` and `status` |
| `till_m13_check.py` | read-only ledger gates: `facts`, `preflight`, `compare`, `migrated`, `merchants` (standard library only) |
| `till_m13_probe.py` | authenticated read-only probe (runs inside the backend image it probes) |
| `operator-functions.sh` | `till_python` (image follows `source/RUNTIME_BASE_SHA`), `till_merchants`, `till_audit`, `till_readiness` |
| `expected-changes.txt` | the reviewed list of paths that differ between the running M7D export and the RC export |
| `TARGET_SHA` | the release candidate commit |
| `till-m13-<short>-bundle.tar.gz` | `git archive` of the RC plus `RUNTIME_BASE_SHA` |
| `SHA256SUMS` | the manifest |

## Publishing and rehearsal (repository only; not part of the package)

- **Publish:** `bash deploy/m13/mkpkg.sh <RC commit> <new dir>` builds the package for one RC commit.
  - It writes `TARGET_SHA` and the bundle (`git archive` + `RUNTIME_BASE_SHA`).
  - It generates `expected-changes.txt` against a model of the running M7D export: the published M7D bundle, the M7D helper and the markers.
  - It writes `SHA256SUMS`.
  - Review the generated change list before publishing. The `expected-changes.txt` committed in this folder is the reference list for the `m13/backend` application commit only.
- **Rehearse:** `RH_PY=<python with backend requirements> RH_NODE_MODULES=<g2-app/node_modules> bash deploy/m13/rehearsal/rehearse.sh <new dir> [RC commit]`.
  - It uses `backend/tools/m7d_migration_rehearsal.py` to have the M7D code write the v5 database.
  - It runs every stage, the key stage and the rollbacks, plus refusal cases, with stand-ins on a restricted PATH.
  - Stand-ins: a Docker shim, a curl shim, a gateway that routes what the image's own `nginx.conf` routes, a tunnel `/ready`, and named `cloudflared` processes.
  - The backends run the images' real source in mock mode. Migration, checks, readiness, audit, backup-check, merchant-key and restore run the real code on the rehearsal database.
  - Before each backend "container" starts, the image's own `app.live` `serve` runs on the rehearsal config, secrets and database up to `create_app`. Its real validation and its real startup readiness table go to the container log.
  - `webhook-info` is the image's own command with only the Telegram HTTP call replaced by a canned `getWebhookInfo` reply. Its printed JSON is the real output shape. `RH_WEBHOOK_URL` and `RH_WEBHOOK_ERROR` drive the negative cases.
