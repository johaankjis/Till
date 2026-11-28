#!/usr/bin/env bash
# Stop every rehearsal process by its recorded PID (never by pattern), and the shim's containers.
RH="${1:?rehearsal dir}"
for f in tunnel.pid other-cloudflared.pid hermes.pid; do [ -f "$RH/$f" ] && kill "$(cat "$RH/$f")" 2>/dev/null; done
[ -f "$RH/shim/state.json" ] && python3 - "$RH/shim/state.json" <<'PY'
import json, os, signal, sys
for c in json.load(open(sys.argv[1]))["containers"].values():
    if c.get("pid"):
        try: os.killpg(c["pid"], signal.SIGTERM)
        except OSError:
            try: os.kill(c["pid"], signal.SIGTERM)
            except OSError: pass
PY
sleep 1; echo teardown done
