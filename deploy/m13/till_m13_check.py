"""Read-only ledger gates for the M13 deployment (M7D schema v5 -> release candidate schema v7).
Standard library only; runs on the host (python3 -I) or inside a Till backend image.

  python3 -I till_m13_check.py facts     <sqlite-uri>
  python3 -I till_m13_check.py preflight <sqlite-uri> <expected schema version: 5|7>
  python3 -I till_m13_check.py compare   <sqlite-uri> <baseline JSON text>
  python3 -I till_m13_check.py migrated  <sqlite-uri> <v5 baseline JSON text>
  python3 -I till_m13_check.py merchants <sqlite-uri>

The URI must be read-only (mode=ro, plus immutable=1 when the backend is stopped).
`facts` prints one JSON line. The gates print a summary, then `RESULT: PASS` or `RESULT: FAIL - <reasons>`
(exit 1). `merchants` prints the merchant count and a WARNING line above the five-merchant limit.

What is compared: the exact schema (tables, indexes, triggers), seller 1's provisioning boundary, every
merchant's checkpoint, and a SHA-256 digest of every row of every table except the two session tables
(pairing_codes, sessions), which the verification itself uses. While no checkpoint has moved, every digest
must be identical. If the watcher verified more history, append-only tables may only have grown at the end
(the baseline rows are a prefix, byte for byte); orders, corrections, approvals, delayed confirmations,
merchants, credentials, the provisioning audit, the boundary and the schema must still be identical.

`migrated` proves the v5 -> v7 migration rewrote nothing: every v5 table keeps every row byte for byte
(till_schema_meta may only gain rows), exactly the v7 tables were added, every merchant got one profile,
no credential and no audit record exist yet, and seller 1's boundary and checkpoint are unchanged.
"""
import hashlib
import json
import sqlite3
import sys

BOUNDARY = "6c331a8f1965d1d0675663302ed84b49f211cbfd89f07799fea5c0cb03b85930"
BOUNDARY_HEAD_LT = "112006266000003"
MERCHANT_LIMIT = 5  # docs/90 §2: at most five merchants per process at the 5 s poll interval
VOLATILE = {"pairing_codes", "sessions"}
# Tables the watcher (or a customer pressing Start in Telegram) may append to.
GROWABLE = {"payments", "history_assessments", "history_batches", "history_dispositions", "history_evidence",
            "history_window_observations", "watcher_checkpoints", "customers", "seller_customers"}
V7_TABLES = {"merchant_profiles", "merchant_credentials", "merchant_schema_origin", "provisioning_audit",
             "provisioning_audit_schema_origin"}


