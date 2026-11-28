#!/usr/bin/env bash
# Till M13 deployment: M7D 9ba6bda (schema v5) -> release candidate TARGET_SHA (schema v7), backend + companion.
# Usage (ZimaOS, as root, from the staging directory): bash deploy.sh <stage>
#   1 preflight (live keeps serving)         2 extract, verify and build offline (live keeps serving)
#   3 backend: stop, verified v5 backup, migrate v5 -> v7, readiness, audit, backup-check, start the RC
#   4 verify the RC backend (probe, ledger, webhook)   5 companion/gateway swap (merchant console routes)
#   6 poll, restart once, prove preservation
#   key --issue-seller-1-console-key   OPTIONAL, separate: seller 1's console key into a NEW 0600 file
#   resume-3   recovery ONLY for a stage 3 that stopped after a successful migration (never migrates again)
#   rollback [--accept-loss]   stop the RC, backup-check, restore the verified v5 backup (the v7 file is kept,
#                              renamed), start the recorded M7D images
#   rollback-web               only the companion/gateway back to the recorded previous image
#   status                     stages passed, Till containers, merchant count (read-only)
# Stops at the first failed gate. Never provisions, resets a checkpoint, rotates the tunnel, registers the
# webhook, reads secret contents, deletes a database, prunes, or touches a non-Till container or process.
set -Eeuo pipefail
umask 077
trap 'echo "STOPPED at line $LINENO (exit $?). Read the last PASS/STOP lines; the verified backup (stage 3) is kept." >&2' ERR
cd -- "$(dirname -- "$0")"
HERE="$PWD"
die() { echo "STOP: $*" >&2; exit 1; }

# Only commands proven on this ZimaOS host by earlier live runs (no findutils/xargs, no diff, no BusyBox).
# gzip: used by `tar -xzf`. Rehearsed with a PATH holding exactly these tools plus bash.
REQUIRED_TOOLS="basename cat chmod cmp cp curl date dirname docker grep gzip head id install mv python3 sed seq sha256sum sleep stat tail tar wc"
require_tools() {
  local c missing=""
  for c in $REQUIRED_TOOLS; do command -v "$c" >/dev/null 2>&1 || missing="$missing $c"; done
  [ -z "$missing" ] || die "required command(s) not found:$missing (nothing was changed)"
}
require_tools

OLD_SHA=9ba6bdabd4da5c1ee0633b92f6061b544b7fa349
OLD_SHORT=9ba6bda
OLD_IMAGE=till6c-backend:$OLD_SHORT
SHA="$(cat TARGET_SHA)"                      # the release candidate; filled in when the package is published
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || die "TARGET_SHA is not a full commit id"
[ "$SHA" != "$OLD_SHA" ] || die "TARGET_SHA is the running M7D commit"
SHORT="${SHA:0:7}"
NEW_IMAGE=till6c-backend:$SHORT
NEW_WEB=till6c-web:$SHORT
WEB_MARKER='/merchant/pairing-code'          # only the M10+ companion (merchant console) contains it
CONFIG=/run/till-config/testnet-public.json
LIVE_DB=/var/lib/till/live-testnet.db
AUDIT_CODE=TILL-T6VY9DN42UHQ
EXPECT_RECON=allocation_correction
EXPECT_MODE=testnet-demo
POLL_SECONDS=120
TILL_ROOT=/DATA/AppData/till-demo
if [ "${TILL_REHEARSAL:-0}" = 1 ]; then
  # Local rehearsal only: stand-in root, Docker shim and mock backend.
  TILL_ROOT="${TILL_REHEARSAL_ROOT:?}"
  EXPECT_MODE="${TILL_REHEARSAL_MODE:-mock}"
  AUDIT_CODE="${TILL_REHEARSAL_AUDIT_CODE:?}"
  EXPECT_RECON="${TILL_REHEARSAL_RECON:-standard}"
  POLL_SECONDS="${TILL_REHEARSAL_POLL:-5}"
else
  test "$(id -u)" = 0 || die "run as root (sudo -i)"
fi
export TILL_ROOT
STATE="$TILL_ROOT/state"
DB="$STATE/live-testnet.db"
WORK="$TILL_ROOT/backups/m13-$SHORT"
NEW="$TILL_ROOT/source.new-$SHORT"
OLD_SRC="$TILL_ROOT/source.$OLD_SHORT-m13"
KEYS="$TILL_ROOT/keys-m13-$SHORT"
F_CONT='{{.Config.Image}} {{index .Config.Labels "com.till.demo"}} {{.State.Running}} {{.HostConfig.RestartPolicy.Name}}'
V7_TABLES="merchant_credentials merchant_profiles merchant_schema_origin provisioning_audit provisioning_audit_schema_origin"

checksums() {
  sha256sum -c --quiet SHA256SUMS || die "package checksums do not match (a package file was altered or is missing)"
  test -f "till-m13-$SHORT-bundle.tar.gz" || die "no bundle for TARGET_SHA $SHA in this package"
  echo "PASS package checksums (target $SHA${SCRIPTS_NOTE:-})"
}
SCRIPTS_NOTE=""
if test -f SCRIPTS_SHA; then SCRIPTS_NOTE="; recovery scripts from $(cat SCRIPTS_SHA)"; fi
need() { test -f "$WORK/stage$1.ok" || die "stage $1 has not passed"; }
mark() { date -u +%FT%TZ > "$WORK/stage$1.ok"; echo "STAGE $1 PASS"; }
origin() { cat "$TILL_ROOT/config/public-origin.txt"; }
running_sha() { cat "$TILL_ROOT/source/RUNTIME_BASE_SHA"; }
runtime_owner() { stat -c '%u' "$DB"; }
runtime_group() { stat -c '%g' "$DB"; }

# One-off Python in a Till backend image, with the deployment's mounts. EXTRA_MOUNT adds one more mount.
EXTRA_MOUNT=()
till_py() {  # image args...
  local image="$1"; shift
  docker run --rm --init --network host --read-only \
    --cap-drop ALL --security-opt no-new-privileges \
    --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
    --mount "type=bind,src=$STATE,dst=/var/lib/till" \
    --mount "type=bind,src=$TILL_ROOT/config,dst=/run/till-config,readonly" \
    --mount "type=bind,src=$TILL_ROOT/secrets,dst=/run/till-secrets,readonly" \
    ${EXTRA_MOUNT[@]+"${EXTRA_MOUNT[@]}"} -e "TILL_APP_COMMIT=$(running_sha)" --entrypoint python "$image" "$@"
}
live_image() { local s; s="$(running_sha)"; echo "till6c-backend:${s:0:7}"; }

