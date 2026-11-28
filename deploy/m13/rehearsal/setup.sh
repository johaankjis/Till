#!/usr/bin/env bash
# Rehearsal setup: a stand-in /DATA/AppData/till-demo modelled on the live M7D (9ba6bda) deployment.
# Usage: setup.sh <package dir> <running-export model dir> <schema v5 database written by M7D code> <rehearsal dir>
# Environment: RH_PY (a Python with the backend requirements), RH_NODE_MODULES (g2-app node_modules).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PKG="$1"; MODEL="$2"; V5DB="$3"; RH="$4"
: "${RH_PY:?}" "${RH_NODE_MODULES:?}"
export RH RH_PY RH_NODE_MODULES TILL_REHEARSAL=1 TILL_REHEARSAL_ROOT="$RH/root" PATH="$HERE/bin:$PATH"
ORIGIN=https://rehearsal-m13.trycloudflare.com
OLD_SHA=9ba6bdabd4da5c1ee0633b92f6061b544b7fa349

bash "$HERE/teardown.sh" "$RH" >/dev/null 2>&1 || true
rm -rf "$RH/root" "$RH/shim" "$RH/mock" "$RH/staging"
mkdir -p "$RH/root"/{config,secrets,state,logs,backups} "$RH/mock" "$RH/staging"
chmod 0700 "$RH/root/secrets"
cp -R "$MODEL" "$RH/root/source"
test "$(cat "$RH/root/source/RUNTIME_BASE_SHA")" = "$OLD_SHA"

echo "$ORIGIN" > "$RH/root/config/public-origin.txt"
printf 'python@sha256:rehearsal\nnode@sha256:rehearsal\nnginx@sha256:rehearsal\n' > "$RH/root/config/base-image-digests.txt"
python3 - "$RH/root/config/testnet-public.json" "$ORIGIN" <<'PY'
import json, sys
json.dump({"TILL_MODE": "testnet-demo", "TON_NETWORK": "testnet", "DATABASE_PATH": "/var/lib/till/live-testnet.db",
           "PUBLIC_BASE_URL": sys.argv[2], "ALLOWED_ORIGINS": sys.argv[2],
           "TILL_RECEIVER_ADDRESS": "0QB9Bal8vIZizxxqqoB1FZlHlFYuOdBww0VHpTqMT54Y8axv", "TILL_RECEIVER_OWNED": "true",
           "TILL_POLL_INTERVAL": "2.0"}, open(sys.argv[1], "w"), indent=2)
