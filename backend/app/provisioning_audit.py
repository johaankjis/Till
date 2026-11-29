"""Persistent, append-only provisioning audit (M12, docs/88 §3.A; schema v7).

One row per operator provisioning OUTCOME, written by the engine in the SAME ``BEGIN IMMEDIATE``
transaction as the change it records (it commits or rolls back together with it):

======================  ==============================================================================
action                  written when
======================  ==============================================================================
``provision``           the bootstrap merchant's audited boundary is committed (``app.live provision``);
                        the row carries the acknowledged ``provision-plan`` digest and head
``merchant-provision``  an additional merchant is committed (``app.live merchant-provision``); the row
                        carries the approved ``merchant-plan`` approval digest, plan digest and head
``merchant-key``        a console key is installed or rotated (``app.live merchant-key``)
``suspend``/``activate`` the merchant's status is set (``app.live suspend``/``activate``)
======================  ==============================================================================

Each row records the merchant id, its PUBLIC receiving address, the verification result
(``audited`` / ``legacy_unattested`` / ``unverified`` / ``refused:<reason>``), the bound plan or
approval digest and head of the merchant's boundary, the time, and configuration provenance: the
SHA-256 of the public configuration file, its network, the application commit when known and the
NAMES of the operator flags given (never their values). It never records a secret, key, token or key
hash. Rows form a SHA-256 hash chain verified on every start (``app.db.verify_current``).

**Refused attempts (documented choice).** A refused attempt is recorded only where a database write
is otherwise safe: a local operator command that opened the verified database read-write and then
refused by policy, i.e. ``merchant-key`` for a merchant whose receiver is unverified
(``refused:receiver_unverified``), in its own transaction. Nothing is recorded for

* ``provision-plan`` / ``merchant-plan``: they are read-only by contract (no file is created, the
  database is opened read-only); their digest and head are recorded in the provisioning row that
  consumes them;
* refused ``provision``: there is no database (the temporary file is discarded);
* refused ``merchant-provision``: the M11 guarantee (docs/86 §3) is that every row stays untouched,
  and the operator sees the stable reason code on stderr.

Scope: the testnet operator CLI (``app.live``). Engine calls without an :class:`OperatorContext` (the
simulation-only ``app.cli`` commands, fixtures, tests and HTTP paths) record nothing, exactly as before.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import history

RULE_VERSION = "till-provisioning-audit.v1"
GENESIS = "0" * 64
ACTIONS = ("provision", "merchant-provision", "merchant-key", "suspend", "activate")
VERIFICATIONS = ("audited", "legacy_unattested", "unverified")
#: Operator flags whose NAMES may be recorded. Values are never recorded.
FLAG_NAMES = ("--authorize-live-services", "--confirm-boundary", "--confirm-merchant", "--key-file", "--merchant",
              "--name", "--wallet", "--timezone", "--toncenter-key-file")
COLUMNS = ("id", "recorded_at", "action", "seller_id", "network", "receiving_account", "verification",
           "boundary_kind", "plan_digest", "approval_digest", "head_tx_lt", "head_tx_hash", "config_sha256",
           "config_network", "app_commit", "operator_flags", "rule_version", "source_version", "prev_digest")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{7,40}")
_REASON = re.compile(r"[a-z0-9_]{1,64}")


class AuditIntegrityError(RuntimeError):
    """A stored provisioning audit row or its chain does not verify."""


@dataclass(frozen=True)
class OperatorContext:
    """Who/what asked for the change: configuration provenance and the approval it is bound to."""

    action: str
    config_sha256: str | None = None
    config_network: str | None = None
    app_commit: str | None = None
    operator_flags: tuple[str, ...] = field(default_factory=tuple)
    approval_digest: str | None = None

    def __post_init__(self) -> None:
        if self.action not in ACTIONS:
            raise ValueError("unknown provisioning audit action")
        if self.config_sha256 is not None and not _HEX64.fullmatch(str(self.config_sha256)):
            raise ValueError("config_sha256 must be SHA-256 hex")
        if self.config_network not in (None, "testnet"):
            raise ValueError("config_network must be testnet")
        if self.app_commit is not None and not _COMMIT.fullmatch(str(self.app_commit)):
            raise ValueError("app_commit must be 7-40 lowercase hex characters")
        if not isinstance(self.operator_flags, tuple) or any(f not in FLAG_NAMES for f in self.operator_flags):
            raise ValueError("operator flags must be known flag names")
        if self.approval_digest is not None and not _HEX64.fullmatch(str(self.approval_digest)):
            raise ValueError("approval_digest must be SHA-256 hex")

    def with_approval(self, digest: str | None) -> "OperatorContext":
        from dataclasses import replace
        return replace(self, approval_digest=digest)


def config_sha256(raw: bytes) -> str:
    return history.sha256_hex(raw)


def flags_from_argv(argv: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """The recordable flag NAMES present in ``argv`` (``--flag value`` or ``--flag=value``), sorted."""
    names = set()
    for item in argv:
        if isinstance(item, str) and item.startswith("--"):
            name = item.split("=", 1)[0]
            if name in FLAG_NAMES:
                names.add(name)
    return tuple(sorted(names))


def resolve_app_commit(start: Path | None = None) -> str | None:
    """The application commit when known: ``TILL_APP_COMMIT`` (7-40 hex), else the checkout's git HEAD
    read from ``.git`` files (no subprocess, read-only), else ``None``. Never raises."""
    value = os.environ.get("TILL_APP_COMMIT", "").strip().lower()
    if value:
        return value if _COMMIT.fullmatch(value) else None
    try:
        here = (start or Path(__file__)).resolve()
        for directory in [here] + list(here.parents):
            dotgit = directory / ".git"
            if not dotgit.exists():
                continue
            gitdir = dotgit
            if dotgit.is_file():
                text = dotgit.read_text(encoding="utf-8").strip()
                if not text.startswith("gitdir:"):
                    return None
                gitdir = (directory / text[len("gitdir:"):].strip()).resolve()
            head = (gitdir / "HEAD").read_text(encoding="utf-8").strip()
            if re.fullmatch(r"[0-9a-f]{40}", head):  # detached HEAD
                return head
            if not head.startswith("ref: "):
                return None
            ref = head[5:].strip()
            common = gitdir
            if (gitdir / "commondir").is_file():
                common = (gitdir / (gitdir / "commondir").read_text(encoding="utf-8").strip()).resolve()
            for base in (gitdir, common):
                candidate = base / ref
                if candidate.is_file():
                    sha = candidate.read_text(encoding="utf-8").strip()
                    return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else None
            packed = common / "packed-refs"
            if packed.is_file():
                for line in packed.read_text(encoding="utf-8").splitlines():
                    parts = line.split()
                    if len(parts) == 2 and parts[1] == ref and re.fullmatch(r"[0-9a-f]{40}", parts[0]):
                        return parts[0]
            return None
    except (OSError, UnicodeError, ValueError):
        return None
    return None


def record_digest(record: dict) -> str:
    return history.digest_of({key: record[key] for key in COLUMNS})


def refused(reason: str) -> str:
    if not isinstance(reason, str) or not _REASON.fullmatch(reason):
        raise ValueError("refusal reason must be a short lowercase code")
    return f"refused:{reason}"


def append(conn: Any, context: OperatorContext, *, seller_id: int, verification: str, recorded_at: str,
           source_version: str) -> dict:
    """Insert one chained row for ``seller_id`` inside the caller's transaction and return it."""
    if not isinstance(context, OperatorContext):
        raise TypeError("context must be an OperatorContext")
    if verification not in VERIFICATIONS and not (verification.startswith("refused:")
                                                  and _REASON.fullmatch(verification[8:])):
        raise ValueError("unknown verification result")
    seller = conn.execute("SELECT network, wallet_address FROM sellers WHERE id = ?", (seller_id,)).fetchone()
    if seller is None:
        raise ValueError("unknown merchant")
    boundary = conn.execute("SELECT kind, plan_digest, head_tx_lt, head_tx_hash FROM provisioning_boundary "
                            "WHERE seller_id = ?", (seller_id,)).fetchone()
    last = conn.execute("SELECT id, record_digest FROM provisioning_audit ORDER BY id DESC LIMIT 1").fetchone()
    record = {
        "id": 1 if last is None else last[0] + 1,
        "recorded_at": recorded_at,
        "action": context.action,
        "seller_id": seller_id,
        "network": seller[0],
        "receiving_account": seller[1],
        "verification": verification,
        "boundary_kind": None if boundary is None else boundary[0],
        "plan_digest": None if boundary is None else boundary[1],
        "approval_digest": context.approval_digest,
        "head_tx_lt": None if boundary is None else boundary[2],
        "head_tx_hash": None if boundary is None else boundary[3],
        "config_sha256": context.config_sha256,
        "config_network": context.config_network,
        "app_commit": context.app_commit,
        "operator_flags": json.dumps(list(context.operator_flags), separators=(",", ":")),
        "rule_version": RULE_VERSION,
        "source_version": source_version,
        "prev_digest": GENESIS if last is None else last[1],
    }
    digest = record_digest(record)
    conn.execute(f"INSERT INTO provisioning_audit ({', '.join(COLUMNS)}, record_digest) "
                 f"VALUES ({', '.join('?' * (len(COLUMNS) + 1))})",
                 tuple(record[key] for key in COLUMNS) + (digest,))
    return {**record, "record_digest": digest}


