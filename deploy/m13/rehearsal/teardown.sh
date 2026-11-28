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
# Any other process of THIS rehearsal (working directory inside the rehearsal folder), by PID: never by name.
python3 - "$RH" <<'PY'
import os, signal, sys
root = os.path.realpath(sys.argv[1]) + os.sep
for pid in filter(str.isdigit, os.listdir("/proc")):
    try:
        cwd = os.readlink(f"/proc/{pid}/cwd").replace(" (deleted)", "")
    except OSError:
        continue
    if (cwd + os.sep).startswith(root) and int(pid) != os.getpid():
        try: os.kill(int(pid), signal.SIGTERM)
        except OSError: pass
PY
sleep 1; echo teardown done