cont_gate() {  # name expected-image expected-running
  test "$(docker inspect -f "$F_CONT" "$1")" = "$2 m6c $3 no" \
    || die "$1 is not the expected labelled container ($2, running=$3): $(docker inspect -f "$F_CONT" "$1" 2>&1)"
}

no_handles() {
  python3 -I - "$DB" <<'PY'
import os, sys
db = os.path.realpath(sys.argv[1]); holders = set()
for pid in filter(str.isdigit, os.listdir('/proc')):
    try:
        for fd in os.listdir(f'/proc/{pid}/fd'):
            try:
                if os.readlink(f'/proc/{pid}/fd/{fd}').startswith(db):
                    holders.add(pid)
            except OSError:
                pass
    except OSError:
        pass
assert not holders, f'STOP: processes hold the live database open: {sorted(holders)}'
PY
}

stopped_gate() {  # expected image of the stopped backend
  cont_gate till6c-backend "$1" false
  for f in "$DB-wal" "$DB-journal"; do
    if test -s "$f"; then die "non-empty $(basename "$f") after stop"; fi
  done
  no_handles
}

image_gate() {  # tag
  test "$(docker image inspect -f '{{.Id}}' "$1")" = "$(cat "$WORK/image-id-${1%%:*}.txt")" || die "$1 image changed since stage 2"
  test "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$1")" = "$SHA" \
    || die "$1 revision label is not $SHA"
}

old_image_gate() {
  test "$(docker image inspect -f '{{.Id}}' "$OLD_IMAGE")" = "$(cat "$WORK/prev-backend-image-id.txt")" \
    || die "the M7D image $OLD_IMAGE changed or is missing (rollback needs it)"
  docker image inspect "$(cat "$WORK/prev-web-image.txt")" >/dev/null || die "the previous web image is missing"
}

edge_gate() {
  curl -fsS -o /dev/null http://127.0.0.1:18680/ && echo "PASS gateway serving"
  curl -fsS -o /dev/null http://127.0.0.1:18682/ready && echo "PASS Till tunnel ready (not touched)"
  curl -fsS -o /dev/null "$(origin)/health" && echo "PASS public origin $(origin) reachable"
}

# Read-only ledger checks. Running database: inside the running image as the runtime user (no root-owned
# SQLite side files). Stopped database: host Python with immutable=1 (creates no files).
check_live() { till_py "$(live_image)" -c "$(cat "$HERE/till_m13_check.py")" "$1" "file:$LIVE_DB?mode=ro" "${@:2}"; }
check_stopped() { python3 -I "$HERE/till_m13_check.py" "$1" "file:$DB?mode=ro&immutable=1" "${@:2}"; }
result_ok() { local last; last="$(tail -n 1 "$1")"; [[ "$last" == "RESULT: PASS"* ]] || { cat "$1" >&2; die "$2"; }; echo "$last"; }
merchant_note() { grep -E '^(MERCHANTS|WARNING):' "$1" || true; }

probe() {  # m7d|rc output-file
  local args=(--db "$LIVE_DB" --api http://127.0.0.1:18681 --origin "$(origin)" --release "$1" --expect-mode "$EXPECT_MODE"
              --audit-code "$AUDIT_CODE" --expect-reconciliation "$EXPECT_RECON")
  till_py "$(live_image)" -c "$(cat "$HERE/till_m13_probe.py")" "${args[@]}" > "$2" 2>&1 || true
  head -n 1 "$2"
  result_ok "$2" "backend probe failed"
}

webhook_gate() {  # output file; Telegram getWebhookInfo is a read; the token stays in its file
  # app.live webhook-info prints only {status, url_matches_config, pending_update_count, has_delivery_error, scope}
  # (M7D live.py:119, RC live.py:146): never the URL itself. url_matches_config compares the registered URL with
  # config PUBLIC_BASE_URL + /telegram/webhook; telegram_prereq_gate proves PUBLIC_BASE_URL == the public origin.
  telegram_prereq_gate
  till_py "$(live_image)" -m app.live webhook-info --config "$CONFIG" --authorize-live-services \
    --telegram-token-file /run/till-secrets/telegram.token > "$1" \
    || { cat "$1" >&2; die "webhook-info failed (Telegram read or local configuration); nothing was changed"; }
  python3 -I - "$1" "$(origin)" <<'PY' || die "webhook gate failed (reason above); the webhook was not touched"
import json, sys
d, origin = json.load(open(sys.argv[1])), sys.argv[2]
if d.get("status") != "checked":
    sys.exit(f"STOP: webhook-info status is {d.get('status')!r}, not 'checked'")
if d.get("url_matches_config") is not True:
    sys.exit(f"STOP: the registered Telegram webhook is not {origin}/telegram/webhook (url_matches_config is not true)")
if d.get("has_delivery_error") is not False:
    sys.exit("STOP: Telegram reports a webhook delivery error (has_delivery_error is not false)")
print(f"PASS webhook unchanged: registered URL == config PUBLIC_BASE_URL + /telegram/webhook (url_matches_config) and "
      f"PUBLIC_BASE_URL == the public origin (Telegram prerequisites), so it is {origin}/telegram/webhook; "
      f"no delivery error; {d.get('pending_update_count')} pending update(s)")
PY
}

telegram_prereq_gate() {  # metadata only: existence, type, mode, size; contents are never read
  python3 -I - "$TILL_ROOT/secrets" "$TILL_ROOT/config/testnet-public.json" "$(origin)" <<'PY' \
    || die "Telegram prerequisites not met (reason above); nothing was changed"
import json, os, stat, sys
secrets, config, origin = sys.argv[1:4]
for name in ("telegram.token", "telegram-webhook.secret"):
    st = os.lstat(os.path.join(secrets, name))
    assert stat.S_ISREG(st.st_mode), f"STOP: secrets/{name} is not a regular file"
    assert stat.S_IMODE(st.st_mode) in (0o400, 0o600), f"STOP: secrets/{name} mode {oct(stat.S_IMODE(st.st_mode))} (want 0600 or 0400)"
    assert st.st_size > 0, f"STOP: secrets/{name} is empty"
public = json.load(open(config))   # the PUBLIC settings file (no secrets)
assert public.get("PUBLIC_BASE_URL") == origin, "STOP: config PUBLIC_BASE_URL is not the public origin"
print("PASS Telegram token and webhook-secret files present (metadata only); config origin =", origin)
PY
}

