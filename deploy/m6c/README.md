# Till M6C operator procedure — PREPARED, NOT EXECUTED

Runtime source is exactly `50618ca4c2668b21b302495444c77004c20f44b0` (M6D-R2: account-head verification, anchored forward history scan and the 24 h chain-time reconciliation grace with schema v4, on top of the M6D boundary, the R1 provider pacing patch and M6B; [docs42](../../docs/42-milestone-6d-r2-history-head-verification.md)). The `till-m6d-r2-bundle.tar.gz` bundle contains that exported source, plus this `deploy/m6c` and its SHA marker files. Compared with the original M6C bundle (`ebce9c5`), only the backend changed. `g2-app`, `backend/requirements.lock`, `Dockerfile.backend`, `Dockerfile.web` and `nginx.conf` are byte-identical, so an existing `till6c-web:ebce9c5` image stays valid. **If Till is already provisioned and serving on ZimaOS (the `d196617` deployment), follow [§0R](#0r-upgrade-the-running-provisioned-deployment-to-50618ca-m6d-r2-backend-only--do-not-run-until-approved) only.** If the M6C stages were partly executed but the database is not provisioned, follow [§0](#0-upgrade-an-existing-preparation-in-place-backend-only) instead of §1–§2. Do not run these deployment commands until the user approves execution. Commands are for a **ZimaOS administrator terminal**, not this T3 container.

Operator confirms cloudflared2025.8.1 and funded/active WalletV5r1 contracts:

- Bot: `@TillPaymentsDemoBot`.
- Seller receiver: `0QB9Bal8vIZizxxqqoB1FZlHlFYuOdBww0VHpTqMT54Y8axv`.
- Customer wallet: `0QDScE2Gpb1k4_hlcONP0jZ_M4wtz1Jt-YjYwakWM5lCWPz7`.

The two addresses pass local checksum/test-only-tag validation. Active/funded status is operator evidence; preparation made no chain query. Only the seller address belongs in receiver configuration. Do not import either wallet's keys.

## Layout and isolation

One public Quick Tunnel origin serves both the compiled companion and root-level API/WSS, through a Till-only Nginx gateway. No URL prefix or API-origin code change is needed.

| Purpose | Planned host-loopback address | Persistence |
|---|---|---|
| Companion/gateway, including API/WSS proxy | `127.0.0.1:18680` | Compiled web image |
| Backend (one worker, no reload) | `127.0.0.1:18681` | `/DATA/AppData/till-demo/state/live-testnet.db` and SQLite sidecars |
| Dedicated cloudflared metrics | `127.0.0.1:18682` | None |

These ports are proposed, not host-verified from this container. Preflight must find all three unused; abort if any is occupied. Containers deliberately use host networking because `app.live serve` binds loopback; Nginx also binds loopback explicitly. There is no Docker `-p` and no `0.0.0.0` service listener. Filesystems/UIDs are separate, with state owned by runtime UID10001 and only the backend mounting secrets/state. T3, Hermes and Terebi container/network/config/DNS/service files are never touched. Do not restart their cloudflared process, use global `pkill`, change wildcard routes, or run global Docker cleanup.

**Already-recorded late receipt.** If the Stage 2 checker stops because the receipt and its journal entry already exist, this R2 sequence cannot allocate it. See the [schema v5 correction procedure](../../docs/44-late-allocation-offline-verification.md) for the offline plan and separate approval gates. The commands below remain the historical schema v4 upgrade sequence.

## 0R. Upgrade the running, provisioned deployment to 50618ca (M6D-R2, backend only) — DO NOT RUN UNTIL APPROVED

**Do not run any command in this section until the user explicitly approves the R2 upgrade.** It is the path for the current ZimaOS state: `source/` exported at `d196617`, a **provisioned** `state/live-testnet.db` (schema v3), and the `till6c-backend:d196617` backend serving behind `till6c-web:ebce9c5`. It replaces only the backend image and source export, and migrates the database **offline** from schema v3 to v4. That migration is additive: one new immutable table, plus two v1 guards replaced by narrower variants. No existing row is rewritten ([docs42](../../docs/42-milestone-6d-r2-history-head-verification.md) §6).

It does not touch:

- `config/`, `secrets/` or the public origin;
- the cloudflared process;
- the `till6c-web` image or container;
- the Telegram webhook;
- any T3, Hermes or Terebi resource.

It never re-provisions, resets or advances the checkpoint by hand. The only network access is the Python dependency download inside `docker build`, from the same hash-locked file.

**Timing for `TILL-T6VY9DN42UHQ`.**

- **Deadline.** The R2 watcher must commit that payment no later than **2026-11-26T20:13:10Z** for it to be settled as a delayed confirmation (docs42 §8).
- **Race with the old watcher.** While the `d196617` backend runs, a catch-up of Toncenter's listing would let the *old* watcher record it as `late`. That ledger row is immutable, and R2 will not reclassify it. Stopping the old backend early (step 3 alone) removes that race. It is a separate, reversible operator decision.

Transfer `till-m6d-r2-bundle.tar.gz` and `till-m6d-r2-bundle.tar.gz.sha256` to `/tmp/till-m6d-r2-staging` on ZimaOS. Then, in an administrator Bash shell:

**1. Verify the bundle and the current state; build the new image while the old backend keeps running.**

```sh
set -euo pipefail
export TILL_ROOT=/DATA/AppData/till-demo
cd /tmp/till-m6d-r2-staging
sha256sum -c till-m6d-r2-bundle.tar.gz.sha256
test "$(cat "$TILL_ROOT/source/RUNTIME_BASE_SHA")" = d196617cadfa7be5e9b7a0238a2fcd4950093461
test -f "$TILL_ROOT/state/live-testnet.db"
NEW="$TILL_ROOT/source.new-50618ca"
test ! -e "$NEW" && test ! -e "$TILL_ROOT/source.d196617"
install -d -m 0755 "$NEW"
tar -xzf /tmp/till-m6d-r2-staging/till-m6d-r2-bundle.tar.gz -C "$NEW"
test "$(cat "$NEW/RUNTIME_BASE_SHA")" = 50618ca4c2668b21b302495444c77004c20f44b0
python3 - "$TILL_ROOT/source" "$NEW" <<'CHECK'
import filecmp, hashlib, os, sys
old, new = sys.argv[1], sys.argv[2]
def tree(root):
    out = {}
    for d, _, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            with open(p, 'rb') as fh:
                out[os.path.relpath(p, root)] = hashlib.sha256(fh.read()).hexdigest()
    return out
assert tree(os.path.join(old, 'g2-app')) == tree(os.path.join(new, 'g2-app')), 'g2-app differs: stop'
for f in ('backend/requirements.lock', 'deploy/m6c/Dockerfile.backend', 'deploy/m6c/Dockerfile.web',
          'deploy/m6c/nginx.conf', 'deploy/m6c/testnet-public.template.json', 'deploy/m6c/create-secrets.py'):
    assert filecmp.cmp(os.path.join(old, f), os.path.join(new, f), shallow=False), f + ' differs: stop'
print('PASS frontend, lock, Dockerfiles, nginx, template and credential helper identical')
CHECK
PYTHON_BASE="$(sed -n '1p' "$TILL_ROOT/config/base-image-digests.txt")"
cd "$NEW"
docker build --build-arg PYTHON_BASE="$PYTHON_BASE" \
  -f deploy/m6c/Dockerfile.backend -t till6c-backend:50618ca .
```

**2. Check the new image offline.** There is no service call, and no database or secret read.

```sh
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m --entrypoint python till6c-backend:50618ca -c \
  'import app.db as d, app.orders as o, app.watcher as w; assert d.SCHEMA_VERSION == 4; assert o.RECONCILIATION_GRACE_SECONDS == 86400; assert callable(w.ToncenterClient.fetch_account_state); print("PASS backend image: schema v4, 24 h grace, account-head verification")'
```

**3. Stop only the Till backend.** A clean shutdown stops polling and closes SQLite. The gateway may stay up; it returns a backend error meanwhile. Never use name patterns or `prune`.

```sh
docker stop till6c-backend
test "$(docker inspect -f '{{.State.Running}}' till6c-backend)" = false
```

**4. Take a verified whole-database backup while stopped.**

```sh
for f in live-testnet.db-wal live-testnet.db-journal; do
  if test -s "$TILL_ROOT/state/$f"; then echo "unexpected non-empty $f after stop; stop here" >&2; false; fi
done
BACKUP="$TILL_ROOT/backups/pre-r2-$(date -u +%Y%m%dT%H%M%SZ)"
install -d -m 0700 "$TILL_ROOT/backups"
install -d -m 0700 "$BACKUP"
cp -p "$TILL_ROOT/state/live-testnet.db" "$BACKUP/live-testnet.db"
python3 - "$BACKUP/live-testnet.db" "$TILL_ROOT/state/live-testnet.db" <<'PY'
import hashlib, sqlite3, sys
backup, live = sys.argv[1], sys.argv[2]
digest = lambda p: hashlib.sha256(open(p, 'rb').read()).hexdigest()
assert digest(backup) == digest(live), 'backup differs from the stopped live file: stop'
c = sqlite3.connect(f'file:{backup}?mode=ro&immutable=1', uri=True)
assert c.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'backup integrity check failed: stop'
assert c.execute('PRAGMA user_version').fetchone()[0] == 3, 'expected a schema v3 database: stop'
print('PASS backup', digest(backup))
PY
```

**5. Swap the source export, then migrate offline (v3 → v4).**

```sh
cd "$TILL_ROOT"
mv "$TILL_ROOT/source" "$TILL_ROOT/source.d196617"
mv "$NEW" "$TILL_ROOT/source"
. "$TILL_ROOT/source/deploy/m6c/operator-functions.sh"   # till_python now uses till6c-backend:50618ca
till_python -m app.cli migrate --database /var/lib/till/live-testnet.db --backup-verified
```

The output must begin with `Schema v4 ready` and name `reconciliation layer migrated_v3`. Its `Now:` line must show the existing payment, order and checkpoint counts. (The `existing payment(s) preserved` figure on the first line is the older M6B journal-creation record, not the current count.) On any error, nothing changed: the migration is one transaction. Stop and report.

**6. Start the R2 backend.** The same command as §7, with the new tag. First remove the stopped `d196617` container by its exact name.

```sh
docker rm till6c-backend
docker run -d --name till6c-backend --init --network host --read-only \
  --label com.till.demo=m6c --restart no --stop-timeout 70 \
  --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
  --mount "type=bind,src=$TILL_ROOT/state,dst=/var/lib/till" \
  --mount "type=bind,src=$TILL_ROOT/config,dst=/run/till-config,readonly" \
  --mount "type=bind,src=$TILL_ROOT/secrets,dst=/run/till-secrets,readonly" \
  till6c-backend:50618ca serve --config /run/till-config/testnet-public.json \
  --authorize-live-services --telegram-token-file /run/till-secrets/telegram.token \
  --webhook-secret-file /run/till-secrets/telegram-webhook.secret --port 18681
curl --fail http://127.0.0.1:18681/health
```

**7. Observe read-only.** Each poll now reads the transaction listing and then the account state, spaced 1.5 s apart. While Toncenter's listing is still stale, the first poll uses the anchored forward scan. It should commit LT `112136878000001`, settle `TILL-T6VY9DN42UHQ` as paid with a delayed-confirmation record, and edit the customer's Telegram message to the "confirmed late" text.

```sh
docker logs --since 5m till6c-backend 2>&1 | tail -n 20
till_python -c "import sqlite3; c = sqlite3.connect('file:/var/lib/till/live-testnet.db?mode=ro', uri=True); print(c.execute(\"SELECT code, status, paid_at FROM orders WHERE code = 'TILL-T6VY9DN42UHQ'\").fetchall()); print(c.execute('SELECT order_code, chain_time, processed_at, outcome FROM delayed_confirmations').fetchall()); print(c.execute('SELECT tx_lt FROM watcher_checkpoints').fetchall())"
```

Authenticated `/seller/readiness` shows the watcher status, including `provider_lagging` when the provider's listing is behind the verified account head. That status is transient, keeps charges disabled and retries. `head_conflict` latches a runtime fault: stop and report. Never reset or re-provision.

**Rollback** (only if R2 must be abandoned):

1. `docker stop till6c-backend`.
2. Restore `$BACKUP/live-testnet.db` over `state/live-testnet.db`, first removing any `-wal`/`-shm` beside it.
3. Restore `source.d196617`.
4. Start `till6c-backend:d196617` with the §7 command. The old binary refuses the v4 file, so the backup is required.

Anything R2 committed meanwhile is lost from the database, but the chain still holds it. The old watcher would then record `TILL-T6VY9DN42UHQ` as `late` once its listing catches up.

## 0. Upgrade an existing preparation in place (backend only)

Use this section when `$TILL_ROOT` already exists from an earlier export of this runbook: the M6C export (`ebce9c5`) or the first M6D export (`2154fe5`). It replaces **only the backend image and source export**. It does not touch `config/`, `secrets/`, `state/`, the cloudflared process, the `till6c-web` image or container, or any T3/Hermes/Terebi resource. The only network access is the Python dependency download inside `docker build`, using the same hash-locked file. It must run **before** provisioning; it refuses if a live database exists.

The current target is `50618ca4c2668b21b302495444c77004c20f44b0`: M6D, the provider pacing patch (1.5 s spacing between provisioning reads, bounded HTTP 429 backoff and sanitized provider errors) and M6D-R2 (account-head verification, anchored forward scan, chain-time reconciliation grace, schema v4). Comparisons use Python because ZimaOS has no `diff`. **This section is only for an unprovisioned database; a provisioned one uses §0R.**

Transfer `till-m6d-r2-bundle.tar.gz` and `till-m6d-r2-bundle.tar.gz.sha256` to `/tmp/till-m6d-r2-staging` on ZimaOS. Then, in an administrator Bash shell:

```sh
set -euo pipefail
export TILL_ROOT=/DATA/AppData/till-demo
cd /tmp/till-m6d-r2-staging
sha256sum -c till-m6d-r2-bundle.tar.gz.sha256

# Preconditions: existing preparation, unprovisioned live database.
test -d "$TILL_ROOT/source" && test -d "$TILL_ROOT/secrets" && test -f "$TILL_ROOT/config/base-image-digests.txt"
OLD_SHA="$(cat "$TILL_ROOT/source/RUNTIME_BASE_SHA")"
case "$OLD_SHA" in
  ebce9c5d43f4a802f6fd94ae9f77fdc73d2f880a|2154fe57ad6f2cae2655a87eb6a316e3e5898edf|d196617cadfa7be5e9b7a0238a2fcd4950093461) echo "upgrading from $OLD_SHA" ;;
  *) echo "Unexpected source export $OLD_SHA; stop." >&2; false ;;
esac
OLD_SHORT="${OLD_SHA:0:7}"
for f in live-testnet.db live-testnet.db-wal live-testnet.db-shm live-testnet.db-journal; do
  test ! -e "$TILL_ROOT/state/$f"
done
docker ps -a --filter 'name=^/till6c-backend$' --format '{{.Names}} {{.Status}}'
```

If the last command prints a container, **stop** and confirm that it is the Till backend from this runbook. It cannot be serving, because `serve` refuses an unprovisioned database. Only then remove that exact container: `docker stop till6c-backend && docker rm till6c-backend`. Never use name patterns, `prune`, or commands on other containers.

```sh
NEW="$TILL_ROOT/source.new-50618ca"
test ! -e "$NEW" && test ! -e "$TILL_ROOT/source.$OLD_SHORT"
install -d -m 0755 "$NEW"
tar -xzf /tmp/till-m6d-r2-staging/till-m6d-r2-bundle.tar.gz -C "$NEW"
test "$(cat "$NEW/RUNTIME_BASE_SHA")" = 50618ca4c2668b21b302495444c77004c20f44b0

# Gateway/frontend and image inputs must be byte-identical to the existing export.
python3 - "$TILL_ROOT/source" "$NEW" <<'CHECK'
import filecmp, hashlib, os, sys
old, new = sys.argv[1], sys.argv[2]
def tree(root):
    out = {}
    for d, _, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            with open(p, 'rb') as fh:
                out[os.path.relpath(p, root)] = hashlib.sha256(fh.read()).hexdigest()
    return out
assert tree(os.path.join(old, 'g2-app')) == tree(os.path.join(new, 'g2-app')), 'g2-app differs: stop'
for f in ('backend/requirements.lock', 'deploy/m6c/Dockerfile.backend', 'deploy/m6c/Dockerfile.web',
          'deploy/m6c/nginx.conf', 'deploy/m6c/testnet-public.template.json', 'deploy/m6c/create-secrets.py'):
    assert filecmp.cmp(os.path.join(old, f), os.path.join(new, f), shallow=False), f + ' differs: stop'
print('PASS frontend, lock, Dockerfiles, nginx, template and credential helper identical')
CHECK

# Rebuild only the backend image, with the already recorded Python base digest.
PYTHON_BASE="$(sed -n '1p' "$TILL_ROOT/config/base-image-digests.txt")"
cd "$NEW"
docker build --build-arg PYTHON_BASE="$PYTHON_BASE" \
  -f deploy/m6c/Dockerfile.backend -t till6c-backend:50618ca .

# Swap source exports. The old export is kept, not deleted.
cd "$TILL_ROOT"
mv "$TILL_ROOT/source" "$TILL_ROOT/source.$OLD_SHORT"
mv "$NEW" "$TILL_ROOT/source"
. "$TILL_ROOT/source/deploy/m6c/operator-functions.sh"

# Offline image checks: no service call, no database or secret read.
till_python -c 'import app.db, app.boundary, app.watcher as w; assert app.db.SCHEMA_VERSION == 4; assert w.ToncenterClient.provisioning_min_interval == 1.5; assert app.boundary.RATE_LIMIT_MAX_RETRIES == 3; assert callable(w.ToncenterClient.fetch_account_state); print("PASS backend image: schema v4, 1.5 s provider spacing, bounded 429 backoff, account-head verification")'
if till_python -m app.live provision --config /run/till-config/testnet-public.json --authorize-live-services; then
  echo 'UNEXPECTED: provision ran without --confirm-boundary; stop.' >&2; false
fi
till_python -m app.live diagnose --config /run/till-config/testnet-public.json
for f in live-testnet.db live-testnet.db-wal live-testnet.db-shm live-testnet.db-journal; do
  test ! -e "$TILL_ROOT/state/$f"
done
echo 'Backend upgrade to 50618ca complete; live database still unprovisioned.'
```

The `if` check must print `BLOCKED: provision requires --confirm-boundary …` and continue. That non-zero exit proves the two-phase CLI is in the image. The previous image and `source.<old>` export stay available for inspection; do not use them for provisioning. Continue at §6 once its separate approval is given. The §7 web commands still use `till6c-web:ebce9c5`.

## 1. Transfer and preflight (execute only after approval)

Transfer the reviewed `till-m6d-r2-bundle.tar.gz` and its checksum file to a ZimaOS staging directory, e.g. `/tmp/till-m6c-staging`. Transfer commands depend on the operator's existing access; no SSH password/key is needed in chat. Docker and host Python3 are prerequisites to verify, not assumptions about installed tools.

Run these blocks in the same interactive Bash administrator shell. Stop-on-error is enabled so a failed preflight does not proceed:

```sh
set -euo pipefail
cd /tmp/till-m6c-staging
sha256sum -c till-m6d-r2-bundle.tar.gz.sha256
command -v docker
command -v python3
CLOUDFLARED_BIN="$(command -v cloudflared)"
"$CLOUDFLARED_BIN" --version
docker version --format '{{.Server.Version}}'
export TILL_ROOT=/DATA/AppData/till-demo
```

Require cloudflared2025.8.1 as confirmed. Do not upgrade it or install dependencies into the T3/Hermes/Terebi environments. If prerequisites are absent, stop for a revised plan.

```sh
python3 - <<'PY'
import socket
handles = []
try:
    for port in (18680, 18681, 18682):
        handle = socket.socket()
        handle.bind(('127.0.0.1', port))
        handles.append(handle)
    print('All three planned loopback ports are available now.')
finally:
    for handle in handles:
        handle.close()
PY
python3 - <<'PY'
import subprocess
names = set(subprocess.check_output(['docker', 'ps', '-a', '--format', '{{.Names}}'], text=True).splitlines())
assert not names.intersection({'till6c-backend', 'till6c-web'}), 'Till names already exist; inspect/reuse deliberately, do not overwrite.'
PY
test ! -e "$TILL_ROOT"
```

Stop if any command fails. Initial setup requires a fresh dedicated root. On subsequent sessions, reuse the existing directory/database; do not delete it to make this preflight pass.

```sh
install -d -m 0755 "$TILL_ROOT" "$TILL_ROOT/source" "$TILL_ROOT/config" "$TILL_ROOT/logs"
install -d -m 0700 -o 10001 -g 10001 "$TILL_ROOT/state" "$TILL_ROOT/secrets"
tar -xzf /tmp/till-m6c-staging/till-m6d-r2-bundle.tar.gz -C "$TILL_ROOT/source"
cd "$TILL_ROOT/source"
test "$(cat RUNTIME_BASE_SHA)" = 50618ca4c2668b21b302495444c77004c20f44b0
printf '{}\n' > "$TILL_ROOT/config/cloudflared.yml"
chmod 0600 "$TILL_ROOT/config/cloudflared.yml"
```

The source export has no `.git`, node_modules, venv, secrets, database or generated frontend bundle. Do not substitute another checkout. `RUNTIME_BASE_SHA` and the bundle checksum identify the prepared export.

## 2. Build private runtime images (after approval for image/dependency downloads)

Builds install only the repository's locked dependencies inside dedicated images. They do not install host packages or alter other services. Pull public base images once, then resolve and use their exact immutable digests for this deployment:

```sh
cd "$TILL_ROOT/source"
docker pull python:3.11-slim-bookworm
docker pull node:24-bookworm-slim
docker pull nginx:stable-alpine
PYTHON_BASE="$(docker image inspect --format '{{index .RepoDigests 0}}' python:3.11-slim-bookworm)"
NODE_BASE="$(docker image inspect --format '{{index .RepoDigests 0}}' node:24-bookworm-slim)"
NGINX_BASE="$(docker image inspect --format '{{index .RepoDigests 0}}' nginx:stable-alpine)"
printf '%s\n' "$PYTHON_BASE" "$NODE_BASE" "$NGINX_BASE" > "$TILL_ROOT/config/base-image-digests.txt"
docker build --build-arg PYTHON_BASE="$PYTHON_BASE" \
  -f deploy/m6c/Dockerfile.backend -t till6c-backend:50618ca .
. "$TILL_ROOT/source/deploy/m6c/operator-functions.sh"
```

The moving tags are resolved only during this approved preparation; the actual builds use the recorded digest values. No Docker image was pulled or built during manager preparation, so the real host must validate build compatibility.

## 3. Start only the dedicated Quick Tunnel (separate public-tunnel approval)

In a dedicated ZimaOS terminal, set the same variables and run **exactly this separate process**:

```sh
export TILL_ROOT=/DATA/AppData/till-demo
CLOUDFLARED_BIN="$(command -v cloudflared)"
env -i PATH="$PATH" HOME="$HOME" "$CLOUDFLARED_BIN" tunnel \
  --config "$TILL_ROOT/config/cloudflared.yml" \
  --no-autoupdate \
  --metrics 127.0.0.1:18682 \
  --url http://127.0.0.1:18680
```

No named-tunnel credentials/token, DNS route or service install is involved. The explicit Till-only empty config and clean environment avoid inheriting other tunnel configuration or token variables. `HOME` retains its normal value; no existing config is edited. The CLI flags and empty-file config handling were checked against cloudflared2025.8.1 source; host execution remains pending.

Keep this terminal open. Initially the origin is unavailable because no gateway is listening yet: the public URL must return an origin error, not another app. Copy only the generated public `https://....trycloudflare.com` origin into the operator shell below. Restarting this process changes the public address; it is not a permanent domain or service guarantee.

## 4. Set the actual public origin and build the companion

In the original operator shell:

```sh
read -r -p 'Generated Till HTTPS origin: ' TILL_PUBLIC_ORIGIN
export TILL_PUBLIC_ORIGIN
python3 - <<'PY'
import json, os, re
from pathlib import Path
from urllib.parse import urlsplit
root = Path(os.environ['TILL_ROOT'])
origin = os.environ['TILL_PUBLIC_ORIGIN']
u = urlsplit(origin)
assert u.scheme == 'https' and u.netloc == u.hostname and u.path == '' and not u.query and not u.fragment
assert re.fullmatch(r'[a-z0-9-]+\.trycloudflare\.com', u.hostname or '')
config = json.loads((root/'source/deploy/m6c/testnet-public.template.json').read_text())
config['PUBLIC_BASE_URL'] = origin
config['ALLOWED_ORIGINS'] = origin
(root/'config/testnet-public.json').write_text(json.dumps(config, indent=2)+'\n')
(root/'config/public-origin.txt').write_text(origin+'\n')
PY
chmod 0644 "$TILL_ROOT/config/testnet-public.json"
NODE_BASE="$(sed -n '2p' "$TILL_ROOT/config/base-image-digests.txt")"
NGINX_BASE="$(sed -n '3p' "$TILL_ROOT/config/base-image-digests.txt")"
docker build --build-arg NODE_BASE="$NODE_BASE" --build-arg NGINX_BASE="$NGINX_BASE" \
  --build-arg TILL_PUBLIC_ORIGIN="$TILL_PUBLIC_ORIGIN" \
  -f deploy/m6c/Dockerfile.web -t till6c-web:ebce9c5 .
till_python -m app.live diagnose --config /run/till-config/testnet-public.json
```

Both public origins are the same exact HTTPS origin. The compiled frontend uses it as `VITE_API_BASE_URL` and derives `wss://.../ws`; Nginx serves static assets and forwards `/health`, `/pair`, `/seller/*`, `/orders/*`, `/pay/*`, `/telegram/*`, `/ws`. Mock routes and API docs are not published. No `/api` prefix is introduced. Same-origin routing avoids cross-origin setup but retains backend CORS/origin authentication checks. The current native SDK/app allowlist, if required by the actual Even host, must also permit this origin; do not bypass bridge restrictions.

## 5. Create private credential files (separate credential-use approval)

Only after approval, privately provide the Telegram token in the ZimaOS terminal; do not paste it into a command, environment variable, chat or image build argument:

```sh
python3 "$TILL_ROOT/source/deploy/m6c/create-secrets.py" --directory "$TILL_ROOT/secrets"
```

This prompts without echo and creates `telegram.token` and a newly generated `telegram-webhook.secret`, mode600, owned by10001. It refuses replacement and non-interactive input. They are outside the source/image/build context. `app.live` accepts private regular files only; the backend sees a read-only mount. The script was prepared, not run. No existing secret was accessed. If a file already exists, stop and deliberately reuse it; never display it to debug.

No Deepgram/Anthropic keys are required for this payment rehearsal. Do not pass live-voice, paid-API or verified-audio-format flags. Physical G2 microphone gates stay OFF; animations remain OFF by default.

## 6. Verify bot identity and establish the initial history boundary (separate live-read approval)

```sh
till_python -m app.live_checks --check telegram-account \
  --authorize-network --telegram-token-file /run/till-secrets/telegram.token
```

Require `bot_username` to be exactly `TillPaymentsDemoBot`. This is read-only `getMe`; no send test is included. Wrong bot means stop.

Inspect the receiver's bounded history read-only before deciding whether to initialize the boundary:

```sh
till_python -m app.live_checks --check ton-account --authorize-network \
  --receiver 0QB9Bal8vIZizxxqqoB1FZlHlFYuOdBww0VHpTqMT54Y8axv --ton-limit 20
```

Do not ignore blocking findings or create a database merely to conceal them. Existing historical unsupported rows still require review of the explicitly approved initial-boundary policy; funded/active status does not prove every provider row matches the supported profile. No production non-credit profile is enabled. An anonymous401/403 stops setup; do not discover/reuse other apps' keys.

When the operator approves the read-only boundary plan, run it. It creates **no file**. It fetches the complete receiver history back to the zero predecessor, verifies identity, account, continuity and finality, re-reads the head, and prints a disclosure:

```sh
for f in live-testnet.db live-testnet.db-wal live-testnet.db-shm live-testnet.db-journal; do
  test ! -e "$TILL_ROOT/state/$f"
done
till_python -m app.live provision-plan --config /run/till-config/testnet-public.json --authorize-live-services
```

Review every line. All listed rows are **pre-Till, retained and excluded forever**. Positive incoming credit is disclosed as positive; it never becomes a Till payment, allocation, sale or non-credit record. Against the 2026-11-25 capture ([docs38](../../docs/38-f1-genuine-ton-record-review.md)), an unchanged wallet would show:

- head LT `112006266000003`
- 4 rows
- 3 positive-credit rows totalling `2101000000` nano
- plan digest `df7bdd79982634cc237caa515c0545c7d278c2809f8e7af623eb15278075a9c5`

If the wallet has had activity since, the values differ. Review the new rows before acknowledging. A gap, a wrong account, a non-final row or history beyond the bounds refuses the plan. Do not work around that.

When the operator explicitly approves that exact boundary, provision **once**, before any Till orders or payments, using the printed `--confirm-boundary` value:

```sh
read -r -p 'Exact --confirm-boundary value from the reviewed plan: ' TILL_BOUNDARY
till_python -m app.live provision --config /run/till-config/testnet-public.json \
  --authorize-live-services --confirm-boundary "$TILL_BOUNDARY"
```

Provider reads are spaced at least 1.5 s apart, so a 4-row wallet takes about 5 seconds or more. An HTTP 429 is retried at most three times (2, 4 and 8 s, never sooner than `Retry-After`, at most 20 s per wait and 45 s in total). If the limit persists, provisioning stops with `BLOCKED (provider_rate_limited)` and nothing is created. Wait a few minutes and run the **same** command; the acknowledged value stays valid while the head is unchanged. Other provider failures stop immediately with a specific reason (`provider_timeout`, `provider_unavailable`, `provider_unreachable`, `provider_access_refused`, `provider_http_error` or `provider_invalid_response`) and are never retried automatically.

Provisioning recaptures the complete history. It **fails closed** if the head or any evidence differs from the acknowledged plan, or if the head moves before publishing; if so, run the plan again and re-review. It builds a schema-v4 database (v3 boundary layer plus the M6D-R2 reconciliation layer) in a temporary file under an exclusive lock in `state/`, verifies integrity and every digest, then links it to `live-testnet.db` without ever overwriting. On any failure no database exists at that path. Keep the database, pre-Till evidence, boundary, journal and checkpoint permanently. Never delete or reprovision after a blocker. Unsupported transactions **after** the boundary still block under M6B. Authenticated `/seller/readiness` shows the boundary summary.

## 7. Start the private backend and gateway (approval includes ongoing testnet polling/Telegram delivery)

Validate the Nginx config in the built image first. This container is ephemeral and is not a server:

```sh
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
  till6c-web:ebce9c5 -t
```

Then start only the two new Till containers:

```sh
docker run -d --name till6c-backend --init --network host --read-only \
  --label com.till.demo=m6c --restart no --stop-timeout 70 \
  --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
  --mount "type=bind,src=$TILL_ROOT/state,dst=/var/lib/till" \
  --mount "type=bind,src=$TILL_ROOT/config,dst=/run/till-config,readonly" \
  --mount "type=bind,src=$TILL_ROOT/secrets,dst=/run/till-secrets,readonly" \
  till6c-backend:50618ca serve --config /run/till-config/testnet-public.json \
  --authorize-live-services --telegram-token-file /run/till-secrets/telegram.token \
  --webhook-secret-file /run/till-secrets/telegram-webhook.secret --port 18681

docker run -d --name till6c-web --network host --read-only \
  --label com.till.demo=m6c --restart no \
  --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
  till6c-web:ebce9c5
```

No image shares another app's volumes or environment. No host ports80/443/8000/5173 are claimed. SQLite lives only in the Till state mount. These services are deliberately not auto-started after reboot: the Quick Tunnel origin is ephemeral and must be reconciled explicitly first.

```sh
curl --fail http://127.0.0.1:18681/health
curl --fail http://127.0.0.1:18680/health
curl --fail "$TILL_PUBLIC_ORIGIN/health"
curl --fail -o /dev/null "$TILL_PUBLIC_ORIGIN/"
```

`/health` proves process/mode only, not watcher readiness or settlement. Require `mode=testnet-demo` and `simulation=false`, then inspect authenticated companion/snapshot readiness and require watcher `healthy` before enabling charges. Confirm listeners are only127.0.0.1 on18680/18681/18682 and existing T3/Hermes/Terebi services are unchanged. Do not add interactive email/Access login gates or browser challenges to the API/payment/webhook paths: Telegram and wallet handoff must reach them, while Till retains its own seller auth and webhook-secret check.

## 8. Register the webhook (separate explicit webhook-write approval)

```sh
till_python -m app.live set-webhook --config /run/till-config/testnet-public.json \
  --authorize-live-services --authorize-webhook-write \
  --telegram-token-file /run/till-secrets/telegram.token \
  --webhook-secret-file /run/till-secrets/telegram-webhook.secret

till_python -m app.live webhook-info --config /run/till-config/testnet-public.json \
  --authorize-live-services --telegram-token-file /run/till-secrets/telegram.token
```

Expected URL: the actual Quick Tunnel origin plus `/telegram/webhook`; require `url_matches_config=true` and no delivery error. Registration approval is not wallet-transfer authorization. Do not use token-bearing `curl` URLs. If getWebhookInfo later reports errors, inspect sanitized status, not raw token-bearing logs.

The real customer must have a current Telegram username and visit `https://t.me/TillPaymentsDemoBot?start=s_1`, then press Start in a private chat. Wallet ownership alone does not register a customer. For the preserved hardcoded0.5GRAM demo, exactly one real registered customer with username must exist; do not seed fake Telegram IDs or delete legitimate customer records to force this condition. The adapter handles native TON testnet coin; the UI's GRAM label is not a separate jetton.

## 9. Mac native simulator connection

Issue a fresh private five-minute pairing code (do not capture it in shared logs):

```sh
till_python -m app.live pair --config /run/till-config/testnet-public.json
```

On the Mac with the already working supported simulator and this repository's locked dependencies:

```sh
cd /path/to/Till
./g2-app/node_modules/.bin/evenhub-simulator 'https://ACTUAL-HOST.trycloudflare.com/'
```

Use the real generated URL, with no `?preview=1`. No local Vite/backend server is needed: ZimaOS serves the compiled same-origin app. Pair inside the simulator companion using the private code. A second browser context may need a separately issued one-use code.

Confirm payment provenance `testnet-demo`, voice `offline_only`, native bridge status, animations OFF and microphone gates OFF. Validate HTTPS/WSS authentication and reconnect before preparing a charge. Root double-tap must keep native system-exit behavior. This task does not approve creating live requests, sending test payments or activating paid voice; those demonstration actions remain separately authorized. If later authorized, a confirmed request should reach the real onboarded customer's bot chat and its payment page must show the exact receiver/remainder/full code. Never transfer from the seller receiver during rehearsal to work around a watcher blocker.

## 10. Stop, restart and preserve recovery

To stop only Till:

```sh
docker stop till6c-web
docker stop till6c-backend
```

Stop the dedicated cloudflared terminal with Ctrl-C; never kill every cloudflared process. Retain all state/config/secrets. A running Telegram webhook may then report delivery errors; webhook removal is a separate bot-write decision. Stopping the tunnel alone does not stop the backend's outbound polling/delivery, so stop both as above.

For a new Quick Tunnel session, keep the **same database**, obtain the new public URL, update public config/origin, rebuild only Till's web image, and replace only the two stopped Till containers (after confirming they are stopped). Re-register the webhook for the new URL with approval, then issue a fresh pairing code. Never run `provision` again. Existing bot payment-page links from the old origin will not be repaired automatically; clear/cancel rehearsal orders through the approved lifecycle before rotating URLs, or explicitly review how the original hostname-dependent message links are handled. Do not claim Quick Tunnel URL persistence.

## Approval boundary and validation limits

Preparation created only source/configuration/runbook artifacts. No host directories, containers, images, tunnels, database, secrets or webhooks were created. No credentials or existing databases were read. Host ports, Docker availability/image compatibility, Nginx syntax on the actual image, WSS/native remote-origin behavior and actual service calls remain execution checks.

Approval to execute must explicitly cover selected stages: host image/dependency preparation; public Quick Tunnel; private credential creation/use; bot/testnet read-only checks and initial boundary; ongoing polling/Telegram delivery; webhook registration. No payment transfer, paid API call, Deepgram/Anthropic configuration, native microphone activation or modification of T3/Hermes/Terebi is included.
