#!/usr/bin/env bash
# Rehearsal of the stage 3 backup-check incident and its recovery, with read-only bind mounts ENFORCED by the shim.
#   RH_PY=... RH_NODE_MODULES=... bash deploy/m13/rehearsal/rehearse-recovery.sh <new work dir> <published RC> <fix commit>
# R1  published package (scripts of <published RC>) stages 1-3 -> the production failure; then the RECOVERY package
#     (TARGET_SHA/bundle <published RC>, scripts <fix commit>) dropped into the same staging dir: resume-3, 4, 5, 6.
# R2  same failure state -> recovery package `rollback` (v7 kept renamed, verified v5 restored, M7D running).
# R3  resume-3 refusals: database changed since the migration, stage3.ok present, M7D container running,
#     a package for another target.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(git -C "$HERE" rev-parse --show-toplevel)"
S="$1"; BASE="$(git -C "$REPO" rev-parse "$2^{commit}")"; FIX="$(git -C "$REPO" rev-parse "$3^{commit}")"
: "${RH_PY:?}" "${RH_NODE_MODULES:?}"
[ ! -e "$S" ] || { echo "$S exists" >&2; exit 2; }
mkdir -p "$S"
export RH="$S/rh" RH_PY RH_NODE_MODULES RH_BUILD_CACHE="$S/build-cache"
DB="$RH/root/state/live-testnet.db"
SQL() { python3 -I -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute(sys.argv[2]); c.commit()" "$DB" "$1"; }
fresh() {
  bash "$HERE/teardown.sh" "$RH" >/dev/null 2>&1
  bash "$HERE/setup.sh" "$S/$1" "$S/model" "$S/v5.db" "$RH" > "$S/setup.log" 2>&1 \
    || { echo "  setup failed:"; tail -n 5 "$S/setup.log"; exit 1; }
}
restage() {  # the operator replaces the staging folder's package files (rehearsal: same boundary-constant swap)
  rm -f "$RH/staging"/*
  cp "$S/$1"/* "$RH/staging/"
  local real=6c331a8f1965d1d0675663302ed84b49f211cbfd89f07799fea5c0cb03b85930 recon
  recon="$(python3 -I -c "import sqlite3,sys; print(sqlite3.connect('file:'+sys.argv[1]+'?mode=ro&immutable=1', uri=True).execute('select boundary_digest from provisioning_boundary where seller_id = 1').fetchone()[0])" "$S/v5.db")"
  sed -i "s/$real/$recon/" "$RH/staging/till_m13_check.py"
  (cd "$RH/staging" && sed -i '/till_m13_check.py/d' SHA256SUMS && sha256sum till_m13_check.py >> SHA256SUMS)
  echo "   staging now holds $1 (TARGET_SHA $(cut -c1-7 "$RH/staging/TARGET_SHA")$(test -f "$RH/staging/SCRIPTS_SHA" && echo ", scripts $(cut -c1-7 "$RH/staging/SCRIPTS_SHA")"))"
}
N=0
run() {
  N=$((N + 1)); local log="$S/run-$(printf %03d $N).log"
  "$HERE/run.sh" "$@" > "$log" 2>&1; local rc=$?
  echo "  deploy.sh $* -> exit $rc :: $(grep -E '^(STOP|STAGE|ROLLED|M13 DEPLOYMENT|json.decoder|PASS resume-3)' "$log" | tail -n 1 | cut -c1-220)   [$(basename "$log")]"
}
state() {
  python3 -I - "$DB" "$RH/shim/state.json" "$RH/root" <<'PY'
import json, os, sqlite3, sys
db, st, root = sys.argv[1:4]
v = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True).execute("pragma user_version").fetchone()[0]
c = json.load(open(st))["containers"]
alive = lambda p: p is not None and os.path.exists(f"/proc/{p}")
cont = ", ".join(f"{n}={x['image']}({'running' if alive(x.get('pid')) else 'stopped'})" for n, x in sorted(c.items()) if n.startswith("till6c"))
src = open(os.path.join(root, "source", "RUNTIME_BASE_SHA")).read()[:7]
kept = sorted(f for f in os.listdir(os.path.join(root, "state")) if "rolled-back" in f and f.endswith("Z"))
print(f"   state: live db v{v}; source {src}; {cont}" + (f"; kept {kept}" if kept else ""))
PY
}
fail_state() {  # the production state: published package stages 1-3, backup-check fails after the migration
  fresh pkg-published; run 1; run 2; run 3
  grep -h -E 'BLOCKED|JSONDecodeError|STOP' "$S/run-$(printf %03d $N).log" | sed 's/^/     | /'
  state
}

echo "== build: M7D-written v5 database; packages published=$(git -C "$REPO" rev-parse --short "$BASE"), recovery=scripts $(git -C "$REPO" rev-parse --short "$FIX") on target $(git -C "$REPO" rev-parse --short "$BASE")"
"$RH_PY" "$REPO/backend/tools/m7d_migration_rehearsal.py" --keep "$S/b3" | tail -n 1
python3 - "$S/b3/state/live-testnet.db.v5-backup" "$S/v5.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close()
PY
bash "$REPO/deploy/m13/mkpkg.sh" --scripts-from "$BASE" "$BASE" "$S/pkg-published" --model "$S/model" | tail -n 1
bash "$REPO/deploy/m13/mkpkg.sh" --scripts-from "$FIX" "$BASE" "$S/pkg-recovery" | tail -n 2
bash "$REPO/deploy/m13/mkpkg.sh" "$FIX" "$S/pkg-other-target" | tail -n 1
cmp "$S/pkg-published/till-m13-${BASE:0:7}-bundle.tar.gz" "$S/pkg-recovery/till-m13-${BASE:0:7}-bundle.tar.gz" \
  && cmp "$S/pkg-published/expected-changes.txt" "$S/pkg-recovery/expected-changes.txt" \
  && echo "   recovery bundle and change list are byte-identical to the published package's"

echo "== R1 production failure reproduced, then resume-3 and stages 4-6 with the recovery package"
fail_state
restage pkg-recovery
run resume-3; run 4; run 5; run 6
ls "$RH/root/backups/m13-${BASE:0:7}" | grep -E '^backup-check-3' | sed 's/^/     kept: /'
state

echo "== R2 same failure state, then rollback with the recovery package"
fail_state
restage pkg-recovery
run rollback
state

echo "== R3 resume-3 refusals (each from the failure state, recovery package)"
echo " R3a database changed since the migration"; fail_state; restage pkg-recovery
SQL "INSERT INTO customers (telegram_id, username, chat_id, first_seen_at) VALUES (909, 'latecomer', 909, '2026-11-28T12:00:00Z')"
run resume-3
echo " R3b stage3.ok already present"; fail_state; restage pkg-recovery
date -u +%FT%TZ > "$RH/root/backups/m13-${BASE:0:7}/stage3.ok"; run resume-3
echo " R3c the M7D container is running (stand-in state edited to a live process)"; fail_state; restage pkg-recovery
(setsid sleep 600 >/dev/null 2>&1 & echo $! > "$S/fake-running.pid")
python3 - "$RH/shim/state.json" "$(cat "$S/fake-running.pid")" <<'PY'
import json, sys
s = json.load(open(sys.argv[1])); s["containers"]["till6c-backend"]["pid"] = int(sys.argv[2]); json.dump(s, open(sys.argv[1], "w"), indent=1)
PY
run resume-3
kill "$(cat "$S/fake-running.pid")" 2>/dev/null
echo " R3d a package for another target (TARGET_SHA $(git -C "$REPO" rev-parse --short "$FIX"))"; fail_state; restage pkg-other-target
run resume-3
echo " R3e published package's own rollback from the failure state (the old backup-check)"; fail_state
run rollback
bash "$HERE/teardown.sh" "$RH" >/dev/null 2>&1
echo "== done; logs in $S"