readiness_gate() {  # file holding a readiness table; seller 1 must be watched and never unverified
  grep -qE $'^1\tactive\t(audited|legacy_unattested)\teligible\tpresent\t' "$1" \
    || { cat "$1" >&2; die "seller 1 is not audited/legacy_unattested, eligible, with a checkpoint"; }
  if grep -qE $'^[0-9]+\t[a-z]+\tunverified\t' "$1"; then
    echo "NOTE an unverified merchant is listed; it is never polled and cannot charge:"; grep -E $'\tunverified\t' "$1"
  fi
  echo "PASS readiness (seller 1 never unverified): $(grep -E $'^1\t' "$1" | head -n 1)"
}

backup_check() {  # output file; the RC backup-check of the live file against the verified v5 backup
  # The backup is a WAL-mode SQLite file: even a read-only (mode=ro) open must create a -shm beside it, which a
  # read-only bind mount forbids ("backup is not a readable SQLite database"). So the check reads a dedicated
  # COPY in $WORK/check, owned by the runtime user and mounted READ-WRITE; $WORK/backup is never mounted. The copy
  # must equal the verified backup byte for byte before AND after the check; only SQLite's -shm/-wal side files
  # may appear in $WORK/check.
  local uid gid
  uid="$(runtime_owner)"; gid="$(runtime_group)"
  test -e "$WORK/check" || install -d -o "$uid" -g "$gid" -m 0700 "$WORK/check"
  test -e "$WORK/check/live-testnet.db" \
    || install -o "$uid" -g "$gid" -m 0600 "$WORK/backup/live-testnet.db" "$WORK/check/live-testnet.db"
  cmp -s "$WORK/backup/live-testnet.db" "$WORK/check/live-testnet.db" || die "backup copy for backup-check differs from the verified backup"
  if test -s "$WORK/check/live-testnet.db-wal"; then die "non-empty -wal beside the backup-check copy"; fi
  EXTRA_MOUNT=(--mount "type=bind,src=$WORK/check,dst=/run/till-backup")
  local rc=0
  till_py "$NEW_IMAGE" -m app.live backup-check --config "$CONFIG" --backup /run/till-backup/live-testnet.db \
    > "$1" 2> "$1.stderr" || rc=$?
  EXTRA_MOUNT=()
  echo "$rc" > "$1.exit"
  cmp -s "$WORK/backup/live-testnet.db" "$WORK/check/live-testnet.db" || die "the backup-check copy changed during the check"
}

backup_check_gate() {  # output file of backup_check; allowed differences: only what the migration added
  python3 -I - "$1" "$(cat "$1.exit")" "$V7_TABLES" "${2:-strict}" <<'PY'
import json, sys
out, rc, v7, mode = sys.argv[1], int(sys.argv[2]), set(sys.argv[3].split()), sys.argv[4]
err = open(out + ".stderr").read().strip()
text = open(out).read()
if rc not in (0, 3) or not text.strip():
    print("backup-check stderr:", err or "(empty)", file=sys.stderr)
    sys.exit(f"STOP: backup-check exit {rc}{' with no report' if not text.strip() else ''}; nothing was restored or started")
try:
    d = json.loads(text)
except ValueError:
    sys.exit("STOP: backup-check printed no JSON report")
assert d["backup_verified"] is True and d["backup_schema_version"] == 5, "STOP: the backup is not a verified v5 file"
diff = d["differences"]
migration = v7 | {"till_schema_meta"}
volatile = {"sessions", "pairing_codes"}
lost = {t: x for t, x in diff.items() if t not in migration and (x["live_only"] or x["backup_only"])}
print("backup-check exit", rc, "differences:", json.dumps(diff, sort_keys=True))
if mode == "strict":
    assert not lost, f"STOP: differences beyond the migration's own tables: {sorted(lost)}"
    print("PASS backup-check: a restore would drop only the tables the migration added")
else:
    data = {t: x for t, x in lost.items() if t not in volatile}
    if data:
        print("LOSS: restoring discards changes made since the backup in:", sorted(data))
        sys.exit(3)
    print("PASS backup-check: a restore drops only migration tables and session rows")
PY
}

start_backend() {  # image; identical flags to the running deployment
  docker run -d --name till6c-backend --init --network host --read-only \
    --label com.till.demo=m6c --restart no --stop-timeout 70 \
    --cap-drop ALL --security-opt no-new-privileges \
    --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
    --mount "type=bind,src=$STATE,dst=/var/lib/till" \
    --mount "type=bind,src=$TILL_ROOT/config,dst=/run/till-config,readonly" \
    --mount "type=bind,src=$TILL_ROOT/secrets,dst=/run/till-secrets,readonly" \
    -e "TILL_APP_COMMIT=$(running_sha)" \
    "$1" serve --config "$CONFIG" \
    --authorize-live-services --telegram-token-file /run/till-secrets/telegram.token \
    --webhook-secret-file /run/till-secrets/telegram-webhook.secret --port 18681 >/dev/null
  local i
  for i in $(seq 1 40); do curl -fsS -o /dev/null http://127.0.0.1:18681/health && break; sleep 1; done
  curl -fsS http://127.0.0.1:18681/health; echo
  docker logs till6c-backend > "$WORK/backend-start.log" 2>&1
  if grep -E -q 'fault latched|Traceback|BLOCKED' "$WORK/backend-start.log"; then
    docker logs --tail 30 till6c-backend >&2; die "backend reported a fault at startup"
  fi
}

start_web() {  # image
  docker run -d --name till6c-web --network host --read-only \
    --label com.till.demo=m6c --restart no \
    --cap-drop ALL --security-opt no-new-privileges \
    --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m "$1" >/dev/null
  local i
  for i in $(seq 1 20); do curl -fsS -o /dev/null http://127.0.0.1:18680/health && break; sleep 1; done
  curl -fsS -o /dev/null http://127.0.0.1:18680/health && echo "PASS gateway health via $1"
}

console_routes_gate() {  # the merchant console must reach the backend through the public origin
  local code
  code="$(curl -sS -o /dev/null -w '%{http_code}' "$(origin)/merchant/me")"
  [ "$code" = 401 ] || die "GET $(origin)/merchant/me answered $code, not the backend's 401: the gateway does not route the merchant console"
  echo "PASS merchant console routes reach the backend through $(origin) (unauthenticated /merchant/me -> 401)"
}