def open_ro(uri):
    if "mode=ro" not in uri:
        sys.exit("refusing a URI that is not read-only")
    conn = sqlite3.connect(uri, uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def row_digests(conn, table):
    cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
    order = "rowid"
    try:
        conn.execute(f'SELECT rowid FROM "{table}" LIMIT 1')
    except sqlite3.OperationalError:  # WITHOUT ROWID table
        order = ", ".join(f'"{c}"' for c in cols)
    out = []
    for row in conn.execute(f'SELECT {", ".join(chr(34) + c + chr(34) for c in cols)} FROM "{table}" ORDER BY {order}'):
        out.append(hashlib.sha256(json.dumps(list(row), default=repr).encode()).hexdigest())
    return out


def chain(digests):
    h = hashlib.sha256()
    for d in digests:
        h.update(d.encode())
    return h.hexdigest()


def facts(uri):
    conn = open_ro(uri)
    one = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    schema = sorted(tuple(r) for r in conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master"))
    tables = sorted(r[1] for r in schema if r[0] == "table" and not r[1].startswith("sqlite_"))
    t = {}
    for name in tables:
        if name in VOLATILE:
            continue
        d = row_digests(conn, name)
        t[name] = {"rows": len(d), "digest": chain(d), "prefix": d}
    paid = conn.execute("SELECT count(*), COALESCE(sum(amount_nano), 0) FROM orders WHERE status = 'paid'").fetchone()
    f = {
        "user_version": one("PRAGMA user_version"),
        "quick_check": one("PRAGMA quick_check"),
        "schema_digest": hashlib.sha256(json.dumps(schema).encode()).hexdigest(),
        "triggers": sum(1 for r in schema if r[0] == "trigger"),
        "boundary": [list(r) for r in conn.execute(
            "SELECT boundary_digest, head_tx_lt FROM provisioning_boundary WHERE seller_id = 1")],
        "checkpoint": [list(r) for r in conn.execute(
            "SELECT seller_id, tx_lt, tx_hash FROM watcher_checkpoints ORDER BY seller_id")],
        "merchants": one("SELECT count(*) FROM sellers"),
        "active_orders": [r[0] for r in conn.execute(
            "SELECT code FROM orders WHERE status IN ('pending', 'underpaid') ORDER BY code")],
        "telegram_pending": one("SELECT count(*) FROM orders WHERE telegram_sync_pending != 0"),
        "paid_orders": [paid[0], str(paid[1])],
        "tables": t,
    }
    conn.close()
    return f


def summary(f):
    s = {k: v for k, v in f.items() if k != "tables"}
    s["rows"] = {k: v["rows"] for k, v in f["tables"].items()}
    return s


def base_gates(f, fail, version):
    if f["user_version"] != version or f["quick_check"] != "ok":
        fail.append(f"not a healthy schema v{version} file (v{f['user_version']}, {f['quick_check']})")
    if f["boundary"] != [[BOUNDARY, BOUNDARY_HEAD_LT]]:
        fail.append("seller 1 provisioning boundary differs")
    cp = {row[0]: row for row in f["checkpoint"]}
    if 1 not in cp or cp[1][1] is None or int(cp[1][1]) < int(BOUNDARY_HEAD_LT):
        fail.append("seller 1 checkpoint missing or behind the boundary")


def lt(value):
    return -1 if value is None else int(value)


def compare(f, b, fail):
    if f["schema_digest"] != b["schema_digest"]:
        fail.append("schema (tables, indexes or triggers) changed")
    if f["boundary"] != b["boundary"]:
        fail.append("boundary changed since the baseline")
    now_cp = {r[0]: r for r in f["checkpoint"]}
    base_cp = {r[0]: r for r in b["checkpoint"]}
    if set(now_cp) != set(base_cp):
        fail.append("set of checkpoints changed")
        return False
    moved = False
    for sid, row in base_cp.items():
        if lt(now_cp[sid][1]) < lt(row[1]):
            fail.append(f"merchant {sid} checkpoint moved backwards")
        moved = moved or lt(now_cp[sid][1]) > lt(row[1])
    if set(f["tables"]) != set(b["tables"]):
        fail.append("set of tables changed")
        return moved
    for name, bt in b["tables"].items():
        ft = f["tables"][name]
        if ft["digest"] == bt["digest"]:
            continue
        if moved and name in GROWABLE and ft["rows"] >= bt["rows"] and ft["prefix"][:bt["rows"]] == bt["prefix"]:
            continue  # append-only growth after verified history; the baseline rows are unchanged
        if name == "watcher_checkpoints" and moved and ft["rows"] == bt["rows"]:
            continue  # the checkpoint rows themselves move forward
        fail.append(f"{name} changed ({bt['rows']} -> {ft['rows']} rows)")
    return moved


def migrated(f, b, fail):
    if b["user_version"] != 5:
        fail.append("the baseline is not the schema v5 file")
    for name, bt in b["tables"].items():
        ft = f["tables"].get(name)
        if ft is None:
            fail.append(f"{name} disappeared")
        elif name == "till_schema_meta":
            if not set(bt["prefix"]) <= set(ft["prefix"]):
                fail.append("till_schema_meta lost or rewrote a row")
        elif ft["prefix"] != bt["prefix"]:
            fail.append(f"{name} rows changed ({bt['rows']} -> {ft['rows']})")
    added = set(f["tables"]) - set(b["tables"])
    if added != V7_TABLES:
        fail.append(f"unexpected added tables: {sorted(added ^ V7_TABLES)}")
    else:
        if f["tables"]["merchant_profiles"]["rows"] != f["merchants"]:
            fail.append("not exactly one merchant profile per merchant")
        if f["tables"]["merchant_credentials"]["rows"] or f["tables"]["provisioning_audit"]["rows"]:
            fail.append("a credential or provisioning audit record exists before merchant-key")
    if f["boundary"] != b["boundary"] or f["checkpoint"] != b["checkpoint"]:
        fail.append("boundary or checkpoint changed")


def merchant_line(f):
    n = f["merchants"]
    line = f"MERCHANTS: {n} provisioned (limit {MERCHANT_LIMIT} per process, docs/90 §2)"
    if n > MERCHANT_LIMIT:
        line += f"\nWARNING: {n} merchants exceed the five-merchant-per-process limit; healthy merchants can go stale"
    return line


def main():
    cmd, uri = sys.argv[1], sys.argv[2]
    f = facts(uri)
    if cmd == "facts":
        print(json.dumps(f, sort_keys=True))
        return 0
    if cmd == "merchants":
        print(merchant_line(f))
        return 0
    fail = []
    moved = False
    if cmd == "preflight":
        base_gates(f, fail, int(sys.argv[3]))
        if f["active_orders"]:
            fail.append(f"open orders present: {f['active_orders']}")
        if f["telegram_pending"]:
            fail.append(f"{f['telegram_pending']} Telegram update(s) still pending")
    elif cmd == "compare":
        b = json.loads(sys.argv[3])
        base_gates(f, fail, b["user_version"])
        moved = compare(f, b, fail)
    elif cmd == "migrated":
        base_gates(f, fail, 7)
        migrated(f, json.loads(sys.argv[3]), fail)
    else:
        sys.exit("usage: facts|preflight|compare|migrated|merchants <uri> [version|baseline]")
    print(json.dumps(summary(f), sort_keys=True))
    print(merchant_line(f))
    if fail:
        print("RESULT: FAIL - " + "; ".join(fail))
        return 1
    print("RESULT: PASS" + (" (checkpoint advanced; baseline rows preserved)" if moved else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
