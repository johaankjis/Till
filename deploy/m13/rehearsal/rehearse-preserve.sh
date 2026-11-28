#!/usr/bin/env bash
# Rehearsal of the stage 6 preservation proof (stand-ins only; read-only mounts enforced by the shim).
#   RH_PY=... RH_NODE_MODULES=... bash deploy/m13/rehearsal/rehearse-preserve.sh <new work dir> <target> <old scripts> <fixed scripts>
# P   reproduce the live stop: <old scripts> package (on <target>), stages 1-5, a NEW unrelated named cloudflared
#     starts, stage 6 STOPs on cloudflared.txt; then the <fixed scripts> package dropped into the same staging
#     folder reruns stage 6 from that exact state -> NOTE + STAGE 6 PASS + M13 DEPLOYMENT VERIFIED.
# N1-N7 negative cases with the fixed package (stages 1-5, perturb, stage 6).
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(git -C "$HERE" rev-parse --show-toplevel)"
S="$1"; T="$(git -C "$REPO" rev-parse "$2^{commit}")"; OLD="$(git -C "$REPO" rev-parse "$3^{commit}")"
NEWS="$(git -C "$REPO" rev-parse "$4^{commit}")"
: "${RH_PY:?}" "${RH_NODE_MODULES:?}"
[ ! -e "$S" ] || { echo "$S exists" >&2; exit 2; }
mkdir -p "$S"
export RH="$S/rh" RH_PY RH_NODE_MODULES RH_BUILD_CACHE="$S/build-cache"
TOKEN=SECRETVALUE_m13_rehearsal_do_not_print
EXTRA_PIDS=()
spawn() {  # spawn <argv0> <python args...>: a named stand-in process (python sleeps; args are only cmdline text)
  local name="$1"; shift
  (setsid bash -c 'echo $$ > "$0"; exec -a "$1" python3 -c "import time; time.sleep(100000)" "${@:2}"' \
     "$S/spawn.pid" "$name" "$@" >/dev/null 2>&1 &) >/dev/null 2>&1
  for _ in $(seq 1 20); do test -s "$S/spawn.pid" && break; sleep 0.1; done
  EXTRA_PIDS+=("$(cat "$S/spawn.pid")"); rm -f "$S/spawn.pid"
}
cleanup_extra() { for p in "${EXTRA_PIDS[@]}"; do kill "$p" 2>/dev/null; done; EXTRA_PIDS=(); }
fresh() {
  cleanup_extra
  bash "$HERE/teardown.sh" "$RH" >/dev/null 2>&1
  bash "$HERE/setup.sh" "$S/$1" "$S/model" "$S/v5.db" "$RH" > "$S/setup.log" 2>&1 \
    || { echo "  setup failed:"; tail -n 5 "$S/setup.log"; exit 1; }
}
restage() {
  rm -f "$RH/staging"/*
  cp "$S/$1"/* "$RH/staging/"
  local real=6c331a8f1965d1d0675663302ed84b49f211cbfd89f07799fea5c0cb03b85930 recon
  recon="$(python3 -I -c "import sqlite3,sys; print(sqlite3.connect('file:'+sys.argv[1]+'?mode=ro&immutable=1', uri=True).execute('select boundary_digest from provisioning_boundary where seller_id = 1').fetchone()[0])" "$S/v5.db")"
  sed -i "s/$real/$recon/" "$RH/staging/till_m13_check.py"
  (cd "$RH/staging" && sed -i '/till_m13_check.py/d' SHA256SUMS && sha256sum till_m13_check.py >> SHA256SUMS)
  echo "   staging now holds $1 (target $(cut -c1-7 "$RH/staging/TARGET_SHA"), scripts $(cut -c1-7 "$RH/staging/SCRIPTS_SHA"))"
}
N=0
run() {
  N=$((N + 1)); LOG="$S/run-$(printf %03d $N).log"
  "$HERE/run.sh" "$@" > "$LOG" 2>&1; local rc=$?
  echo "  deploy.sh $* -> exit $rc :: $(grep -E '^(STOP|STAGE|M13 DEPLOYMENT)' "$LOG" | tail -n 1 | cut -c1-200)   [$(basename "$LOG")]"
}
show() { grep -E '^(NOTE|STOP|PASS preserved|  [a-z.0-9]+ (before|after):|[+ -]?[0-9]+ (till|other)$)' "$LOG" | sed 's/^/     | /'; }
upto5() { fresh pkg-fixed; for st in 1 2 3 4 5; do run "$st" >/dev/null; done; echo "   stages 1-5 PASS: $(ls "$RH"/root/backups/m13-*/stage5.ok >/dev/null 2>&1 && echo yes || echo NO)"; }

