#!/usr/bin/env bash
# Rehearsal runner: deploy.sh sees ONLY its REQUIRED_TOOLS (real binaries), bash, and the docker/curl stand-ins.
# Usage: RH=<rehearsal dir> RH_PY=... RH_NODE_MODULES=... run.sh <deploy.sh arguments>
# RH_DROP_TOOL=<name> leaves one tool out (negative case).
HERE="$(cd "$(dirname "$0")" && pwd)"
: "${RH:?}" "${RH_PY:?}" "${RH_NODE_MODULES:?}"
R=$RH/restricted; rm -rf "$R"; mkdir -p "$R"
TOOLS=$(sed -n 's/^REQUIRED_TOOLS="\(.*\)"/\1/p' "$RH/staging/deploy.sh")
[ -n "$TOOLS" ] || { echo "run.sh: no REQUIRED_TOOLS in staging/deploy.sh" >&2; exit 99; }
for t in $TOOLS bash; do [ "$t" = "${RH_DROP_TOOL:-}" ] && continue
  case $t in docker|curl) ln -s "$HERE/bin/$t" "$R/$t" ;; *) ln -s "$(type -P "$t")" "$R/$t" ;; esac
done
export RH RH_PY RH_NODE_MODULES RH_FULL_PATH="$HERE/bin:$PATH" PATH="$R" TILL_REHEARSAL=1 \
  TILL_REHEARSAL_ROOT="$RH/root" TILL_REHEARSAL_AUDIT_CODE="$(cat "$RH/audit-code.txt")"
cd "$RH/staging" && exec bash deploy.sh "$@"