snapshot_env() {  # prefix: everything that must be preserved, without reading secret contents
  docker ps -a --format '{{.ID}} {{.Names}} {{.State}} {{.Label "com.till.demo"}}' > "$1-containers.raw"
  python3 -I - "$1-containers.raw" > "$1-other-containers.txt" <<'PY'
import sys
rows = [l.split() for l in open(sys.argv[1]) if l.strip()]
for r in sorted(r for r in rows if (r[3] if len(r) > 3 else "") != "m6c"):
    print(r[0], r[1], r[2])
PY
  python3 -I - > "$1-cloudflared.txt" <<'PY'
import os
for pid in sorted(filter(str.isdigit, os.listdir('/proc')), key=int):
    try:
        args = open(f'/proc/{pid}/cmdline', 'rb').read().split(b'\0')
    except OSError:
        continue
    if args and args[0].endswith(b'cloudflared'):
        print(pid, 'till' if b'127.0.0.1:18682' in args else 'other')
PY
  # Config: content digests. Secrets: metadata only (mode, owner, size, mtime, inode); contents are never read.
  python3 -I - "$TILL_ROOT/config" "$TILL_ROOT/secrets" "$1" <<'PY'
import hashlib, os, sys
config, secrets, prefix = sys.argv[1:4]
def files(root):
    out = []
    for d, dirs, fs in os.walk(root):
        dirs.sort()
        out += sorted(os.path.join(d, f) for f in fs)
    return out
with open(prefix + '-config.sha256', 'w') as o:
    for f in files(config):
        with open(f, 'rb') as fh:
            o.write(hashlib.sha256(fh.read()).hexdigest() + '  ./' + os.path.relpath(f, config) + '\n')
with open(prefix + '-secrets.meta', 'w') as o:
    for f in files(secrets):
        st = os.lstat(f)
        o.write('./%s %o %d %d %d %d %d\n' % (os.path.relpath(f, secrets), st.st_mode & 0o7777, st.st_uid,
                                              st.st_gid, st.st_size, int(st.st_mtime), st.st_ino))
PY
  stat -c '%d:%i' "$DB" > "$1-db-inode.txt"
}

preserved_gate() {  # prove this deployment touched no non-Till container or cloudflared process, config or secret
  # Earlier failed runs' after-* snapshots are kept as evidence, never overwritten.
  local f ts
  ts="$(date -u +%Y%m%dT%H%M%SZ)"
  for f in "$WORK"/after-*; do
    case "$f" in *.failed-*) ;; *) if test -e "$f"; then mv "$f" "$f.failed-$ts"; fi ;; esac
  done
  snapshot_env "$WORK/after"
  python3 -I - "$WORK" "$(origin)" <<'PY' || die "preservation check failed (every difference is listed above)"
import os, re, sys
work, origin = sys.argv[1], sys.argv[2]
read = lambda name: [l.rstrip("\n") for l in open(os.path.join(work, name)) if l.strip()]
fail, notes, proven = [], [], []

# 1. Config contents, secret metadata and the database inode: strictly identical (no secret content is involved).
for name in ("config.sha256", "secrets.meta", "db-inode.txt"):
    pre, after = read("pre-" + name), read("after-" + name)
    if pre != after:
        gone = [l for l in pre if l not in after]
        new = [l for l in after if l not in pre]
        fail.append(f"{name} changed")
        for l in gone:
            print(f"  {name} before: {l}", file=sys.stderr)
        for l in new:
            print(f"  {name} after:  {l}", file=sys.stderr)
proven.append("config file digests, secret file metadata and the database inode identical")

# 2. cloudflared: every pre process still running with its role; exactly the same single Till tunnel; new
#    processes only noted unless they are Till's (role) or reference Till (arguments; never printed).
pre, after = read("pre-cloudflared.txt"), read("after-cloudflared.txt")
pre_till = [l for l in pre if l.endswith(" till")]
after_till = [l for l in after if l.endswith(" till")]
for l in pre:
    if l not in after:
        fail.append(f"pre-existing cloudflared process {l} is gone or changed role")
if len(pre_till) != 1:
    fail.append(f"stage 1 recorded {len(pre_till)} Till cloudflared processes (expected exactly 1)")
elif after_till != pre_till:
    fail.append(f"the Till tunnel is not exactly the stage-1 process {pre_till[0].split()[0]} "
                f"(now: {', '.join(x.split()[0] for x in after_till) or 'none'})")
host = re.sub(r"^[a-z]+://", "", origin).split("/")[0].split(":")[0].lower()
till_ref = re.compile(r":1868[012](?!\d)")
for l in after:
    if l in pre:
        continue
    pid, role = l.split()
    if role == "till":
        continue  # already a failure above (a second or replaced Till tunnel)
    try:
        args = [a.decode("utf-8", "replace") for a in open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0") if a]
    except OSError:
        notes.append(f"NOTE: new cloudflared process {pid} exited before inspection (not started or touched by this package)")
        continue
    if any(till_ref.search(a) or (host and host in a.lower()) for a in args):
        fail.append(f"a new cloudflared process targets Till (pid {pid}; arguments not shown)")
    else:
        notes.append(f"NOTE: new cloudflared process {pid} not started or touched by this package (left running)")
    del args
if pre_till:
    proven.append(f"Till tunnel PID {pre_till[0].split()[0]} unchanged; all {len(pre)} stage-1 cloudflared processes still running")

# 3. Non-Till containers: every stage-1 container present with the same ID, name and state; new ones only noted.
pre, after = read("pre-other-containers.txt"), read("after-other-containers.txt")
for l in pre:
    if l not in after:
        cid, name = l.split()[:2]
        now = [x for x in after if x.split()[0] == cid]
        fail.append(f"non-Till container {name} ({cid}) " + (f"changed: {l} -> {now[0]}" if now else "is gone"))
pre_ids = {l.split()[0] for l in pre}
for l in after:
    if l.split()[0] not in pre_ids:
        cid, name = l.split()[:2]
        notes.append(f"NOTE: new non-Till container {name} ({cid}) not started or touched by this package")
proven.append(f"all {len(pre)} stage-1 non-Till containers unchanged (ID, name, state)")

for n in notes:
    print(n)
if fail:
    for x in fail:
        print("STOP: " + x, file=sys.stderr)
    sys.exit(1)
print("PASS preserved: " + "; ".join(proven) + (f" ({len(notes)} note(s) above)" if notes else ""))
PY
}