def verify_database(conn: Any) -> int:
    """Recompute every row's digest and the chain; check each row names its merchant's own immutable
    receiver and carries only known values. Returns the row count."""
    previous = GENESIS
    expected_id = 1
    for row in conn.execute("SELECT * FROM provisioning_audit ORDER BY id"):
        record = {key: row[key] for key in COLUMNS}
        if record["id"] != expected_id:
            raise AuditIntegrityError("provisioning audit ids are not contiguous")
        if record["prev_digest"] != previous:
            raise AuditIntegrityError("provisioning audit chain is broken")
        if record_digest(record) != row["record_digest"]:
            raise AuditIntegrityError("provisioning audit record digest does not verify")
        seller = conn.execute("SELECT network, wallet_address FROM sellers WHERE id = ?",
                              (record["seller_id"],)).fetchone()
        if seller is None or (seller[0], seller[1]) != (record["network"], record["receiving_account"]):
            raise AuditIntegrityError("provisioning audit row does not name its merchant's receiver")
        try:
            flags = json.loads(record["operator_flags"])
        except ValueError:
            raise AuditIntegrityError("provisioning audit flags are not JSON") from None
        if not isinstance(flags, list) or any(f not in FLAG_NAMES for f in flags):
            raise AuditIntegrityError("provisioning audit flags are not known flag names")
        previous = row["record_digest"]
        expected_id += 1
    return expected_id - 1


def list_records(conn: Any, seller_id: int | None = None) -> list[dict]:
    """Every audit row (oldest first), optionally of one merchant; flags decoded."""
    sql, params = "SELECT * FROM provisioning_audit", ()
    if seller_id is not None:
        sql, params = sql + " WHERE seller_id = ?", (seller_id,)
    result = []
    for row in conn.execute(sql + " ORDER BY id", params):
        item = {key: row[key] for key in row.keys()}
        item["operator_flags"] = json.loads(item["operator_flags"])
        result.append(item)
    return result
