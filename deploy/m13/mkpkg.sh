#!/usr/bin/env bash
# Build the M13 deployment package for one exact release-candidate commit (run by the manager at publish time,
# on a development machine, never on ZimaOS).
#   bash deploy/m13/mkpkg.sh [--scripts-from COMMIT] <rc-commit> <new output dir> [--model DIR] [--overlay DIR]
# --scripts-from COMMIT  RECOVERY package: TARGET_SHA and the bundle stay <rc-commit> (byte-identical bundle,
#                        same change list), but deploy.sh, the checker, the probe, the helper and the README come
#                        from COMMIT's deploy/m13 (recorded in SCRIPTS_SHA, covered by SHA256SUMS)
# --model DIR    also write the model of the RUNNING M7D export (for the local rehearsal)
# --overlay DIR  REHEARSAL ONLY: files laid over the RC export before bundling (the package is marked)
# Reads the repository only through `git archive`. Writes only the output (and model) directories.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(git -C "$HERE" rev-parse --show-toplevel)"
MODEL=""; OVERLAY=""; SCRIPTS=""; POS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --model) MODEL="$2"; shift 2 ;; --overlay) OVERLAY="$2"; shift 2 ;; --scripts-from) SCRIPTS="$2"; shift 2 ;;
    -*) echo "unknown $1" >&2; exit 2 ;; *) POS+=("$1"); shift ;;
  esac
done
[ "${#POS[@]}" = 2 ] || { echo "usage: mkpkg.sh [--scripts-from COMMIT] <rc-commit> <new output dir> [--model DIR] [--overlay DIR]" >&2; exit 2; }
SHA="$(git -C "$REPO" rev-parse --verify "${POS[0]}^{commit}")"; OUT="${POS[1]}"
OLD_SHA=9ba6bdabd4da5c1ee0633b92f6061b544b7fa349
M7D_HELPER_SHA256=fe800a6aee196e50b1a8fecaacd1d96faf8ee880deadcfbc9fab9e03d6a57efe   # M7D package helper
SHORT="${SHA:0:7}"
[ "$SHA" != "$OLD_SHA" ] || { echo "the RC cannot be the running M7D commit" >&2; exit 2; }
[ ! -e "$OUT" ] || { echo "$OUT exists" >&2; exit 2; }
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
mkdir -p "$OUT" "$TMP/live" "$TMP/new" "$TMP/scripts"
# The package scripts: this checkout's deploy/m13, or (recovery) exactly the given commit's.
if [ -n "$SCRIPTS" ]; then
  SCRIPTS="$(git -C "$REPO" rev-parse --verify "$SCRIPTS^{commit}")"
  for f in deploy.sh till_m13_check.py till_m13_probe.py operator-functions.sh README.md; do
    git -C "$REPO" show "$SCRIPTS:deploy/m13/$f" > "$TMP/scripts/$f"
  done
  echo "$SCRIPTS" > "$OUT/SCRIPTS_SHA"
else
  cp "$HERE/deploy.sh" "$HERE/till_m13_check.py" "$HERE/till_m13_probe.py" "$HERE/operator-functions.sh" "$HERE/README.md" "$TMP/scripts/"
fi

# Model of the running export on ZimaOS after M7D stage 3: 9ba6bda archive + RUNTIME_BASE_SHA (the M7D bundle),
# then what M7D stage 2 added: its pinned helper and DEPLOYMENT_PREPARATION_SHA.
git -C "$REPO" archive "$OLD_SHA" | tar -x -C "$TMP/live"
echo "$OLD_SHA" > "$TMP/live/RUNTIME_BASE_SHA"
sed "s/till6c-backend:fe29b70 \"\$@\"/till6c-backend:9ba6bda \"\$@\"/" "$TMP/live/deploy/m6c/operator-functions.sh" > "$TMP/helper"
echo "$M7D_HELPER_SHA256  $TMP/helper" | sha256sum -c --quiet -
install -m 0644 "$TMP/helper" "$TMP/live/deploy/m6c/operator-functions.sh"
echo "$OLD_SHA" > "$TMP/live/DEPLOYMENT_PREPARATION_SHA"