finish_stage3() {  # stage 3 after a verified migration: read-only checks, source swap, start the RC
  till_py "$NEW_IMAGE" -m app.live diagnose --config "$CONFIG" > "$WORK/diagnose.json" 2> "$WORK/readiness.txt"
  readiness_gate "$WORK/readiness.txt"
  till_py "$NEW_IMAGE" -m app.live audit --config "$CONFIG" > "$WORK/audit-3.txt"
  grep -qF '(no provisioning audit records)' "$WORK/audit-3.txt" || { cat "$WORK/audit-3.txt" >&2; die "unexpected audit records"; }
  echo "PASS audit: no provisioning record yet (merchant-key writes the first)"
  backup_check "$WORK/backup-check-3.json"
  backup_check_gate "$WORK/backup-check-3.json" strict || die "backup-check gate failed (see above); the RC was not started"
  check_stopped compare "$(cat "$WORK/baseline.json")" > "$WORK/compare-3a.txt" || true
  result_ok "$WORK/compare-3a.txt" "the read-only checks changed the migrated file"
  mv "$TILL_ROOT/source" "$OLD_SRC"
  mv "$NEW" "$TILL_ROOT/source"
  echo "source: $(running_sha); M7D export kept at $OLD_SRC"
  docker rm till6c-backend >/dev/null
  start_backend "$NEW_IMAGE"
  readiness_gate "$WORK/backend-start.log"
  check_live compare "$(cat "$WORK/baseline.json")" > "$WORK/compare-3.txt" || true
  result_ok "$WORK/compare-3.txt" "ledger changed across the backend swap"
  mark 3
}

case "${1:-}" in
1)
  checksums
  test "$(running_sha)" = "$OLD_SHA" || die "running source export is not M7D $OLD_SHORT"
  test -f "$DB" || die "live database missing"
  test ! -e "$WORK" || die "$WORK exists: this package already ran; inspect it, keep it (rename, never delete)"
  test ! -e "$NEW" && test ! -e "$OLD_SRC" || die "a previous source export is in the way ($NEW or $OLD_SRC)"
  cont_gate till6c-backend "$OLD_IMAGE" true
  WEB_NOW="$(docker inspect -f '{{.Config.Image}}' till6c-web)"
  case "$WEB_NOW" in till6c-web:*) ;; *) die "unexpected web image $WEB_NOW" ;; esac
  cont_gate till6c-web "$WEB_NOW" true
  test "$(wc -l < "$TILL_ROOT/config/base-image-digests.txt")" -ge 3 || die "base image digests missing"
  telegram_prereq_gate
  install -d -m 0700 "$TILL_ROOT/backups" "$WORK"
  echo "$WEB_NOW" > "$WORK/prev-web-image.txt"
  docker image inspect -f '{{.Id}}' "$OLD_IMAGE" > "$WORK/prev-backend-image-id.txt"
  snapshot_env "$WORK/pre"
  grep -q ' till$' "$WORK/pre-cloudflared.txt" || die "Till cloudflared (metrics 127.0.0.1:18682) not running"
  edge_gate
  check_live preflight 5 > "$WORK/preflight.txt" || true
  result_ok "$WORK/preflight.txt" "ledger preflight failed (open orders, pending Telegram updates, boundary or schema v5)"
  merchant_note "$WORK/preflight.txt"
  probe m7d "$WORK/probe-pre.txt"
  webhook_gate "$WORK/webhook-pre.json"
  echo "Recorded: web image $WEB_NOW; backend $OLD_IMAGE; origin $(origin); target $SHA"
  mark 1
  ;;
2)
  checksums; need 1
  test ! -e "$NEW" || die "$NEW exists"
  install -d -m 0755 "$NEW"
  tar -xzf "till-m13-$SHORT-bundle.tar.gz" -C "$NEW"
  test "$(cat "$NEW/RUNTIME_BASE_SHA")" = "$SHA" || die "the bundle is not $SHA"
  install -m 0644 operator-functions.sh "$NEW/deploy/m6c/operator-functions.sh"
  cmp -s operator-functions.sh "$NEW/deploy/m6c/operator-functions.sh"
  echo "$SHA" > "$NEW/DEPLOYMENT_PREPARATION_SHA"; chmod 0644 "$NEW/DEPLOYMENT_PREPARATION_SHA"
  python3 -I - "$TILL_ROOT/source" "$NEW" expected-changes.txt <<'CHECK' || die "source export check failed (see the reason above); nothing was built"
import hashlib, os, re, sys
old, new, expected = sys.argv[1], sys.argv[2], sys.argv[3]
def tree(r):
    return {os.path.relpath(os.path.join(d, f), r): hashlib.sha256(open(os.path.join(d, f), 'rb').read()).hexdigest()
            for d, _, fs in os.walk(r) for f in fs}
a, b = tree(old), tree(new)
changed = sorted(p for p in set(a) | set(b) if a.get(p) != b.get(p))
want = [l.strip() for l in open(expected) if l.strip()]
if changed != want:
    print('unexpected:', sorted(set(changed) - set(want)), 'missing:', sorted(set(want) - set(changed)))
    sys.exit('STOP: the running source export or the new export differs from the reviewed change list')
for f in ('backend/requirements.lock', 'deploy/m6c/Dockerfile.backend', 'deploy/m6c/Dockerfile.web',
          'deploy/m6c/testnet-public.template.json', 'deploy/m6c/create-secrets.py',
          'g2-app/package.json', 'g2-app/package-lock.json'):
    assert a[f] == b[f], 'STOP: ' + f + ' differs'
conf = open(os.path.join(new, 'deploy/m6c/nginx.conf')).read()
routes = re.search(r'location ~ \^/\(([a-z|]+)\)\(/\|\$\)', conf)
names = set(routes.group(1).split('|')) if routes else set()
missing = {'health', 'pair', 'seller', 'orders', 'pay', 'telegram', 'merchant', 'session'} - names
assert not missing, ('STOP: the gateway (deploy/m6c/nginx.conf) does not proxy ' + ', '.join(sorted(missing)) +
                     '; the merchant console (/merchant/*, /session/logout) would get 404 through the public origin')
assert 'merchants' not in names, 'STOP: the gateway publishes /merchants (self-service registration)'
print(f'PASS exactly the {len(changed)} reviewed paths differ; lock files, Dockerfiles, config template and'
      ' credential helper are byte-identical; the gateway proxies the merchant console routes')