PY
echo '{}' > "$RH/root/config/cloudflared.yml"
# Dummy values in the REAL formats the code checks (non-empty token; 32-256 URL-safe webhook secret).
echo 000000000:REHEARSAL-dummy-token-not-real > "$RH/root/secrets/telegram.token"
echo rehearsal_dummy_webhook_secret_not_real_0001 > "$RH/root/secrets/telegram-webhook.secret"
chmod 0600 "$RH/root/secrets"/*
install -m 0600 "$V5DB" "$RH/root/state/live-testnet.db"

# The Till tunnel, an unrelated cloudflared and an unrelated container's process, as named processes.
(cd "$RH" && setsid bash -c 'echo $$ > tunnel.pid; exec -a cloudflared python3 '"$HERE"'/tunnel.py --metrics 127.0.0.1:18682' >/dev/null 2>&1 &) >/dev/null 2>&1
(cd "$RH" && setsid bash -c 'echo $$ > other-cloudflared.pid; exec -a cloudflared sleep 100000' >/dev/null 2>&1 &) >/dev/null 2>&1
(cd "$RH" && setsid bash -c 'echo $$ > hermes.pid; exec sleep 100000' >/dev/null 2>&1 &) >/dev/null 2>&1
sleep 1

# The running M7D images and containers.
(cd "$RH/root/source" && docker build --label org.opencontainers.image.revision=$OLD_SHA \
   --build-arg PYTHON_BASE=x -f deploy/m6c/Dockerfile.backend -t till6c-backend:9ba6bda . >/dev/null)
(cd "$RH/root/source" && docker build --label org.opencontainers.image.revision=$OLD_SHA --build-arg TILL_PUBLIC_ORIGIN="$ORIGIN" \
   -f deploy/m6c/Dockerfile.web -t till6c-web:9ba6bda . >/dev/null)
OSRC="$RH/shim/images/till6c-backend_9ba6bda/backend"
MOCK="$RH/mock/till6c-backend_9ba6bda.db"
(cd "$OSRC" && env -i HOME="$HOME" PATH="$PATH" PYTHONPATH="$OSRC" TILL_MODE=mock TON_NETWORK=testnet \
  DATABASE_PATH="$MOCK" "$RH_PY" -m app.cli provision --database "$MOCK" >/dev/null)
# Same flags as deploy.sh start_backend, so M7D's own serve validates the rehearsal config, secrets and database.
docker run -d --name till6c-backend --init --network host --read-only --label com.till.demo=m6c --restart no \
  --stop-timeout 70 --cap-drop ALL --security-opt no-new-privileges --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
  --mount "type=bind,src=$RH/root/state,dst=/var/lib/till" \
  --mount "type=bind,src=$RH/root/config,dst=/run/till-config,readonly" \
  --mount "type=bind,src=$RH/root/secrets,dst=/run/till-secrets,readonly" \
  till6c-backend:9ba6bda serve --config /run/till-config/testnet-public.json \
  --authorize-live-services --telegram-token-file /run/till-secrets/telegram.token \
  --webhook-secret-file /run/till-secrets/telegram-webhook.secret --port 18681 >/dev/null
grep -q 'BLOCKED' "$(ls "$RH"/shim/till6c-backend-*.log)" && { cat "$RH"/shim/till6c-backend-*.log; exit 1; }
docker run -d --name till6c-web --network host --label com.till.demo=m6c --restart no till6c-web:9ba6bda >/dev/null
python3 - "$RH/shim/state.json" "$(cat "$RH/hermes.pid")" <<'PY'
import json, sys
s = json.load(open(sys.argv[1]))
s["containers"]["hermes-agent"] = {"id": "a1b2c3d4e5f6", "image": "hermes:latest", "labels": {}, "restart": "always",
                                   "pid": int(sys.argv[2]), "log": "/dev/null"}
json.dump(s, open(sys.argv[1], "w"), indent=1)
PY
for i in $(seq 1 30); do curl -fsS -o /dev/null http://127.0.0.1:18681/health && break; sleep 0.5; done

# One paid mock order through the M7D backend's legacy path (the probe reads it back as its audit order).
CODE="$(cd "$OSRC" && env -i HOME="$HOME" PATH="$PATH" PYTHONPATH="$OSRC" TILL_MODE=mock TON_NETWORK=testnet \
  DATABASE_PATH="$MOCK" "$RH_PY" -m app.cli pair --database "$MOCK" | tail -n 1 | sed 's/.* //')"
AUDIT="$(REH_PAIR_CODE="$CODE" "$RH_PY" - "$ORIGIN" <<'PY'
import asyncio, json, os, re, sys, httpx, websockets
code = os.environ["REH_PAIR_CODE"].strip()
tok = httpx.post("http://127.0.0.1:18681/pair", json={"pairing_code": code}).json()["session_token"]
async def go():
    async with websockets.connect("ws://127.0.0.1:18681/ws", additional_headers={"Origin": sys.argv[1]}) as ws:
        await ws.send(json.dumps({"type": "authenticate", "token": tok}))
        await ws.send(json.dumps({"type": "prepare_charge"}))
        while True:
            m = json.loads(await ws.recv())
            if m["type"] == "confirm":
                await ws.send(json.dumps({"type": "confirm", "draft_id": m["draft_id"]}))
            if m["type"] == "snapshot":
                hit = re.search(r'"(TILL-[A-Z0-9]+)"', json.dumps(m))
                if hit:
                    return hit.group(1)
order = asyncio.run(asyncio.wait_for(go(), 30))
httpx.post("http://127.0.0.1:18681/demo/transactions", headers={"Authorization": "Bearer " + tok},
           json={"code": order, "amount_nano": "500000000"}).raise_for_status()
print(order)
PY
)"
echo "$AUDIT" > "$RH/audit-code.txt"

# Staging copy of the package. Only change: the checker's boundary constant, set to the rehearsal file's boundary.
cp "$PKG"/* "$RH/staging/"
REAL=6c331a8f1965d1d0675663302ed84b49f211cbfd89f07799fea5c0cb03b85930
RECON="$(python3 -I -c "import sqlite3,sys; print(sqlite3.connect('file:'+sys.argv[1]+'?mode=ro&immutable=1', uri=True).execute('select boundary_digest from provisioning_boundary where seller_id = 1').fetchone()[0])" "$RH/root/state/live-testnet.db")"
sed -i "s/$REAL/$RECON/" "$RH/staging/till_m13_check.py"
(cd "$RH/staging" && sed -i '/till_m13_check.py/d' SHA256SUMS && sha256sum till_m13_check.py >> SHA256SUMS)
echo "REHEARSAL READY: audit order $AUDIT; boundary constant swapped to the rehearsal file's ($RECON)"