echo "== build: v5 database written by M7D; packages on target $(git -C "$REPO" rev-parse --short "$T"), scripts old=$(git -C "$REPO" rev-parse --short "$OLD") fixed=$(git -C "$REPO" rev-parse --short "$NEWS")"
"$RH_PY" "$REPO/backend/tools/m7d_migration_rehearsal.py" --keep "$S/b3" | tail -n 1
python3 - "$S/b3/state/live-testnet.db.v5-backup" "$S/v5.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close()
PY
bash "$REPO/deploy/m13/mkpkg.sh" --scripts-from "$OLD" "$T" "$S/pkg-old" --model "$S/model" | tail -n 1
bash "$REPO/deploy/m13/mkpkg.sh" --scripts-from "$NEWS" "$T" "$S/pkg-fixed" | tail -n 1

echo "== P. live stop reproduced with the old scripts, then stage 6 rerun with the fixed scripts from that exact state"
fresh pkg-old
for st in 1 2 3 4 5; do run "$st"; done
spawn cloudflared tunnel --no-autoupdate run unrelated-tunnel
echo "   started an unrelated named cloudflared stand-in, pid ${EXTRA_PIDS[-1]}"
run 6; show
restage pkg-fixed
run 6; show
grep -E '^M13 DEPLOYMENT VERIFIED' "$LOG" | sed 's/^/     | /'
echo "   kept evidence: $(cd "$RH"/root/backups/m13-* && ls -d after-*.failed-* | tr '\n' ' ')"

echo "== N. negative cases (fixed scripts; stages 1-5, perturb, stage 6)"
echo " N1 Till tunnel PID replaced (same arguments, new process)"; upto5
kill "$(cat "$RH/tunnel.pid")"; sleep 0.5
(cd "$RH" && setsid bash -c 'echo $$ > tunnel.pid; exec -a cloudflared python3 '"$HERE"'/tunnel.py --metrics 127.0.0.1:18682' >/dev/null 2>&1 &) >/dev/null 2>&1; sleep 1
run 6; show
echo " N2 pre-existing unrelated cloudflared gone"; upto5
kill "$(cat "$RH/other-cloudflared.pid")"; sleep 0.5
run 6; show
echo " N3 new cloudflared whose arguments contain 127.0.0.1:18680"; upto5
spawn cloudflared tunnel --url http://127.0.0.1:18680
run 6; show
echo " N4 new unrelated cloudflared with a token argument"; upto5
spawn cloudflared tunnel run --token "$TOKEN"
run 6; show
if grep -rqF "$TOKEN" "$S"/run-*.log "$RH/root/backups" "$RH/staging" 2>/dev/null; then echo "   TOKEN LEAKED"; else echo "   token absent from every run log, the work folder and the staging folder (grep)"; fi
echo " N5 config file and secret file metadata changed"; upto5
echo '# changed' >> "$RH/root/config/cloudflared.yml"; touch -d '2026-01-01 00:00:00' "$RH/root/secrets/telegram.token"
run 6; show
echo " N6 new unrelated container"; upto5
spawn other-app-process
python3 - "$RH/shim/state.json" "${EXTRA_PIDS[-1]}" <<'PY'
import json, sys
s = json.load(open(sys.argv[1]))
s["containers"]["unrelated-app"] = {"id": "f00dfeedbeef" * 5 + "0123", "image": "unrelated:latest", "labels": {},
                                    "restart": "always", "pid": int(sys.argv[2]), "log": "/dev/null"}
json.dump(s, open(sys.argv[1], "w"), indent=1)
PY
run 6; show
echo " N7 pre-existing non-Till container stopped"; upto5
kill "$(cat "$RH/hermes.pid")"; sleep 0.5
run 6; show
cleanup_extra
bash "$HERE/teardown.sh" "$RH" >/dev/null 2>&1
echo "== done; logs in $S"