CHECK
  for t in "$NEW_IMAGE" "$NEW_WEB"; do
    if docker image inspect "$t" >/dev/null 2>&1; then die "$t already exists; inspect it instead of overwriting"; fi
  done
  PYTHON_BASE="$(sed -n '1p' "$TILL_ROOT/config/base-image-digests.txt")"
  NODE_BASE="$(sed -n '2p' "$TILL_ROOT/config/base-image-digests.txt")"
  NGINX_BASE="$(sed -n '3p' "$TILL_ROOT/config/base-image-digests.txt")"
  cd "$NEW"
  docker build --label "org.opencontainers.image.revision=$SHA" --build-arg PYTHON_BASE="$PYTHON_BASE" \
    -f deploy/m6c/Dockerfile.backend -t "$NEW_IMAGE" .
  docker build --label "org.opencontainers.image.revision=$SHA" --build-arg NODE_BASE="$NODE_BASE" \
    --build-arg NGINX_BASE="$NGINX_BASE" --build-arg TILL_PUBLIC_ORIGIN="$(origin)" \
    -f deploy/m6c/Dockerfile.web -t "$NEW_WEB" .
  cd "$HERE"
  docker image inspect -f '{{.Id}}' "$NEW_IMAGE" > "$WORK/image-id-till6c-backend.txt"
  docker image inspect -f '{{.Id}}' "$NEW_WEB" > "$WORK/image-id-till6c-web.txt"
  image_gate "$NEW_IMAGE"; image_gate "$NEW_WEB"
  docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
    --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m --entrypoint python "$NEW_IMAGE" -c \
    'import app.db as d, app.main as m; assert d.SCHEMA_VERSION == 7; assert "merchants" in m.CAPABILITIES and "list_orders" in m.CAPABILITIES; print("PASS backend image offline: schema v7, capabilities", ",".join(m.CAPABILITIES))'
  docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
    --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m "$NEW_WEB" -t
  docker run --rm --network none --entrypoint grep "$NEW_WEB" -rqF "$(origin)" /srv/till/web \
    || die "companion does not embed the current public origin"
  docker run --rm --network none --entrypoint grep "$NEW_WEB" -rqF "$WEB_MARKER" /srv/till/web \
    || die "companion does not contain the merchant console"
  echo "PASS companion embeds $(origin) and the merchant console; nginx config valid"
  old_image_gate
  echo "PASS rollback images present: $OLD_IMAGE (recorded id) and $(cat "$WORK/prev-web-image.txt")"
  mark 2
  ;;
3)
  checksums; need 2
  image_gate "$NEW_IMAGE"
  test "$(running_sha)" = "$OLD_SHA" || die "running source export is not M7D $OLD_SHORT"
  test -d "$NEW" && test ! -e "$OLD_SRC" || die "source exports not as stage 2 left them ($NEW, $OLD_SRC)"
  cont_gate till6c-backend "$OLD_IMAGE" true
  check_live preflight 5 > "$WORK/preflight-3.txt" || true
  result_ok "$WORK/preflight-3.txt" "ledger preflight failed just before the stop (nothing stopped)"
  docker stop till6c-backend >/dev/null
  stopped_gate "$OLD_IMAGE"
  BACKUP="$WORK/backup"
  install -d -m 0700 "$BACKUP"
  cp -p "$DB" "$BACKUP/live-testnet.db"
  python3 -I - "$BACKUP/live-testnet.db" "$DB" > "$WORK/backup.txt" <<'PY' 
import hashlib, sqlite3, sys
backup, live = sys.argv[1], sys.argv[2]
digest = lambda p: hashlib.sha256(open(p, 'rb').read()).hexdigest()
assert digest(backup) == digest(live), 'STOP: backup differs from the stopped live file'
c = sqlite3.connect(f'file:{backup}?mode=ro&immutable=1', uri=True)
assert c.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'STOP: backup integrity check failed'
assert c.execute('PRAGMA user_version').fetchone()[0] == 5, 'STOP: expected a schema v5 database'
print('PASS verified backup (schema v5, integrity ok)', digest(backup))
PY
  cat "$WORK/backup.txt"
  sha256sum "$BACKUP/live-testnet.db" > "$WORK/backup.sha256"
  check_stopped facts > "$WORK/baseline-v5.json"
  check_stopped preflight 5 > "$WORK/stopped-preflight.txt" || true
  result_ok "$WORK/stopped-preflight.txt" "stopped-database gate failed"
  # The audited, offline v5 -> v7 migration with the RC binary (atomic; settles nothing).
  till_py "$NEW_IMAGE" -m app.cli migrate --backup-verified --database "$LIVE_DB" > "$WORK/migrate.txt" 2>&1 \
    || { cat "$WORK/migrate.txt" >&2; die "migration failed; the database keeps its previous schema (rollback restores the backup)"; }
  cat "$WORK/migrate.txt"
  head -n 1 "$WORK/migrate.txt" | grep -q '^Schema v7 ready' || die "migration did not report Schema v7 ready"
  test "$(grep -c '(identical)\.$' "$WORK/migrate.txt")" = 2 || die "migration did not report both ledger digests (identical)"
  echo "PASS migrate --backup-verified: Schema v7 ready, merchant and audit layer digests (identical)"
  stopped_gate "$OLD_IMAGE"
  check_stopped migrated "$(cat "$WORK/baseline-v5.json")" > "$WORK/migrated.txt" || true
  result_ok "$WORK/migrated.txt" "the migration changed an existing row, table or checkpoint"
  merchant_note "$WORK/migrated.txt"
  check_stopped facts > "$WORK/baseline.json"
  finish_stage3
  ;;
