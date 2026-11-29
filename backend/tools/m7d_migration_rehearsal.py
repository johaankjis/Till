"""M13 B-3 (docs/91 §2.1): production-shaped v5 -> v7 migration rehearsal on a file written by M7D itself.

Run from ``backend/``::

    python tools/m7d_migration_rehearsal.py              # human-readable report, exit 0 on PASS
    python tools/m7d_migration_rehearsal.py --json       # the same facts as one JSON document
    python tools/m7d_migration_rehearsal.py --keep DIR   # keep the work files in a NEW directory DIR

What happens (offline; temporary files only; the repository is only read through ``git archive``):

1. The M7D release ``9ba6bda`` is exported with ``git archive`` (backend code, its tests' support modules
   and the genuine F1 fixture rows) into a temporary directory. That code, run from that directory, then:
   loads the durable Stage 2 v3 fixture (produced offline by the deployed d196617 code; the production
   lineage), migrates it to schema v5 with ITS OWN ``python -m app.cli migrate --backup-verified``, plans
   and approves the docs/43 late-allocation correction with ITS OWN ``app.correction_cli`` and applies it,
   then runs merchant activity through ITS OWN engine: a paid order, an after-paid payment, a partial
   payment with a top-up, an expired order with a late payment, a delayed (chain-time) confirmation, an
   unrelated payment without a comment, a cancelled order, Telegram receipts delivered through its mock
   transport, and one issued pairing code. Every payment is a SYNTHETIC post-checkpoint row committed
   through the verified-history path, which advances the checkpoint.
2. The v5 file is backed up with the SQLite backup API and the backup is verified (integrity, version 5,
   every row identical, M7D ledger digest).
3. The CURRENT code migrates it: ``python -m app.cli migrate --backup-verified`` (v5 -> v7).
4. Checks: identical ledger digests (M7D and current definitions), every pre-existing row identical (the
   schema-meta table may only gain rows), row counts, seller 1's readiness (``diagnose`` stderr table)
   is ``audited`` or ``legacy_unattested`` and never unverified, ``audit`` lists no record yet,
   ``backup-check`` against the verified backup, M7D refuses the v7 file (and leaves it unchanged), and
   the restored backup reopens in M7D with the same digest.

No network, Docker, credential, real host path or real database is used.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
M7D_SHA = "9ba6bdabd4da5c1ee0633b92f6061b544b7fa349"
EXPORT_PATHS = ("backend", "docs/references/f1-testnet-records-2026-11-25")
# The deployed receiver (seller 1): the public template address, never a key.
RECEIVER_USER_FRIENDLY = "0QB9Bal8vIZizxxqqoB1FZlHlFYuOdBww0VHpTqMT54Y8axv"
VOLATILE = ("pairing_codes", "sessions")

# --------------------------------------------------------------------------------------------------------
# Runs INSIDE the exported M7D tree (its code only). Written to a separate scripts directory.
M7D_POPULATE = r'''
import asyncio, json, sqlite3, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

from app import allocation_correction as ac, db, history
from app.auth import Auth
from app.contracts import Checkpoint
from app.orders import ManualClock, OrderEngine
from app.telegram import BotAdapter, MockTelegramTransport
from app.watcher import ToncenterClient
from boundary_support import synthetic_payment_after

M7D_BACKEND = Path.cwd()
path, work = Path(sys.argv[1]), Path(sys.argv[2])
FIX = M7D_BACKEND / "tests" / "fixtures" / "m43_late_allocation"
R2 = M7D_BACKEND / "tests" / "fixtures" / "m6d_r2_toncenter"
GRAM = 1_000_000_000
log = []

def run(*args):
    r = subprocess.run([sys.executable, *args], cwd=M7D_BACKEND, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"M7D command failed: {args[:3]}\n{r.stdout}\n{r.stderr}")
    return r.stdout

# 1. The durable Stage 2 v3 fixture (d196617 output), then M7D's own audited migration to v5.
conn = sqlite3.connect(path)
conn.executescript((FIX / "stage2_v3.sql").read_text(encoding="utf-8"))
conn.execute("PRAGMA user_version = 3")
conn.close()
out = run("-m", "app.cli", "migrate", "--backup-verified", "--database", str(path))
log.append(("m7d migrate v3->v5", out.strip().splitlines()[0][:160]))
assert out.startswith("Schema v5 ready"), out

# 2. docs/43 correction through M7D's own CLI (plan, approval) and engine (apply). SYNTHETIC approval.
plan_file, approval_file = work / "plan.json", work / "approval.json"
run("-m", "app.correction_cli", "plan", "--database", str(path), "--payment-id", "1", "--output", str(plan_file))
run("-m", "app.correction_cli", "approval", "--plan", str(plan_file), "--operator", "owner:m13-rehearsal",
    "--reason", "Synthetic M13 rehearsal approval (not the live case)", "--approved-at", "2026-11-26T09:00:00Z",
    "--deadline", "2026-11-27T09:00:00Z", "--output", str(approval_file))
record = json.loads(approval_file.read_text())
clock = ManualClock(datetime(2026, 11, 26, 10, 0, 0, tzinfo=timezone.utc))
transport = MockTelegramTransport()   # the customer's existing EXPIRED message, as delivered live
transport.messages[1000] = {"message_id": 1000, "chat": {"id": 1001}, "date": 0,
                            "text": "EXPIRED · 0.5 GRAM order", "reply_markup": None, "edits": 1, "mock": True}
transport._next_id = 2000
bot = BotAdapter(transport, "https://rehearsal.invalid")

with OrderEngine(path, clock=clock) as engine:
    engine.apply_allocation_correction(record, plan_digest=record["plan_digest"],
                                       approval_digest=ac.approval_digest(record))
    asyncio.run(bot.sync_pending(engine))
    log.append(("correction applied", record["order_code"]))

    previous = [history.strict_json_loads((R2 / "seller_asc_after_checkpoint.json").read_bytes())["transactions"][0]]

    def at(text):
        clock.set(db.parse_ts(text))

    def pay(amount, comment, chain_time):
        """Commit one SYNTHETIC post-checkpoint row through M7D's verified history path."""
        base = previous[0]
        row = synthetic_payment_after(base, lt=int(base["lt"]) + 1000, amount_nano=amount, comment=comment,
                                      now=int(db.parse_ts(chain_time).timestamp()))
        window = history.HistoryWindow(
            seller_id=1, expected=engine.get_checkpoint(1), head=Checkpoint(*history.row_identity(row)),
            rows=(row,), source=history.HistorySource(
                provider=ToncenterClient.history_provider, endpoint=ToncenterClient.history_endpoint,
                simulated=False, fetched_at=db.format_ts(engine.now())), anchor=base)
        result = engine.commit_verified_history_batch(window)
        assert result["status"] == "committed", result
        previous[0] = row
        asyncio.run(bot.sync_pending(engine))

    at("2026-11-27T10:00:00Z")
    engine.upsert_customer(1, 2002, 2002, "bea")
    a = engine.create_order(1, 1001, "alex", 3 * GRAM // 10, "m13-rehearsal-a")["code"]
    asyncio.run(bot.sync_pending(engine))
    at("2026-11-27T10:01:00Z"); pay(3 * GRAM // 10, a, "2026-11-27T10:00:50Z")             # paid
    at("2026-11-27T10:02:00Z"); pay(GRAM // 10, a, "2026-11-27T10:01:50Z")                 # after_paid
    at("2026-11-27T10:05:00Z")
    b = engine.create_order(1, 2002, "bea", GRAM, "m13-rehearsal-b")["code"]
    asyncio.run(bot.sync_pending(engine))
    at("2026-11-27T10:06:00Z"); pay(4 * GRAM // 10, b, "2026-11-27T10:05:50Z")             # underpaid
    at("2026-11-27T10:07:00Z"); pay(6 * GRAM // 10, b, "2026-11-27T10:06:50Z")             # top-up: paid
    at("2026-11-27T10:10:00Z")
    c = engine.create_order(1, 1001, "alex", 2 * GRAM // 10, "m13-rehearsal-c")["code"]
    asyncio.run(bot.sync_pending(engine))
    at("2026-11-27T10:25:00Z"); engine.expire_orders(1); asyncio.run(bot.sync_pending(engine))
    at("2026-11-27T10:26:00Z"); pay(2 * GRAM // 10, c, "2026-11-27T10:25:50Z")             # late
    at("2026-11-27T10:30:00Z")
    d = engine.create_order(1, 2002, "bea", GRAM // 4, "m13-rehearsal-d")["code"]
    asyncio.run(bot.sync_pending(engine))
    at("2026-11-27T10:41:00Z"); engine.expire_orders(1); asyncio.run(bot.sync_pending(engine))
    at("2026-11-27T10:45:00Z"); pay(GRAM // 4, d, "2026-11-27T10:38:00Z")                  # delayed confirmation
    at("2026-11-27T10:50:00Z"); pay(GRAM // 20, None, "2026-11-27T10:49:50Z")              # no comment
    at("2026-11-27T11:00:00Z")
    e = engine.create_order(1, 1001, "alex", GRAM // 2, "m13-rehearsal-e")["code"]
    asyncio.run(bot.sync_pending(engine))
    engine.cancel_order(1, e); asyncio.run(bot.sync_pending(engine))
    at("2026-11-27T11:05:00Z")
    Auth(engine).issue_pairing_code()

    status = {code: engine.get_order(code)["status"] for code in (record["order_code"], a, b, c, d, e)}
    classes = [p["classification"] for p in engine.list_payments(1)]
with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as ro:
    delayed = ro.execute("SELECT count(*) FROM delayed_confirmations").fetchone()[0]
    corrections = ro.execute("SELECT count(*) FROM allocation_corrections").fetchone()[0]
    pending = ro.execute("SELECT count(*) FROM orders WHERE telegram_sync_pending != 0").fetchone()[0]
    receipts = ro.execute("SELECT count(*) FROM orders WHERE telegram_message_id IS NOT NULL").fetchone()[0]
    version = ro.execute("PRAGMA user_version").fetchone()[0]
print(json.dumps({"log": log, "orders": status, "payments": classes, "delayed_confirmations": delayed,
                  "allocation_corrections": corrections, "telegram_pending": pending,
                  "telegram_receipts": receipts, "user_version": version,
                  "telegram_messages_sent": len(transport.messages)}))
'''

# Runs INSIDE the exported M7D tree: open a file with M7D's engine and print its ledger digest, or the refusal.
M7D_OPEN = r'''
import hashlib, json, sqlite3, sys
from app import db
from app.orders import OrderEngine
path = sys.argv[1]
before = hashlib.sha256(open(path, "rb").read()).hexdigest()
try:
    with OrderEngine(path) as engine:
        with engine.transaction() as conn:
            _, ledger, _ = db._ledger_digest(conn)
        result = {"opened": True, "ledger_digest": ledger, "orders": len(engine.snapshot(1).get("orders", []))}
except Exception as exc:  # the refusal is the expected outcome for a v7 file
    result = {"opened": False, "error": f"{type(exc).__name__}: {exc}"}
result["file_unchanged"] = hashlib.sha256(open(path, "rb").read()).hexdigest() == before
print(json.dumps(result))
'''

# Runs INSIDE the exported M7D tree on a raw read-only connection: M7D's ledger digest definition.
M7D_DIGEST = r'''
import sqlite3, sys
from app import db
conn = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
print(db._ledger_digest(conn)[1])
'''


class RehearsalFailed(AssertionError):
    pass


def check(condition: bool, message: str, report: list) -> None:
    report.append(("PASS" if condition else "FAIL", message))
    if not condition:
        raise RehearsalFailed(message)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export_m7d(sha: str, target: Path) -> None:
    """``git archive`` (read-only on the repository) of the M7D release into ``target``."""
    data = subprocess.run(["git", "-C", str(REPO), "archive", "--format=tar", sha, *EXPORT_PATHS],
                          check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        members = tar.getmembers()
        for m in members:  # our own repository's archive, but refuse anything unusual anyway
            if not (m.isfile() or m.isdir()) or m.name.startswith("/") or ".." in Path(m.name).parts:
                raise RehearsalFailed(f"unexpected archive member {m.name}")
        tar.extractall(target, members=members)


def table_rows(path: Path) -> dict:
    """Every row of every table (by rowid) as SHA-256 digests, plus the schema version."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        out = {}
        for name in names:
            cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{name}")')]
            rows = conn.execute(f'SELECT {", ".join(chr(34) + c + chr(34) for c in cols)} FROM "{name}" '
                                f'ORDER BY rowid').fetchall()
            out[name] = [hashlib.sha256(json.dumps(list(r), default=repr).encode()).hexdigest() for r in rows]
        return {"user_version": conn.execute("PRAGMA user_version").fetchone()[0],
                "integrity": conn.execute("PRAGMA integrity_check").fetchone()[0], "tables": out}
    finally:
        conn.close()


def sqlite_backup(source: Path, target: Path) -> None:
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def current_digest(path: Path) -> str:
    sys.path.insert(0, str(BACKEND))
    from app import db  # the CURRENT (release candidate) code
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return db._ledger_digest(conn)[1]
    finally:
        conn.close()


def rehearse(work: Path, sha: str = M7D_SHA) -> dict:
    report: list = []
    facts: dict = {"m7d_sha": sha}
    m7d_root, scripts, state = work / "m7d", work / "scripts", work / "state"
    for d in (m7d_root, scripts, state):
        d.mkdir(parents=True)
    export_m7d(sha, m7d_root)
    m7d_backend = m7d_root / "backend"
    check((m7d_backend / "app" / "db.py").is_file(), f"M7D {sha[:7]} exported with git archive (read-only)", report)
    for name, text in (("m7d_populate.py", M7D_POPULATE), ("m7d_open.py", M7D_OPEN), ("m7d_digest.py", M7D_DIGEST)):
        (scripts / name).write_text(text, encoding="utf-8")
    env_m7d = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(work),
               "PYTHONPATH": f"{m7d_backend}{os.pathsep}{m7d_backend / 'tests'}", "PYTHONDONTWRITEBYTECODE": "1"}
    env_now = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(work), "PYTHONDONTWRITEBYTECODE": "1",
               "TILL_APP_COMMIT": "m13-rehearsal"}

    def m7d(script, *args):
        r = subprocess.run([sys.executable, str(scripts / script), *map(str, args)], cwd=m7d_backend, env=env_m7d,
                           capture_output=True, text=True)
        if r.returncode:
            raise RehearsalFailed(f"M7D {script} failed:\n{r.stdout}\n{r.stderr}")
        return r.stdout.strip()

    def now(*args):
        return subprocess.run([sys.executable, *map(str, args)], cwd=BACKEND, env=env_now, capture_output=True,
                              text=True)

    live = state / "live-testnet.db"
    built = json.loads(m7d("m7d_populate.py", live, work).splitlines()[-1])
    facts["m7d_build"] = built
    check(built["user_version"] == 5, "M7D code wrote a schema v5 file (v3 fixture -> M7D migrate -> activity)", report)
    check(built["allocation_corrections"] == 1 and built["delayed_confirmations"] == 1,
          "it holds the docs/43 late-allocation correction and a delayed (chain-time) confirmation", report)
    want = {"allocated", "after_paid", "late", "invalid_comment"}
    check(want <= set(built["payments"]), f"payment classifications present: {sorted(set(built['payments']))}", report)
    check(set(built["orders"].values()) == {"paid", "expired", "cancelled"} and built["telegram_pending"] == 0
          and built["telegram_receipts"] >= 6,
          f"orders settled ({sorted(set(built['orders'].values()))}), {built['telegram_receipts']} Telegram "
          f"receipts delivered, none pending", report)

    # 2. Backup with the SQLite backup API while nothing has the file open; verify it.
    backup = state / "live-testnet.db.v5-backup"
    sqlite_backup(live, backup)
    v5 = table_rows(live)
    b5 = table_rows(backup)
    m7d_ledger = m7d("m7d_digest.py", live)
    facts["v5_ledger_digest_m7d"] = m7d_ledger
    facts["v5_row_counts"] = {k: len(v) for k, v in v5["tables"].items()}
    check(b5["integrity"] == "ok" and b5["user_version"] == 5 and b5["tables"] == v5["tables"]
          and m7d("m7d_digest.py", backup) == m7d_ledger,
          "verified backup: integrity ok, schema v5, every row identical, same M7D ledger digest", report)
    v5_current_digest = current_digest(live)
    check(v5_current_digest == m7d_ledger, "M7D and RC ledger digest definitions agree on the v5 file", report)

    # 3. RC migration v5 -> v7.
    refused = now("-m", "app.cli", "migrate", "--database", str(live))
    check(refused.returncode != 0 and "Refusing to migrate" in (refused.stderr + refused.stdout)
          and table_rows(live)["tables"] == v5["tables"], "RC migrate without --backup-verified refuses; file unchanged",
          report)
    mig = now("-m", "app.cli", "migrate", "--backup-verified", "--database", str(live))
    facts["migrate_stdout"] = mig.stdout
    facts["migrate_stderr"] = mig.stderr
    check(mig.returncode == 0 and mig.stdout.startswith("Schema v7 ready"), "RC migrate --backup-verified: Schema v7 ready",
          report)
    identical = [line for line in mig.stdout.splitlines() if line.endswith("(identical).")]
    check(len(identical) == 2, "both merchant-layer and provisioning-audit-layer digests reported (identical)", report)
    v7 = table_rows(live)
    check(v7["user_version"] == 7 and v7["integrity"] == "ok", "migrated file: schema v7, integrity ok", report)

    # 4. Ledger and rows.
    v7_digest = current_digest(live)
    m7d_def_v7 = m7d("m7d_digest.py", live)
    facts["v7_ledger_digest"] = v7_digest
    check(v7_digest == m7d_ledger and m7d_def_v7 == m7d_ledger,
          f"ledger digest identical across the migration ({m7d_ledger})", report)
    changed = []
    for name, rows in v5["tables"].items():
        after = v7["tables"].get(name)
        if name == "till_schema_meta":
            if after is None or not set(rows) <= set(after):
                changed.append(name)
        elif after != rows:
            changed.append(name)
    check(not changed, f"all {sum(len(r) for r in v5['tables'].values())} pre-existing rows in "
                       f"{len(v5['tables'])} tables identical after the migration (schema meta only gained rows)", report)
    new_tables = sorted(set(v7["tables"]) - set(v5["tables"]))
    facts["v7_new_tables"] = {t: len(v7["tables"][t]) for t in new_tables}
    facts["v7_row_counts"] = {k: len(v) for k, v in v7["tables"].items()}
    check(facts["v7_new_tables"].get("provisioning_audit") == 0 and facts["v7_new_tables"].get("merchant_profiles") == 1,
          f"new v7 tables: {facts['v7_new_tables']}", report)

    # 5. Readiness (stderr table) and audit, through the RC operator entry point with a public config.
    config = state / "testnet-public.json"
    config.write_text(json.dumps({"TILL_MODE": "testnet-demo", "TON_NETWORK": "testnet", "DATABASE_PATH": str(live),
                                  "PUBLIC_BASE_URL": "https://rehearsal.invalid",
                                  "ALLOWED_ORIGINS": "https://rehearsal.invalid",
                                  "TILL_RECEIVER_ADDRESS": RECEIVER_USER_FRIENDLY, "TILL_RECEIVER_OWNED": "true",
                                  "TILL_POLL_INTERVAL": "2.0"}), encoding="utf-8")
    before = sha256(live)
    diag = now("-m", "app.live", "diagnose", "--config", config)
    facts["diagnose_stderr"] = diag.stderr
    rows = [line.split("\t") for line in diag.stderr.splitlines() if line[:1].isdigit()]
    seller1 = next((r for r in rows if r[0] == "1"), None)
    check(diag.returncode == 0 and seller1 is not None and seller1[2] in ("audited", "legacy_unattested")
          and seller1[3] == "eligible" and seller1[4] == "present",
          f"readiness: seller 1 {seller1[2] if seller1 else None}, {seller1[3] if seller1 else None}, checkpoint "
          f"{seller1[4] if seller1 else None} (never unverified)", report)
    audit = now("-m", "app.live", "audit", "--config", config)
    facts["audit_stdout"] = audit.stdout
    check(audit.returncode == 0 and "(no provisioning audit records)" in audit.stdout,
          "audit: no record yet (the first is written by merchant-key)", report)
    check(sha256(live) == before, "diagnose and audit left the migrated file byte-identical", report)

    # 6. backup-check against the verified v5 backup.
    bc = now("-m", "app.live", "backup-check", "--config", config, "--backup", backup)
    facts["backup_check"] = {"exit": bc.returncode, "stdout": bc.stdout, "stderr": bc.stderr}
    try:
        bc_json = json.loads(bc.stdout)
    except ValueError:
        bc_json = {}
    diffs = bc_json.get("differences", {})
    added = set(new_tables) | {"till_schema_meta"}
    check(bc.returncode == 3 and bc_json.get("backup_verified") is True and bc_json.get("backup_schema_version") == 5
          and set(diffs) <= added and all(d["backup_only"] == 0 for d in diffs.values()),
          f"backup-check vs the v5 backup: exit 3 (expected: a restore drops only what the migration added: "
          f"{sorted(t for t, d in diffs.items() if d['live_only'] or t not in v5['tables'])}); no ledger table "
          f"differs, nothing exists only in the backup", report)
    v7_backup = state / "live-testnet.db.v7-backup"
    sqlite_backup(live, v7_backup)
    bc7 = now("-m", "app.live", "backup-check", "--config", config, "--backup", v7_backup)
    facts["backup_check_v7"] = {"exit": bc7.returncode, "stdout": bc7.stdout}
    check(bc7.returncode == 0 and json.loads(bc7.stdout).get("safe_to_restore_without_loss") is True,
          "backup-check vs a fresh v7 backup: exit 0, safe_to_restore_without_loss=true (the new baseline)", report)

    # 7. M7D refuses v7 and leaves it unchanged.
    refusal = json.loads(m7d("m7d_open.py", live))
    facts["m7d_on_v7"] = refusal
    check(refusal["opened"] is False and "7" in refusal["error"] and refusal["file_unchanged"],
          f"M7D refuses the v7 file ({refusal.get('error')}); file unchanged", report)

    # 8. Rollback model: restore the verified backup (the v7 file is kept, renamed) and reopen it in M7D.
    kept = state / "live-testnet.db.v7-kept"
    live.rename(kept)
    sqlite_backup(backup, live)
    reopened = json.loads(m7d("m7d_open.py", live))
    facts["m7d_on_restored_v5"] = reopened
    restored = table_rows(live)
    check(reopened["opened"] is True and reopened["ledger_digest"] == m7d_ledger and restored["user_version"] == 5
          and {k: v for k, v in restored["tables"].items() if k not in VOLATILE}
          == {k: v for k, v in v5["tables"].items() if k not in VOLATILE},
          "restored v5 backup reopens in M7D with the same ledger digest and identical rows; v7 file kept", report)
    facts["report"] = report
    facts["result"] = "PASS"
    return facts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--keep", help="keep the work files in this NEW directory")
    parser.add_argument("--m7d-sha", default=M7D_SHA)
    args = parser.parse_args(argv)
    if args.keep:
        work = Path(args.keep)
        if work.exists():
            parser.error("--keep needs a new directory")
        work.mkdir(parents=True)
        cleanup = None
    else:
        cleanup = tempfile.TemporaryDirectory(prefix="till-m13-b3-")
        work = Path(cleanup.name)
    try:
        try:
            facts = rehearse(work, args.m7d_sha)
        except RehearsalFailed as exc:
            print(f"RESULT: FAIL - {exc}")
            return 1
        if args.json:
            print(json.dumps({k: v for k, v in facts.items()}, indent=2, default=list))
        else:
            print(f"Till M13 B-3 migration rehearsal: M7D {args.m7d_sha} v5 file -> RC v7 (offline, temporary files)")
            for status, message in facts["report"]:
                print(f"{status} {message}")
            print("--- RC migrate stdout ---")
            print(facts["migrate_stdout"].rstrip())
            print("--- RC diagnose stderr ---")
            print(facts["diagnose_stderr"].rstrip())
            print("RESULT: PASS")
        return 0
    finally:
        if cleanup is not None:
            cleanup.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
