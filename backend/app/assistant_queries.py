"""M8C Ask Till read-only queries and templated answers (docs/67 §3.2, §3.4.4; docs/68 §4).

Every answer comes from SQL reads in a *read-only* transaction on a *read-only* connection:

* a file database is opened again with ``mode=ro`` (SQLite refuses any write on it) and
  ``PRAGMA query_only``; the transaction is a deferred ``BEGIN`` that is always rolled back;
* an in-memory database (tests only) is read through the engine's own connection under its lock
  with ``PRAGMA query_only = ON`` for the duration of the read.

Nothing here calls :meth:`app.orders.OrderEngine.snapshot`, ``list_orders_page`` or ``order_detail``:
those apply due expiries (a write). An order that is still ``pending``/``underpaid`` in the database
but past ``expires_at`` is *shown* as ``expired``, which is what those views would show after their
expiry write; nothing is stored.

Numbers are exact integer nano formatted with :func:`app.payments.format_gram`. The business day
and time zone are the snapshot's (:func:`app.orders._business_bounds` in the merchant's time zone,
M9 docs/72 §4; Asia/Dubai for a migrated merchant). Lines are ASCII,
templated here, within the docs/67 budgets; no model text is ever used.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from . import db
from .assistant_contracts import MAX_ITEMS, MAX_LINE_CHARS, MAX_LINES, MAX_TITLE_CHARS, QUERY_KINDS
from .orders import ACTIVE, _business_bounds, merchant_zone
from .payments import format_gram
from .voice_contracts import VoiceError

MSG_UNAVAILABLE = "Records unavailable; try again"


class ReadOnlyLedger:
    """Read-only access to one engine's database (see the module docstring)."""

    def __init__(self, engine):
        self.engine = engine
        path = engine._conn.execute("PRAGMA database_list").fetchone()["file"]
        self.path = path if path else None

    def __repr__(self) -> str:
        return "ReadOnlyLedger()"

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        if self.path is None:
            with self.engine._lock:
                conn = self.engine._conn
                conn.execute("PRAGMA query_only = ON")
                try:
                    conn.execute("BEGIN")
                    try:
                        yield conn
                    finally:
                        conn.execute("ROLLBACK")
                finally:
                    conn.execute("PRAGMA query_only = OFF")
            return
        uri = "file:" + Path(self.path).as_posix() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, isolation_level=None, check_same_thread=False, timeout=5.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON")
            conn.execute("BEGIN")
            try:
                yield conn
            finally:
                conn.execute("ROLLBACK")
        finally:
            conn.close()


# --------------------------------------------------------------------------- formatting

def gram(nano: int) -> str:
    return f"{format_gram(nano)} GRAM"


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def fit(text: str, limit: int = MAX_LINE_CHARS) -> str:
    """ASCII, at most ``limit`` chars. Templates keep numbers short; only a long username is cut."""
    text = text.encode("ascii", "replace").decode("ascii")
    return text if len(text) <= limit else text[:limit - 2] + ".."


def name_part(username: str, limit: int = 20) -> str:
    return username if len(username) <= limit else username[:limit - 2] + ".."


def _effective(row: Any, now_ts: str) -> str:
    status = row["status"]
    if status in ACTIVE and row["expires_at"] <= now_ts:
        return "expired"  # shown as the expiry write would leave it; nothing is written
    return status


def _received_map(conn, seller_id: int) -> dict[str, int]:
    totals: dict[str, int] = {}
    for code, amount in conn.execute(
            "SELECT order_code, amount_nano FROM payments WHERE seller_id = ? AND order_code IS NOT NULL "
            "UNION ALL SELECT order_code, amount_nano FROM allocation_corrections WHERE seller_id = ?",
            (seller_id, seller_id)):
        totals[code] = totals.get(code, 0) + amount
    return totals


def _item(row: Any, now_ts: str) -> dict:
    status = _effective(row, now_ts)
    at = {"paid": row["paid_at"], "cancelled": row["cancelled_at"]}.get(status) or (
        row["expires_at"] if status == "expired" else row["created_at"])
    return {"code": row["code"], "customer": row["customer_username"], "amount_nano": str(row["amount_nano"]),
            "status": status, "at": at}