resume-3)
  # Recovery for exactly one state: stage 3 migrated the database (verified), then stopped before the source swap
  # (e.g. the read-only backup-check mount of package 11d7ef4). Every fact is re-verified; the migration never reruns.
  checksums; need 2
  test ! -e "$WORK/stage3.ok" || die "stage 3 already passed; nothing to resume"
  test -f "$WORK/backup.sha256" && sha256sum -c --quiet "$WORK/backup.sha256" || die "the verified v5 backup does not match backup.sha256"
  head -n 1 "$WORK/migrate.txt" | grep -q '^Schema v7 ready' || die "migrate.txt does not show a completed migration"
  test "$(grep -c '(identical)\.$' "$WORK/migrate.txt")" = 2 || die "migrate.txt does not report both digests (identical)"
  [[ "$(tail -n 1 "$WORK/migrated.txt")" == "RESULT: PASS"* ]] || die "the migrated-rows gate (migrated.txt) did not pass"
  test -f "$WORK/baseline.json" && test -f "$WORK/baseline-v5.json" || die "the stage 3 baselines are missing"
  test "$(running_sha)" = "$OLD_SHA" || die "the running source export is not M7D $OLD_SHORT (the swap already happened?)"
  test -d "$NEW" && test "$(cat "$NEW/RUNTIME_BASE_SHA")" = "$SHA" || die "$NEW is missing or not $SHA"
  cmp -s operator-functions.sh "$NEW/deploy/m6c/operator-functions.sh" || die "the prepared export's helper differs from this package's"
  test ! -e "$OLD_SRC" || die "$OLD_SRC exists"
  image_gate "$NEW_IMAGE"
  old_image_gate
  docker container inspect till6c-backend >/dev/null 2>&1 || die "no till6c-backend container (expected the stopped M7D one)"
  stopped_gate "$OLD_IMAGE"
  python3 -I -c 'import sqlite3, sys; v = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro&immutable=1", uri=True).execute("PRAGMA user_version").fetchone()[0]; sys.exit(0 if v == 7 else f"STOP: live database is schema v{v}, not 7")' "$DB"
  check_stopped compare "$(cat "$WORK/baseline.json")" > "$WORK/compare-resume.txt" || true
  result_ok "$WORK/compare-resume.txt" "the database is not exactly what the migration produced (baseline.json)"
  echo "PASS resume-3 preconditions: verified backup, completed migration ($(head -c 60 "$WORK/migrate.txt")...), migrated rows, schema v7 identical to the post-migration baseline, M7D stopped, source not swapped"
  TS="$(date -u +%Y%m%dT%H%M%SZ)"
  for f in "$WORK"/backup-check-3.json "$WORK"/backup-check-3.json.stderr "$WORK"/backup-check-3.json.exit; do
    if test -e "$f"; then mv "$f" "$f.failed-$TS"; fi
  done
  echo "kept the failed backup-check output as backup-check-3.json*.failed-$TS"
  finish_stage3
  ;;
4)
  need 3
  cont_gate till6c-backend "$NEW_IMAGE" true
  probe rc "$WORK/probe-4.txt"
  python3 -I - "$WORK/probe-pre.txt" "$WORK/probe-4.txt" <<'PY'
import json, sys
a, b = (json.loads(open(p).readline()) for p in sys.argv[1:3])
ta, tb = a['today'], b['today']
if ta['business_date'] == tb['business_date']:
    assert (ta['count'], ta['total_nano']) == (tb['count'], tb['total_nano']), f'STOP: today changed: {ta} -> {tb}'
    print('PASS today unchanged:', tb)
else:
    print('NOTE business day rolled over; lifetime totals are compared by the ledger check:', ta, '->', tb)
PY
  check_live compare "$(cat "$WORK/baseline.json")" > "$WORK/compare-4.txt" || true
  result_ok "$WORK/compare-4.txt" "ledger changed"
  merchant_note "$WORK/compare-4.txt"
  webhook_gate "$WORK/webhook-4.json"
  edge_gate
  mark 4
  ;;
5)
  checksums; need 4
  image_gate "$NEW_WEB"
  cont_gate till6c-web "$(cat "$WORK/prev-web-image.txt")" true
  docker stop till6c-web >/dev/null
  cont_gate till6c-web "$(cat "$WORK/prev-web-image.txt")" false
  docker rm till6c-web >/dev/null
  start_web "$NEW_WEB"
  edge_gate
  curl -fsS -o "$WORK/index.html" "$(origin)/"
  ASSET="$(python3 -I -c 'import re, sys; m = re.search(r"/assets/[A-Za-z0-9._-]+\.js", open(sys.argv[1]).read()); print(m.group(0) if m else "")' "$WORK/index.html")"
  test -n "$ASSET" || die "no script asset in the public index"
  curl -fsS -o "$WORK/public-asset.js" "$(origin)$ASSET"
  grep -qF "$WEB_MARKER" "$WORK/public-asset.js" || die "public companion is not the new build"
  echo "PASS public companion serves the new build ($ASSET)"
  curl -fsS -D "$WORK/cors-headers.txt" -o /dev/null -H "Origin: $(origin)" "$(origin)/health"
  grep -qiF "access-control-allow-origin: $(origin)" "$WORK/cors-headers.txt" || die "CORS does not allow the public origin"
  echo "PASS CORS allows $(origin)"
  console_routes_gate
  mark 5
  ;;
6)
  need 5
  cont_gate till6c-backend "$NEW_IMAGE" true
  echo "Letting the watcher poll for $POLL_SECONDS s..."; sleep "$POLL_SECONDS"
  check_live compare "$(cat "$WORK/baseline.json")" > "$WORK/compare-6a.txt" || true
  result_ok "$WORK/compare-6a.txt" "ledger changed while polling"
  docker stop till6c-backend >/dev/null
  stopped_gate "$NEW_IMAGE"
  check_stopped compare "$(cat "$WORK/baseline.json")" > "$WORK/compare-6b.txt" || true
  result_ok "$WORK/compare-6b.txt" "ledger changed (stopped check)"
  docker rm till6c-backend >/dev/null
  start_backend "$NEW_IMAGE"
  readiness_gate "$WORK/backend-start.log"
  probe rc "$WORK/probe-6.txt"
  check_live compare "$(cat "$WORK/baseline.json")" > "$WORK/compare-6c.txt" || true
  result_ok "$WORK/compare-6c.txt" "ledger changed after restart"
  merchant_note "$WORK/compare-6c.txt"
  webhook_gate "$WORK/webhook-6.json"
  edge_gate
  console_routes_gate
  preserved_gate
  docker ps --filter label=com.till.demo=m6c --format '{{.Names}} {{.Status}} {{.Image}}'
  mark 6
  echo "M13 DEPLOYMENT VERIFIED: $NEW_IMAGE + $NEW_WEB on schema v7; ledger, boundary, checkpoints, config,"
  echo "credentials, tunnel and webhook preserved. Optional next: bash deploy.sh key --issue-seller-1-console-key"
  ;;