# New export: exact archive of the RC + RUNTIME_BASE_SHA (the bundle), then what stage 2 adds.
git -C "$REPO" archive "$SHA" | tar -x -C "$TMP/new"
if [ -n "$OVERLAY" ]; then
  echo "WARNING: REHEARSAL OVERLAY from $OVERLAY (this package must never be published)" >&2
  cp -R "$OVERLAY"/. "$TMP/new/"
  echo "rehearsal overlay: $(cd "$OVERLAY" && find . -type f | sort | tr '\n' ' ')" > "$OUT/REHEARSAL_OVERLAY"
fi
echo "$SHA" > "$TMP/new/RUNTIME_BASE_SHA"
python3 - "$TMP/new" "$OUT/till-m13-$SHORT-bundle.tar.gz" <<'PY'
import gzip, io, os, sys, tarfile
root, out = sys.argv[1], sys.argv[2]
paths = sorted(os.path.relpath(os.path.join(d, f), root) for d, _, fs in os.walk(root) for f in fs)
buf = io.BytesIO()
with tarfile.open(fileobj=buf, mode='w', format=tarfile.PAX_FORMAT) as t:
    for p in paths:
        full = os.path.join(root, p)
        assert not os.path.islink(full), p
        st = os.lstat(full)
        ti = tarfile.TarInfo(p)
        ti.size = st.st_size
        ti.mtime = 1764028800
        ti.mode = 0o755 if st.st_mode & 0o111 else 0o644
        ti.uid = ti.gid = 0
        ti.uname = ti.gname = ''
        with open(full, 'rb') as fh:
            t.addfile(ti, fh)
with open(out, 'wb') as fh:
    with gzip.GzipFile(filename='', mode='wb', fileobj=fh, mtime=0) as g:
        g.write(buf.getvalue())
print(len(paths), 'files in the bundle')
PY
install -m 0644 "$TMP/scripts/operator-functions.sh" "$TMP/new/deploy/m6c/operator-functions.sh"
echo "$SHA" > "$TMP/new/DEPLOYMENT_PREPARATION_SHA"
python3 - "$TMP/live" "$TMP/new" > "$OUT/expected-changes.txt" <<'PY'
import hashlib, os, sys
def tree(r):
    return {os.path.relpath(os.path.join(d, f), r): hashlib.sha256(open(os.path.join(d, f), 'rb').read()).hexdigest()
            for d, _, fs in os.walk(r) for f in fs}
a, b = tree(sys.argv[1]), tree(sys.argv[2])
print('\n'.join(sorted(p for p in set(a) | set(b) if a.get(p) != b.get(p))))
PY
if [ -n "$MODEL" ]; then
  [ ! -e "$MODEL" ] || { echo "$MODEL exists" >&2; exit 2; }
  mkdir -p "$MODEL"; cp -R "$TMP/live"/. "$MODEL/"
fi
echo "$SHA" > "$OUT/TARGET_SHA"
cp "$TMP/scripts"/* "$OUT/"
chmod 0644 "$OUT"/*; chmod 0755 "$OUT/deploy.sh"
bash -n "$OUT/deploy.sh"
python3 -m py_compile "$OUT/till_m13_check.py" "$OUT/till_m13_probe.py" && rm -rf "$OUT/__pycache__"
(cd "$OUT" && sha256sum deploy.sh till_m13_check.py till_m13_probe.py operator-functions.sh expected-changes.txt \
   TARGET_SHA "till-m13-$SHORT-bundle.tar.gz" README.md $(test -f SCRIPTS_SHA && echo SCRIPTS_SHA) > SHA256SUMS)
[ -z "$SCRIPTS" ] || echo "RECOVERY package: bundle and TARGET_SHA $SHA; scripts from $SCRIPTS"
echo "package $OUT for $SHA ($(wc -l < "$OUT/expected-changes.txt") changed paths vs the running M7D export)"
