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
import os, signal, sys, time
root = os.path.realpath(sys.argv[1]) + os.sep
def ours():
    out = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd").replace(" (deleted)", "")
        except OSError:
            continue
        if (cwd + os.sep).startswith(root) and int(pid) != os.getpid():
            out.append(int(pid))
    return out
for sig in (signal.SIGTERM, signal.SIGKILL):  # a mock backend may linger in graceful shutdown: escalate
    for pid in ours():
        try: os.kill(pid, sig)
        except OSError: pass
    for _ in range(30):
        if not ours():
            break
        time.sleep(0.1)
PY
sleep 1; echo teardown done