key)
  [ "${2:-}" = --issue-seller-1-console-key ] || die "this optional stage needs the explicit flag --issue-seller-1-console-key"
  need 6
  cont_gate till6c-backend "$NEW_IMAGE" true
  test ! -e "$KEYS" || die "$KEYS exists: a key was already issued by this package; keep it"
  test ! -e "$WORK/stagekey.ok" || die "the seller-1 key stage already ran"
  install -d -o "$(runtime_owner)" -g "$(runtime_group)" -m 0700 "$KEYS"
  EXTRA_MOUNT=(--mount "type=bind,src=$KEYS,dst=/run/till-keyout")
  till_py "$NEW_IMAGE" -m app.live merchant-key --config "$CONFIG" --merchant 1 \
    --key-file /run/till-keyout/seller-1.console-key > "$WORK/merchant-key.txt" 2>&1 \
    || { EXTRA_MOUNT=(); cat "$WORK/merchant-key.txt" >&2; die "merchant-key refused; nothing was rotated"; }
  EXTRA_MOUNT=()
  grep -qE 'Merchant key written once to [^ ]*/seller-1\.console-key ' "$WORK/merchant-key.txt" \
    || die "merchant-key did not report the key file"
  test "$(stat -c '%a' "$KEYS/seller-1.console-key")" = 600 || die "key file mode is not 0600"
  test "$(stat -c '%s' "$KEYS/seller-1.console-key")" -gt 0 || die "key file is empty"
  till_py "$NEW_IMAGE" -m app.live audit --config "$CONFIG" --merchant 1 > "$WORK/audit-key.txt"
  test "$(grep -c 'merchant-key' "$WORK/audit-key.txt")" = 1 || { cat "$WORK/audit-key.txt" >&2; die "no single merchant-key audit record"; }
  cat "$WORK/audit-key.txt"
  echo "PASS seller-1 console key written once to $KEYS/seller-1.console-key (0600; never printed);" \
       "one merchant-key audit record. Hand it to the merchant privately; never paste it into chat or logs."
  mark key
  ;;
rollback)
  test -f "$WORK/backup.sha256" && test -f "$WORK/baseline-v5.json" || die "no verified v5 backup recorded by stage 3"
  sha256sum -c --quiet "$WORK/backup.sha256" || die "the verified backup no longer matches its recorded digest"
  old_image_gate
  case "$(running_sha)" in
    "$SHA") test -d "$OLD_SRC" || die "M7D source export $OLD_SRC missing"; SWAPPED=1 ;;
    "$OLD_SHA") SWAPPED=0 ;;   # stage 3 stopped before the source swap (e.g. after the migration)
    *) die "the running source export is neither the release candidate nor M7D" ;;
  esac
  if docker container inspect till6c-backend >/dev/null 2>&1; then
    BACK_NOW="$(docker inspect -f '{{.Config.Image}}' till6c-backend)"
    case "$BACK_NOW" in "$NEW_IMAGE"|"$OLD_IMAGE") ;; *) die "unexpected backend image $BACK_NOW" ;; esac
    if [ "$(docker inspect -f '{{.State.Running}}' till6c-backend)" = true ]; then
      [ "$BACK_NOW" = "$NEW_IMAGE" ] || die "M7D is already running; nothing to roll back"
      docker stop till6c-backend >/dev/null
    fi
    stopped_gate "$BACK_NOW"
  else
    BACK_NOW=""
    no_handles
  fi
  backup_check "$WORK/backup-check-rb.json"
  rc=0; backup_check_gate "$WORK/backup-check-rb.json" loss || rc=$?
  if [ "$rc" = 3 ] && [ "${2:-}" != --accept-loss ]; then
    die "restoring would discard live changes made since the backup (above). Reconcile real testnet payments from the chain first (docs/90 §4), then rerun: bash deploy.sh rollback --accept-loss. The backend is stopped; nothing else changed."
  fi
  [ "$rc" = 0 ] || [ "$rc" = 3 ] || die "backup-check gate failed"
  TS="$(date -u +%Y%m%dT%H%M%SZ)"
  for f in "$DB" "$DB-wal" "$DB-shm" "$DB-journal"; do
    if test -e "$f"; then mv "$f" "$f.v7-rolled-back-$TS"; fi
  done
  echo "kept the replaced database as $DB.v7-rolled-back-$TS (never deleted)"
  cp -p "$WORK/backup/live-testnet.db" "$DB"
  cmp -s "$WORK/backup/live-testnet.db" "$DB" || die "restored file differs from the verified backup"
  check_stopped compare "$(cat "$WORK/baseline-v5.json")" > "$WORK/compare-rb-restored.txt" || true
  result_ok "$WORK/compare-rb-restored.txt" "the restored file is not the verified v5 baseline"
  if [ "$SWAPPED" = 1 ]; then
    mv "$TILL_ROOT/source" "$TILL_ROOT/source.rc-$SHORT-rolled-back-$TS"
    mv "$OLD_SRC" "$TILL_ROOT/source"
  fi
  test "$(running_sha)" = "$OLD_SHA" || die "source export is not M7D after the swap"
  if [ -n "$BACK_NOW" ]; then docker rm till6c-backend >/dev/null; fi
  start_backend "$OLD_IMAGE"
  probe m7d "$WORK/probe-rb.txt"
  check_live compare "$(cat "$WORK/baseline-v5.json")" > "$WORK/compare-rb.txt" || true
  result_ok "$WORK/compare-rb.txt" "ledger differs from the v5 baseline after the rollback"
  if [ "$(docker inspect -f '{{.Config.Image}}' till6c-web)" = "$NEW_WEB" ]; then
    PREV="$(cat "$WORK/prev-web-image.txt")"
    docker stop till6c-web >/dev/null; docker rm till6c-web >/dev/null
    start_web "$PREV"
  fi
  edge_gate
  date -u +%FT%TZ > "$WORK/rollback.ok"
  echo "ROLLED BACK to $OLD_IMAGE + $(docker inspect -f '{{.Config.Image}}' till6c-web) on the verified v5 backup."
  echo "The replaced database and any RC source are kept (renamed). Pair the simulator again (sessions were revoked)."
  ;;
rollback-web)
  test -f "$WORK/prev-web-image.txt" || die "no recorded previous web image"
  PREV="$(cat "$WORK/prev-web-image.txt")"
  docker image inspect "$PREV" >/dev/null
  cont_gate till6c-web "$NEW_WEB" true
  docker stop till6c-web >/dev/null; docker rm till6c-web >/dev/null
  start_web "$PREV"; edge_gate
  echo "ROLLED BACK companion to $PREV (the M7D companion has no merchant console)"
  ;;
status)
  found=0
  for f in "$WORK"/stage*.ok "$WORK"/rollback.ok; do [ -e "$f" ] && { echo "$(basename "$f") $(cat "$f")"; found=1; }; done
  [ "$found" = 1 ] || echo "no stage has passed"
  docker ps --filter label=com.till.demo=m6c --format '{{.Names}} {{.Status}} {{.Image}}'
  echo "source: $(running_sha)"
  if docker inspect -f '{{.State.Running}}' till6c-backend 2>/dev/null | grep -q true; then
    check_live merchants
  else
    check_stopped merchants
  fi
  ;;
*)
  echo "usage: bash deploy.sh 1|2|3|resume-3|4|5|6|key --issue-seller-1-console-key|rollback [--accept-loss]|rollback-web|status" >&2; exit 2 ;;
esac
