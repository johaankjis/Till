"""Authenticated, read-only probe of the running Till backend. Runs INSIDE the backend image it probes.

  python -c "$(cat till_m13_probe.py)" --db /var/lib/till/live-testnet.db --api http://127.0.0.1:18681 \
      --origin <public origin> --release m7d|rc [--expect-mode testnet-demo] \
      [--audit-code TILL-...] [--expect-reconciliation allocation_correction]

It issues one one-use pairing code for merchant 1 in-process (never printed), exchanges it on the loopback
API, and reads /seller/readiness and /seller/today. Over /ws it reads only: the snapshot, list_orders and
get_order. It never sends prepare_charge, confirm, cancel, discard_draft, voice or assistant frames.
At the end it removes its own access: on the release candidate it logs out exactly its own session
(other merchants' and other devices' sessions are untouched); on M7D, which has no logout route, every
seller-1 session is revoked as the M7D package did (pair the simulator again afterwards).
No token, code, key or address is printed. Prints one JSON summary line, then PASS or FAIL.
"""
import argparse
import asyncio
import json
import sys

import httpx
import websockets

from app.auth import Auth
from app.orders import OrderEngine

M7C = ["prepare_params", "customers", "list_orders", "get_order"]
READ_ONLY = {"request_snapshot", "list_orders", "get_order"}

p = argparse.ArgumentParser()
p.add_argument("--db", required=True)
p.add_argument("--api", required=True)
p.add_argument("--origin", required=True)
p.add_argument("--release", choices=("m7d", "rc"), required=True)
p.add_argument("--expect-mode", default="testnet-demo")
p.add_argument("--audit-code")
p.add_argument("--expect-reconciliation")
a = p.parse_args()
fail, out = [], {}

if a.release == "rc":
    from app.main import CAPABILITIES
    EXPECTED = list(CAPABILITIES)
    if not set(M7C) <= set(EXPECTED) or "merchants" not in EXPECTED:
        fail.append(f"release candidate capabilities lack the M7C/M12 set: {EXPECTED}")
else:
    EXPECTED = M7C


async def ws_read(token):
    url = a.api.replace("http", "ws", 1) + "/ws"
    async with websockets.connect(url, additional_headers={"Origin": a.origin}, open_timeout=10) as ws:
        async def send(frame):
            assert frame["type"] in READ_ONLY or frame["type"] == "authenticate"
            await ws.send(json.dumps(frame))

        async def recv(kind):
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 10))
                if msg.get("type") in (kind, "error"):
                    return msg

        await send({"type": "authenticate", "token": token})
        snap = await recv("snapshot")
        caps = snap.get("capabilities")
        out["capabilities"] = caps
        out["snapshot_watcher"] = (snap.get("watcher") or {}).get("status")
        customers = snap.get("customers")
        out["customers"] = None if customers is None else len(customers)
        if caps != EXPECTED:
            fail.append(f"capabilities {caps}")
        if not isinstance(customers, list) or not customers:
            fail.append("no customers in the snapshot")
        elif any(set(c) != {"customer_id", "username"} for c in customers):
            fail.append("customer entries carry unexpected fields")
        await send({"type": "list_orders", "limit": 10})
        page = await recv("orders_page")
        if page.get("type") != "orders_page":
            fail.append(f"list_orders: {page}")
        else:
            out["history_page"] = len(page["orders"])
            out["history_more"] = page["next_before"] is not None
            ids = {"telegram_chat_id", "telegram_message_id", "telegram_id", "chat_id"}
            if any(ids & set(o) for o in page["orders"]):
                fail.append("history exposes Telegram identifiers")
        if a.audit_code:
            await send({"type": "get_order", "code": a.audit_code})
            d = await recv("order_detail")
            kind = (d.get("reconciliation") or {}).get("kind") if d.get("type") == "order_detail" else d
            out["audit"] = [a.audit_code, kind]
            if a.expect_reconciliation and kind != a.expect_reconciliation:
                fail.append(f"{a.audit_code} reconciliation {kind}")


def main():
    with OrderEngine(a.db) as engine:
        code = Auth(engine).issue_pairing_code()
    token = None
    try:
        with httpx.Client(base_url=a.api, timeout=15) as http:
            token = http.post("/pair", json={"pairing_code": code}).raise_for_status().json()["session_token"]
            h = {"Authorization": "Bearer " + token}
            r = http.get("/seller/readiness", headers=h).raise_for_status().json()
            t = http.get("/seller/today", headers=h).raise_for_status().json()
        w = r["providers"]["watcher"]
        out.update(release=a.release, mode=r["mode"], simulation=r["simulation"], watcher=w.get("status"),
                   telegram=r["providers"].get("telegram", {}).get("configured"), today=t)
        if r["mode"] != a.expect_mode:
            fail.append(f"mode {r['mode']}")
        if a.expect_mode == "testnet-demo" and (r["simulation"] is not False or out["telegram"] is not True):
            fail.append("not the live testnet runtime with Telegram configured")
        if w.get("status") != "healthy":
            fail.append(f"watcher {w}")
        asyncio.run(ws_read(token))
    finally:
        if a.release == "rc" and token is not None:
            with httpx.Client(base_url=a.api, timeout=15) as http:
                gone = http.post("/session/logout", headers={"Authorization": "Bearer " + token}, json={}).status_code
            out["session"] = "logged out" if gone == 200 else f"logout HTTP {gone}"
            if gone != 200:
                fail.append(f"logout HTTP {gone}")
        else:
            with OrderEngine(a.db) as engine:
                Auth(engine).revoke_all()
            out["session"] = "seller-1 sessions revoked"
        token = None
    print(json.dumps(out, sort_keys=True))
    if fail:
        print("RESULT: FAIL - " + "; ".join(fail))
        return 1
    print("RESULT: PASS (" + out["session"] + ")")
    return 0


sys.exit(main())