# --------------------------------------------------------------------------- queries

class AssistantQueries:
    """Answers each :data:`QUERY_KINDS` kind for one seller. ``status`` gives runtime facts for
    SYSTEM_STATUS (watcher status, mode, voice stack) without touching the database."""

    def __init__(self, engine, seller_id: int, *, status: Callable[[], dict] | None = None):
        self.ledger = ReadOnlyLedger(engine)
        self.engine = engine
        self.seller_id = seller_id
        self.status = status or (lambda: {})

    def __repr__(self) -> str:
        return f"AssistantQueries(seller={self.seller_id})"

    def answer(self, kind: str, customer: dict | None = None) -> dict:
        if kind not in QUERY_KINDS:
            raise VoiceError(MSG_UNAVAILABLE)
        try:
            now = db.require_aware(self.engine.now())
            with self.ledger.read() as conn:
                result = getattr(self, "_" + kind.lower())(conn, now, customer)
        except VoiceError:
            raise
        except Exception:
            raise VoiceError(MSG_UNAVAILABLE) from None
        return check_answer(result)

    def _orders(self, conn, where: str = "", params: tuple = ()) -> list:
        return conn.execute(f"SELECT * FROM orders WHERE seller_id = ? {where} ORDER BY created_at DESC, code DESC",
                            (self.seller_id, *params)).fetchall()

    def _today_sales(self, conn, now, customer) -> dict:
        tz_name, tz = merchant_zone(conn, self.seller_id)
        business_date, start, end = _business_bounds(now, tz)
        rows = conn.execute("SELECT * FROM orders WHERE seller_id = ? AND status = 'paid' AND paid_at >= ? "
                            "AND paid_at < ? ORDER BY paid_at DESC, code DESC", (self.seller_id, start, end)).fetchall()
        total = sum(r["amount_nano"] for r in rows)
        now_ts = db.format_ts(now)
        lines = [f"Paid today: {plural(len(rows), 'order')}", f"Total: {gram(total)}"] if rows else \
            ["No paid orders yet today", f"Total: {gram(0)}"]
        lines.append(fit(f"Business day {business_date.isoformat()} ({tz_name.split('/')[-1].replace('_', ' ')})"))
        return {"title": "Today's sales", "lines": lines, "items": [_item(r, now_ts) for r in rows[:MAX_ITEMS]]}

    def _pending(self, conn, now, customer) -> dict:
        now_ts = db.format_ts(now)
        rows = [r for r in self._orders(conn, "AND status IN ('pending','underpaid')") if r["expires_at"] > now_ts]
        received = _received_map(conn, self.seller_id)
        due = sum(max(r["amount_nano"] - received.get(r["code"], 0), 0) for r in rows)
        underpaid = sum(r["status"] == "underpaid" for r in rows)
        if not rows:
            lines = ["Nothing is pending"]
        else:
            lines = [f"Pending: {plural(len(rows), 'payment')}", f"Still due: {gram(due)}"]
            if underpaid:
                lines.append(f"Underpaid: {underpaid}")
        return {"title": "Pending payments", "lines": lines, "items": [_item(r, now_ts) for r in rows[:MAX_ITEMS]]}

    def _customer_status(self, conn, now, customer) -> dict:
        if customer is None:
            raise VoiceError(MSG_UNAVAILABLE)
        now_ts = db.format_ts(now)
        rows = self._orders(conn, "AND customer_id = ?", (customer["customer_id"],))
        name = customer["username"]
        title = fit(name_part(name, MAX_TITLE_CHARS), MAX_TITLE_CHARS)
        if not rows:
            return {"title": title, "lines": [fit(f"No orders for {name_part(name, 30)} yet")], "items": []}
        latest = rows[0]
        status = _effective(latest, now_ts)
        lines = [fit(f"Latest: {gram(latest['amount_nano'])} {status.upper()}")]
        received = _received_map(conn, self.seller_id)
        open_rows = [r for r in rows if _effective(r, now_ts) in ACTIVE]
        if open_rows:
            due = sum(max(r["amount_nano"] - received.get(r["code"], 0), 0) for r in open_rows)
            lines.append(fit(f"Open: {len(open_rows)}, due {gram(due)}"))
        else:
            lines.append("Nothing pending")
        _, start, end = _business_bounds(now, merchant_zone(conn, self.seller_id)[1])
        paid_today = [r for r in rows if r["status"] == "paid" and start <= (r["paid_at"] or "") < end]
        lines.append(fit(f"Paid today: {len(paid_today)} ({gram(sum(r['amount_nano'] for r in paid_today))})"))
        return {"title": title, "lines": lines, "items": [_item(r, now_ts) for r in rows[:MAX_ITEMS]]}

    def _customers(self, conn, now, customer) -> dict:
        names = [r[0] for r in conn.execute(
            "SELECT c.username FROM seller_customers sc JOIN customers c ON c.telegram_id = sc.customer_id "
            "WHERE sc.seller_id = ? AND c.username IS NOT NULL ORDER BY c.username", (self.seller_id,))]
        lines = [plural(len(names), "customer")] if names else ["No customers yet"]
        shown = 0
        for _ in range(MAX_LINES - 1):
            if shown >= len(names):
                break
            line = ""
            while shown < len(names):
                piece = name_part(names[shown], 30)
                candidate = piece if not line else f"{line}, {piece}"
                if len(candidate) > MAX_LINE_CHARS:
                    break
                line, shown = candidate, shown + 1
            lines.append(line)
        if shown < len(names):
            more = f"+{len(names) - shown} more"
            last = lines[-1]
            lines[-1] = (last + ", " + more) if len(last) + 2 + len(more) <= MAX_LINE_CHARS else more
        return {"title": "Customers", "lines": lines, "items": []}

    def _system_status(self, conn, now, customer) -> dict:
        facts = self.status()
        watcher = str(facts.get("watcher", "unknown"))
        lines = [fit(f"Server: connected; watcher {watcher}"),
                 "Charges: enabled" if watcher == "healthy" else "Charges: blocked (watcher)",
                 "Payments: simulation (mock)" if facts.get("simulation", True) else
                 fit(f"Payments: {facts.get('mode', 'live')}"),
                 fit(f"Voice: {facts.get('voice_stack', 'offline')}")]
        return {"title": "System status", "lines": lines, "items": []}

    def _payments(self, conn, now, customer) -> dict:
        now_ts = db.format_ts(now)
        if customer is not None:
            rows = self._orders(conn, "AND customer_id = ?", (customer["customer_id"],))
            title = fit(f"{name_part(customer['username'], 14)} payments", MAX_TITLE_CHARS)
        else:
            rows = self._orders(conn)
            title = "Recent payments"
        statuses = [_effective(r, now_ts) for r in rows[:MAX_ITEMS]]
        if not rows:
            lines = ["No payments yet"]
        else:
            lines = [f"Showing {len(statuses)} of {len(rows)}",
                     f"Paid {statuses.count('paid')}, open {sum(s in ACTIVE for s in statuses)}, "
                     f"closed {sum(s in ('expired', 'cancelled') for s in statuses)}",
                     "Down: page the list"]
        return {"title": title, "lines": lines, "items": [_item(r, now_ts) for r in rows[:MAX_ITEMS]]}


def check_answer(result: dict) -> dict:
    """Enforce the docs/67 §3.2 budgets on a templated answer (a bug here is a server error)."""
    title, lines, items = result["title"], result["lines"], result["items"]
    if type(title) is not str or not title.isascii() or not 0 < len(title) <= MAX_TITLE_CHARS:
        raise VoiceError(MSG_UNAVAILABLE)
    if type(lines) is not list or len(lines) > MAX_LINES \
            or any(type(x) is not str or not x.isascii() or len(x) > MAX_LINE_CHARS for x in lines):
        raise VoiceError(MSG_UNAVAILABLE)
    if type(items) is not list or len(items) > MAX_ITEMS:
        raise VoiceError(MSG_UNAVAILABLE)
    for item in items:
        if set(item) != {"code", "customer", "amount_nano", "status", "at"} \
                or not item["amount_nano"].isdigit():
            raise VoiceError(MSG_UNAVAILABLE)
    return {"title": title, "lines": list(lines), "items": [dict(i) for i in items]}
