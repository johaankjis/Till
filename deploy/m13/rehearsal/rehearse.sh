#!/usr/bin/env bash
# Full local rehearsal of the M13 package with stand-ins on a restricted PATH (no Docker, network or secrets).
#   RH_PY=<python with backend requirements> RH_NODE_MODULES=<g2-app node_modules> \
#     bash deploy/m13/rehearsal/rehearse.sh <new work dir> [rc commit, default HEAD]
# 1. B-3 tool: a schema v5 database written by the M7D code itself (then checkpointed into one clean file).
# 2. mkpkg.sh for the RC: the plain package; if the RC's gateway does not route the merchant console, also a
#    REHEARSAL-ONLY package with that one nginx line laid over the RC export (marked; never to be published).
# 3. Scenarios: every stage, the optional key stage, rollbacks, and refusal cases. One line per run.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(git -C "$HERE" rev-parse --show-toplevel)"
S="$1"; RC="${2:-HEAD}"
: "${RH_PY:?}" "${RH_NODE_MODULES:?}"
[ ! -e "$S" ] || { echo "$S exists" >&2; exit 2; }
mkdir -p "$S"
export RH="$S/rh" RH_PY RH_NODE_MODULES RH_BUILD_CACHE="$S/build-cache"
SQL() { python3 -I -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute(sys.argv[2]); c.commit()" "$RH/root/state/live-testnet.db" "$1"; }
fresh() {
  bash "$HERE/teardown.sh" "$RH" >/dev/null 2>&1
  bash "$HERE/setup.sh" "$S/${1:-pkg}" "$S/model" "$S/v5.db" "$RH" > "$S/setup.log" 2>&1 \
    || { echo "  setup failed:"; tail -n 5 "$S/setup.log"; exit 1; }
}
N=0
run() {  # run <deploy.sh args...>   (env RH_DROP_TOOL / RH_FAIL_MATCH pass through)
  N=$((N + 1)); local log="$S/run-$(printf %03d $N).log"
  "$HERE/run.sh" "$@" > "$log" 2>&1; local rc=$?
  echo "  deploy.sh $* -> exit $rc :: $(grep -E '^(STOP|STAGE|ROLLED|M13 DEPLOYMENT|PASS seller-1|LOSS|MERCHANTS|WARNING|REHEARSAL)' "$log" | tail -n 1 | cut -c1-200)   [$(basename "$log")]"
}

echo "== build: M7D-written v5 database (B-3 tool) and packages for $(git -C "$REPO" rev-parse --short "$RC")"
"$RH_PY" "$REPO/backend/tools/m7d_migration_rehearsal.py" --keep "$S/b3" | tail -n 1
python3 - "$S/b3/state/live-testnet.db.v5-backup" "$S/v5.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close()
PY
bash "$REPO/deploy/m13/mkpkg.sh" "$RC" "$S/pkg" --model "$S/model" | tail -n 1
if git -C "$REPO" show "$RC:deploy/m6c/nginx.conf" | grep -qF '|merchant|session)(/|$)'; then
  GOOD=pkg
else
  echo "   the RC gateway does not route /merchant and /session: also building a REHEARSAL-ONLY package with that line fixed"
  mkdir -p "$S/overlay/deploy/m6c"
  git -C "$REPO" show "$RC:deploy/m6c/nginx.conf" | python3 -c 'import sys; s=sys.stdin.read(); a="^/(health|pair|seller|orders|pay|telegram)(/|$)"; assert s.count(a)==1; sys.stdout.write(s.replace(a, "^/(health|pair|seller|orders|pay|telegram|merchant|session)(/|$)"))' > "$S/overlay/deploy/m6c/nginx.conf"
  bash "$REPO/deploy/m13/mkpkg.sh" "$RC" "$S/pkg-gateway-fix" --overlay "$S/overlay" 2>/dev/null | tail -n 1
  GOOD=pkg-gateway-fix
fi

echo "== A. the RC package as published (gateway routes as in the RC)"
fresh pkg; run 1; run 2
echo "== B. all stages, the optional key stage, status, then rollback ($GOOD)"
fresh "$GOOD"
for st in 1 2 3 4 5 6; do run "$st"; done
WK="$(ls -d "$RH"/root/backups/m13-*)"
python3 -c 'import json,sys; print("   webhook-info keys (real code):", sorted(json.load(open(sys.argv[1]))))' "$WK/webhook-pre.json"
echo "   RC serve startup table (real code): $(grep -E '^(MERCHANT READINESS|1	)' "$WK/backend-start.log" | tr '\t' ' ' | tr '\n' '|')"
run key
run key --issue-seller-1-console-key
run key --issue-seller-1-console-key
run status
run rollback
run status
echo "== C. rollback right after the migration (stages 1-3)"
fresh "$GOOD"; run 1; run 2; run 3; run rollback
echo "== D. stage 3 stops after the migration (injected backup-check failure), then rollback"
fresh "$GOOD"; run 1; run 2; RH_FAIL_MATCH=backup-check run 3
python3 -I -c "import sqlite3,sys; print('   live file now schema v%d; M7D container stopped; source not swapped' % sqlite3.connect('file:'+sys.argv[1]+'?mode=ro&immutable=1', uri=True).execute('pragma user_version').fetchone()[0])" "$RH/root/state/live-testnet.db"
run rollback
echo "== E. rollback that would lose live data recorded after the backup"
fresh "$GOOD"; run 1; run 2; run 3; run 4
SQL "INSERT INTO customers (telegram_id, username, chat_id, first_seen_at) VALUES (909, 'latecomer', 909, '2026-11-28T12:00:00Z')"
run rollback
run rollback --accept-loss
echo "== F. refusals"
echo " F1 open order at preflight"; fresh "$GOOD"
SQL "INSERT INTO orders (code, draft_id, seller_id, customer_id, customer_username, amount_nano, status, created_at, expires_at, telegram_chat_id, telegram_sync_pending) VALUES ('TILL-23456789ABCD', 'm13-open-order', 1, 1001, 'alex', 100000000, 'pending', '2026-11-28T10:00:00Z', '2099-01-01T00:00:00Z', 1001, 0)"
run 1
echo " F2 Telegram receipt update pending at preflight"; fresh "$GOOD"
SQL "UPDATE orders SET telegram_sync_pending = 1 WHERE code = (SELECT min(code) FROM orders)"; run 1
echo " F3 a required tool is missing (cmp)"; fresh "$GOOD"
RH_DROP_TOOL=cmp run 1
test ! -e "$RH/root/backups/m13-"* && echo "   no work folder created; nothing changed"
echo " F4 partial work folder from an earlier stopped attempt"; fresh "$GOOD"
W="$(ls -d "$RH/root/backups" )/m13-$(cut -c1-7 "$S/$GOOD/TARGET_SHA")"; install -d -m 0700 "$W"; echo till6c-web:9ba6bda > "$W/prev-web-image.txt"
run 1
mv "$W" "$W.failed-rehearsal"; run 1
echo " F5 running source export is not M7D 9ba6bda"; fresh "$GOOD"
echo fe29b70f61c47171643b37eafb54f52ee4ff283e > "$RH/root/source/RUNTIME_BASE_SHA"; run 1
echo " F6 TARGET_SHA does not match the bundle (manifest regenerated, so only the SHA check can catch it)"; fresh "$GOOD"
(cd "$RH/staging" && echo 0123456789abcdef0123456789abcdef01234567 > TARGET_SHA && sed -i '/TARGET_SHA/d' SHA256SUMS && sha256sum TARGET_SHA >> SHA256SUMS)
run 1
echo " F7 package file altered"; fresh "$GOOD"
echo '# tampered' >> "$RH/staging/deploy.sh"; run 1
echo " F8 stage run out of order"; fresh "$GOOD"; run 3
echo " F9 ledger row changed after the stage-3 baseline"; fresh "$GOOD"; run 1; run 2; run 3
SQL "UPDATE customers SET username = 'tampered' WHERE telegram_id = 1001"; run 4
echo " F11 registered webhook URL is not <origin>/telegram/webhook"; fresh "$GOOD"
RH_WEBHOOK_URL=https://old-tunnel.trycloudflare.com/telegram/webhook run 1
echo " F12 Telegram reports a webhook delivery error"; fresh "$GOOD"
RH_WEBHOOK_ERROR="Wrong response from the webhook: 502 Bad Gateway" run 1
echo " F13 webhook URL changed between stage 3 and stage 4"; fresh "$GOOD"; run 1; run 2; run 3
RH_WEBHOOK_URL=https://old-tunnel.trycloudflare.com/telegram/webhook run 4
echo " F14 webhook secret file has the wrong mode"; fresh "$GOOD"
chmod 0644 "$RH/root/secrets/telegram-webhook.secret"; run 1
echo " F10 five-merchant limit warning (status on a stand-in file with 6 sellers)"; fresh "$GOOD"
for i in 2 3 4 5 6; do SQL "INSERT INTO sellers (id, display_name, network, wallet_address, created_at) VALUES ($i, 'Extra $i', 'testnet', '0:$(printf '%064d' $i)', '2026-11-28T00:00:00Z')"; done
run status
bash "$HERE/teardown.sh" "$RH" >/dev/null 2>&1
echo "== done; logs in $S"
