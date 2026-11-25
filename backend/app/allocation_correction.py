"""Audited allocation correction of an existing late payment (docs/43, schema v5).

An immutable ``late`` receipt (the payment ledger row is never changed) is allocated
to the order its comment references through ONE new accounting record,
``allocation_corrections``, whose SQL insertion is inseparable from the order's
``expired`` -> ``paid`` settlement (schema v5 trigger). It produces no new payment
row and never touches the watcher checkpoint or the provisioning boundary.

Workflow (offline, backend stopped, after a verified backup):

1. :func:`build_plan` (read-only) re-derives every fact from the database and refuses
   unless the receipt is provably eligible (``CorrectionRefused`` with a reason code).
   The plan is a canonical, deterministic document; :func:`plan_digest` hashes it.
2. The owner approves exactly that digest: :func:`approval_record` binds the plan
   digest, payment, order, scope, accountable operator, reason, approval time and the
   explicitly approved UTC execution deadline; :func:`approval_digest` hashes it.
   Nothing here decides a deadline: there is no default and no extension.
3. :func:`apply` (one ``BEGIN IMMEDIATE`` transaction owned by the caller) first checks
   for an already applied approval (exact replay: verify and return without writes,
   valid after the deadline and after later watcher advancement), refuses any other
   correction of the same receipt/order, recomputes the plan (drift = refusal), checks
   the approval binding and timing, inserts the approval and the correction, and
   verifies that nothing else changed.

Digest/evidence validation happens here (application code). SQLite enforces the
narrow relational invariants (schema_v5_allocation_correction.sql). Both hold within
the application trust model; a database administrator able to change the schema is
outside it.
"""
from __future__ import annotations

import re
from typing import Any, Callable

from . import boundary, db, history, journal
from .contracts import DomainError

RULE_VERSION = db.CORRECTION_RULE_VERSION
PLAN_VERSION = "till-late-allocation-plan.v1"
APPROVAL_VERSION = "till-late-allocation-approval.v1"
#: The 24-hour limit on when Till FIRST recorded verified evidence (expires_at + grace).
OBSERVATION_GRACE_SECONDS = db.RECONCILIATION_GRACE_SECONDS

_HEX64 = re.compile(r"[0-9a-f]{64}")
_OPERATOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@:+-]{0,127}")
_CODE = re.compile(r"TILL-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{12}")
APPROVAL_FIELDS = ("version", "plan_digest", "payment_id", "order_code", "scope", "operator", "reason",
                   "approved_at", "deadline_at")
CORRECTION_COLUMNS = ("network", "seller_id", "receiving_account", "payment_id", "tx_hash", "tx_lt", "order_code",
                      "disposition_id", "approval_id", "amount_nano", "chain_time", "observed_at",
                      "order_created_at", "order_expires_at", "approved_at", "deadline_at", "corrected_at",
                      "checkpoint_tx_hash", "checkpoint_tx_lt", "boundary_digest", "plan_digest", "approval_digest",
                      "rule_version", "observation_grace_seconds")


class CorrectionRefused(DomainError):
    """The correction cannot be planned or applied; nothing was written."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(f"Allocation correction refused ({reason_code}): {message}")
        self.reason_code = reason_code


class CorrectionIntegrityError(RuntimeError):
    """A stored correction/approval does not verify (startup refuses)."""


def _refuse(code: str, message: str) -> CorrectionRefused:
    return CorrectionRefused(code, message)


def _has_table(conn: Any, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _lt_le(a: str, b: str) -> bool:
    return boundary.lt_le(a, b)


def _lt_lt(a: str, b: str) -> bool:
    return boundary.lt_lt(a, b)


# ---------------------------------------------------------------------------
# Read-only plan
# ---------------------------------------------------------------------------

def scope_text(payment_id: int, tx_lt: str, order_code: str, amount_nano: int) -> str:
    """The exact, human-readable scope an approval must restate."""
    return (f"{RULE_VERSION}: allocate existing late payment {payment_id} (LT {tx_lt}, {amount_nano} nano) "
            f"once to order {order_code}; no new transfer or payment row")


def _verify_evidence(conn: Any, disposition: Any, payment: Any, receiver: str) -> tuple[Any, Any, dict, Any]:
    """Recompute the receipt's retained evidence, assessment, profile and batch manifest."""
    e = conn.execute("SELECT * FROM history_evidence WHERE id = ?", (disposition["evidence_id"],)).fetchone()
    if e is None:
        raise _refuse("provenance_missing", "the payment disposition has no evidence row")
    if e["simulated"] != 0:
        raise _refuse("evidence_simulated", "the retained evidence is simulated, not genuine provider evidence")
    if (e["network"], e["seller_id"], e["receiving_account"]) != ("testnet", payment["seller_id"], receiver) \
            or (e["tx_hash"], e["tx_lt"]) != (payment["tx_hash"], payment["tx_lt"]) \
            or (e["prev_tx_hash"], e["prev_tx_lt"]) != (disposition["prev_tx_hash"], disposition["prev_tx_lt"]):
        raise _refuse("evidence_mismatch", "the retained evidence does not describe this receipt")
    raw = e["raw_json"].encode("utf-8")
    try:
        row = history.strict_json_loads(raw)
        canonical = history.canonical_bytes(row)
    except history.EvidenceError:
        raise _refuse("evidence_invalid", "the retained evidence is not valid canonical JSON") from None
    if canonical != raw or e["raw_bytes"] != len(raw) or e["raw_sha256"] != history.sha256_hex(raw) \
            or e["encoding_version"] != history.ENCODING_VERSION:
        raise _refuse("evidence_digest_mismatch", "the retained evidence bytes do not match their digest")
    try:
        source = history.HistorySource(provider=e["provider"], endpoint=e["endpoint"], simulated=False,
                                       fetched_at=e["first_fetched_at"])
        source.validate()
    except DomainError:
        raise _refuse("evidence_invalid", "the retained evidence source is invalid") from None
    evidence = history.build_evidence(row, source, receiver)
    if evidence.error is not None or evidence.evidence_digest != e["evidence_digest"] \
            or evidence.projection_text != e["projection_json"] \
            or evidence.projection_sha256 != e["projection_sha256"] \
            or e["projection_version"] != history.PROJECTION_VERSION \
            or e["adapter_version"] != history.ADAPTER_VERSION:
        raise _refuse("evidence_digest_mismatch", "the retained evidence digests do not recompute")
    if evidence.identity != (payment["tx_hash"], payment["tx_lt"]):
        raise _refuse("evidence_mismatch", "the retained evidence identity differs from the ledger")

    approval = conn.execute("SELECT * FROM history_profile_approvals WHERE id = ?",
                            (disposition["profile_approval_id"],)).fetchone()
    profile = None
    if approval is not None:
        for candidate in (history.NATIVE_INCOMING_PAYMENT,):
            if (candidate.profile_id, candidate.version, candidate.approval_digest) in history.RELEASED_PROFILES \
                    and (candidate.profile_id, candidate.version, candidate.approval_digest) \
                    == (approval["profile_id"], approval["profile_version"], approval["approval_digest"]):
                profile = candidate
    if profile is None or approval["synthetic"] != 0 or approval["disposition_kind"] != history.PAYMENT_RECORDED:
        raise _refuse("profile_unapproved", "the receipt was not recorded under the released positive-payment profile")
    assessed = history.assess_row(row, receiver, history.ProfileRegistry((profile,)))
    obs = assessed.payment
    if assessed.verdict != "eligible" or assessed.kind != history.PAYMENT_RECORDED or obs is None:
        raise _refuse("profile_revalidation_failed", "the canonical transaction no longer passes its recorded profile")
    try:
        chain_time = db.format_ts(db.parse_external_ts(obs.chain_time))
    except ValueError:
        raise _refuse("profile_revalidation_failed", "the canonical transaction has no valid chain time") from None
    try:
        account = payments_canonical(obs.receiving_account)
    except DomainError:
        raise _refuse("profile_revalidation_failed", "the canonical transaction account is invalid") from None
    if (assessed.value_nano, obs.amount_nano, obs.tx_hash, obs.tx_lt, chain_time, obs.comment, account,
            obs.network) != (payment["amount_nano"], payment["amount_nano"], payment["tx_hash"], payment["tx_lt"],
                             payment["chain_time"], payment["comment"], receiver, "testnet"):
        raise _refuse("profile_revalidation_failed", "the canonical transaction differs from the ledger receipt")

    s = conn.execute("SELECT * FROM history_assessments WHERE id = ?", (disposition["assessment_id"],)).fetchone()
    if s is None or s["evidence_id"] != e["id"] or s["verdict"] != "eligible" \
            or s["disposition_kind"] != history.PAYMENT_RECORDED or s["profile_approval_id"] != approval["id"] \
            or s["incoming_value_nano"] != str(payment["amount_nano"]) \
            or s["assessment_digest"] != journal.assessment_digest(evidence, assessed):
        raise _refuse("assessment_mismatch", "the recorded eligible assessment does not recompute")

    b = conn.execute("SELECT * FROM history_batches WHERE id = ?", (disposition["batch_id"],)).fetchone()
    if b is None:
        raise _refuse("provenance_missing", "the payment disposition has no committed batch")
    try:
        manifest = history.strict_json_loads(b["manifest_json"])
    except history.EvidenceError:
        raise _refuse("batch_invalid", "the batch manifest is not valid JSON") from None
    members = manifest.get("members") if isinstance(manifest, dict) else None
    position = disposition["batch_position"]
    if history.canonical_text(manifest) != b["manifest_json"] or history.digest_of(manifest) != b["manifest_sha256"] \
            or not isinstance(members, list) or len(members) != b["member_count"] \
            or not 0 <= position < len(members) \
            or members[position] != [payment["tx_hash"], payment["tx_lt"], e["evidence_digest"],
                                     s["assessment_digest"], history.PAYMENT_RECORDED,
                                     str(payment["amount_nano"])] \
            or manifest.get("receiver") != receiver or manifest.get("seller_id") != payment["seller_id"] \
            or [b["expected_tx_hash"], b["expected_tx_lt"]] != manifest.get("expected") \
            or [b["head_tx_hash"], b["head_tx_lt"]] != manifest.get("head") \
            or (manifest.get("source") or {}).get("simulated") is not False \
            or (b["seller_id"], b["receiving_account"]) != (payment["seller_id"], receiver):
        raise _refuse("batch_invalid", "the receipt is not an exact member of its committed batch manifest")
    return e, s, {"profile_id": approval["profile_id"], "profile_version": approval["profile_version"],
                  "approval_digest": approval["approval_digest"]}, b


def payments_canonical(address: object) -> str:
    from .orders import canonical_raw_address
    return canonical_raw_address(address)


def _journal_coverage(conn: Any, seller_id: int, receiver: str, payment: Any, batch_id: int) -> tuple[Any, list, Any]:
    """The authentic boundary and the complete committed batch chain from it to the checkpoint."""
    pb = conn.execute("SELECT * FROM provisioning_boundary WHERE seller_id = ?", (seller_id,)).fetchone()
    if pb is None or pb["kind"] not in (boundary.CAPTURED_HEAD, boundary.EMPTY_ACCOUNT) \
            or pb["receiving_account"] != receiver:
        raise _refuse("boundary_unsupported", "the seller has no authentic (captured or empty-account) "
                      "provisioning boundary")
    if conn.execute("SELECT 1 FROM legacy_unattested_boundary WHERE seller_id = ?", (seller_id,)).fetchone():
        raise _refuse("boundary_unsupported", "the seller's history starts at an unattested legacy checkpoint")
    try:
        boundary.verify_database(conn)
    except boundary.BoundaryIntegrityError as exc:
        raise _refuse("boundary_unverified", f"the provisioning boundary does not verify ({exc})") from None
    if pb["head_tx_lt"] is not None and not _lt_lt(pb["head_tx_lt"], payment["tx_lt"]):
        raise _refuse("pre_boundary", "the receipt is not strictly after the provisioning boundary head")
    if journal.is_pre_boundary(conn, receiver, (payment["tx_hash"], payment["tx_lt"])):
        raise _refuse("pre_boundary", "the receipt matches pre-boundary history")
    checkpoint = conn.execute("SELECT tx_hash, tx_lt FROM watcher_checkpoints WHERE seller_id = ?",
                              (seller_id,)).fetchone()
    if checkpoint is None or checkpoint["tx_lt"] is None:
        raise _refuse("coverage_unverified", "the watcher checkpoint is missing or empty")
    position = (pb["head_tx_hash"], pb["head_tx_lt"])
    chain = []
    found = False
    for b in conn.execute("SELECT * FROM history_batches WHERE seller_id = ? ORDER BY id", (seller_id,)).fetchall():
        complete = conn.execute("SELECT count(*) FROM history_dispositions WHERE batch_id = ?",
                                (b["id"],)).fetchone()[0] == b["member_count"]
        if (b["expected_tx_hash"], b["expected_tx_lt"]) != position or not complete \
                or b["receiving_account"] != receiver \
                or history.sha256_hex(b["manifest_json"]) != b["manifest_sha256"] \
                or (position[1] is not None and not _lt_lt(position[1], b["head_tx_lt"])):
            raise _refuse("coverage_unverified", f"committed batch {b['id']} does not continue the journal chain")
        chain.append([b["id"], b["manifest_sha256"], b["head_tx_hash"], b["head_tx_lt"]])
        found = found or b["id"] == batch_id
        position = (b["head_tx_hash"], b["head_tx_lt"])
    if position != (checkpoint["tx_hash"], checkpoint["tx_lt"]):
        raise _refuse("coverage_unverified", "the committed journal does not end at the current checkpoint")
    if not found or not _lt_le(payment["tx_lt"], checkpoint["tx_lt"]):
        raise _refuse("coverage_unverified", "the receipt is not covered by the committed journal")
    return pb, chain, checkpoint


def _evidence_variants(conn: Any, receiver: str, payment: Any, evidence: Any) -> list[str]:
    """Other retained evidence of this identity: only equivalent variants are allowed."""
    mine = history.strict_json_loads(evidence["projection_json"])
    digests = []
    for variant in conn.execute("SELECT * FROM history_evidence WHERE network = 'testnet' AND receiving_account = ? "
                                "AND (tx_hash = ? OR tx_lt = ?) ORDER BY id",
                                (receiver, payment["tx_hash"], payment["tx_lt"])).fetchall():
        if variant["id"] == evidence["id"]:
            continue
        if (variant["tx_hash"], variant["tx_lt"]) != (payment["tx_hash"], payment["tx_lt"]):
            raise _refuse("evidence_conflict", f"retained evidence {variant['id']} collides with the receipt identity")
        if history.contradictions(history.strict_json_loads(variant["projection_json"]), mine):
            raise _refuse("evidence_conflict", f"retained evidence {variant['id']} contradicts the receipt")
        digests.append(variant["evidence_digest"])
    return sorted(digests)


def build_plan(conn: Any, payment_id: object) -> dict:
    """Deterministic, read-only plan for one late receipt, or :class:`CorrectionRefused`.

    Contains no wall-clock value: re-planning an unchanged database yields the same
    digest, and any drift (new payment/credit, journal or checkpoint movement,
    tampered evidence) changes or refuses it.
    """
    if isinstance(payment_id, bool) or not isinstance(payment_id, int) or payment_id <= 0:
        raise _refuse("invalid_request", "payment id must be a positive integer")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version not in (db.BOUNDARY_SCHEMA_VERSION, db.RECONCILIATION_SCHEMA_VERSION, db.SCHEMA_VERSION):
        raise _refuse("unsupported_schema", f"schema version {version} is not supported for planning")
    p = conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
    if p is None:
        raise _refuse("payment_not_found", f"payment {payment_id} does not exist")
    if _has_table(conn, "allocation_corrections") and conn.execute(
            "SELECT 1 FROM allocation_corrections WHERE payment_id = ? OR order_code IS ?",
            (payment_id, p["referenced_code"])).fetchone():
        raise _refuse("already_corrected", "this receipt or its order already has an allocation correction")
    if p["classification"] != "late" or p["order_code"] is not None:
        raise _refuse("not_late_receipt", "the payment is not an unallocated late receipt")
    if p["network"] != "testnet" or isinstance(p["amount_nano"], bool) or not isinstance(p["amount_nano"], int) \
            or p["amount_nano"] <= 0:
        raise _refuse("not_late_receipt", "the payment is not a positive testnet receipt")
    if not _HEX64.fullmatch(p["tx_hash"]) or not re.fullmatch(r"0|[1-9][0-9]{0,19}", p["tx_lt"]):
        raise _refuse("identity_invalid", "the receipt identity is not a canonical journal identity")
    seller = conn.execute("SELECT * FROM sellers WHERE id = ?", (p["seller_id"],)).fetchone()
    if seller is None or seller["network"] != "testnet" or seller["wallet_address"] != p["receiving_account"]:
        raise _refuse("receiver_mismatch", "the receipt was not received by this seller's testnet receiver")
    receiver = seller["wallet_address"]
    from .orders import extract_code
    code = extract_code(p["comment"])
    if code is None or code != p["referenced_code"]:
        raise _refuse("parser_mismatch", "the full-code parser does not yield the recorded referenced code")
    o = conn.execute("SELECT * FROM orders WHERE code = ?", (code,)).fetchone()
    if o is None or o["seller_id"] != p["seller_id"]:
        raise _refuse("order_mismatch", "the referenced order does not exist for this seller")
    if o["status"] != "expired" or o["paid_at"] is not None or o["cancelled_at"] is not None:
        raise _refuse("order_not_expired", f"the order is {o['status']}, not an unpaid, uncancelled expired order")
    credit = sum(r[0] for r in conn.execute("SELECT amount_nano FROM payments WHERE order_code = ?", (code,)))
    if credit != 0:
        raise _refuse("order_has_credit", "the order already has allocated credit")
    if _has_table(conn, "delayed_confirmations") and conn.execute(
            "SELECT 1 FROM delayed_confirmations WHERE order_code = ? OR (receiving_account = ? AND "
            "(tx_hash = ? OR tx_lt = ?))", (code, receiver, p["tx_hash"], p["tx_lt"])).fetchone():
        raise _refuse("delayed_confirmation_exists", "a delayed confirmation already exists for this order or receipt")
    competing = conn.execute("SELECT count(*) FROM payments WHERE referenced_code = ? AND id <> ?",
                             (code, payment_id)).fetchone()[0]
    if competing:
        raise _refuse("competing_receipt", f"{competing} other receipt(s) reference this order")
    if p["amount_nano"] != o["amount_nano"]:
        raise _refuse("amount_mismatch", "the receipt does not equal the exact order amount")
    deadline = db.add_seconds(o["expires_at"], OBSERVATION_GRACE_SECONDS)
    if not (o["created_at"] <= p["chain_time"] < o["expires_at"] <= p["observed_at"] <= deadline):
        raise _refuse("timing_ineligible", "requires created_at <= chain_time < expires_at <= observed_at "
                      "<= expires_at + 24h")
    dispositions = conn.execute("SELECT * FROM history_dispositions WHERE payment_id = ?", (payment_id,)).fetchall()
    if len(dispositions) != 1:
        raise _refuse("provenance_missing", "the receipt has no committed payment_recorded disposition")
    d = dispositions[0]
    if d["kind"] != history.PAYMENT_RECORDED or (d["network"], d["seller_id"], d["receiving_account"]) \
            != ("testnet", p["seller_id"], receiver) or (d["tx_hash"], d["tx_lt"]) != (p["tx_hash"], p["tx_lt"]) \
            or d["incoming_value_nano"] != str(p["amount_nano"]):
        raise _refuse("provenance_mismatch", "the payment disposition does not match the receipt")
    e, s, profile, b = _verify_evidence(conn, d, p, receiver)
    pb, chain, checkpoint = _journal_coverage(conn, p["seller_id"], receiver, p, b["id"])
    variants = _evidence_variants(conn, receiver, p, e)
    if conn.execute("SELECT count(*) FROM history_dispositions WHERE network = 'testnet' AND receiving_account = ? "
                    "AND (tx_hash = ? OR tx_lt = ?)", (receiver, p["tx_hash"], p["tx_lt"])).fetchone()[0] != 1:
        raise _refuse("provenance_conflict", "the receipt identity has more than one disposition")
    return {
        "version": PLAN_VERSION,
        "rule_version": RULE_VERSION,
        "observation_grace_seconds": OBSERVATION_GRACE_SECONDS,
        "scope": scope_text(payment_id, p["tx_lt"], code, p["amount_nano"]),
        "seller": {"id": p["seller_id"], "network": "testnet", "receiving_account": receiver},
        "payment": {"id": payment_id, "tx_hash": p["tx_hash"], "tx_lt": p["tx_lt"], "chain_time": p["chain_time"],
                    "observed_at": p["observed_at"], "amount_nano": str(p["amount_nano"]), "comment": p["comment"],
                    "classification": "late", "order_code": None, "referenced_code": code},
        "order": {"code": code, "seller_id": o["seller_id"], "customer_id": o["customer_id"],
                  "amount_nano": str(o["amount_nano"]), "created_at": o["created_at"],
                  "expires_at": o["expires_at"], "observation_deadline": deadline,
                  "expected": {"status": "expired", "paid_at": None, "cancelled_at": None,
                               "effective_credit_nano": "0"}},
        "provenance": {
            "disposition": {"id": d["id"], "batch_id": d["batch_id"], "batch_position": d["batch_position"],
                            "created_at": d["created_at"], "prev": [d["prev_tx_hash"], d["prev_tx_lt"]]},
            "evidence": {"id": e["id"], "evidence_digest": e["evidence_digest"], "raw_sha256": e["raw_sha256"],
                         "projection_sha256": e["projection_sha256"], "provider": e["provider"],
                         "endpoint": e["endpoint"], "first_fetched_at": e["first_fetched_at"], "simulated": False},
            "equivalent_evidence": variants,
            "assessment": {"id": s["id"], "assessment_digest": s["assessment_digest"]},
            "profile": profile,
            "batch": {"id": b["id"], "manifest_sha256": b["manifest_sha256"],
                      "expected": [b["expected_tx_hash"], b["expected_tx_lt"]],
                      "head": [b["head_tx_hash"], b["head_tx_lt"]], "committed_at": b["committed_at"]},
        },
        "boundary": {"kind": pb["kind"], "head": [pb["head_tx_hash"], pb["head_tx_lt"]],
                     "boundary_digest": pb["boundary_digest"]},
        "journal": {"batches": chain},
        "checkpoint": {"tx_hash": checkpoint["tx_hash"], "tx_lt": checkpoint["tx_lt"]},
    }


def plan_digest(plan: dict) -> str:
    return history.digest_of(plan)


# ---------------------------------------------------------------------------
# Approval
# ---------------------------------------------------------------------------

def _canonical_ts(value: object, field: str) -> str:
    try:
        parsed = db.parse_external_ts(value)
    except ValueError:
        raise _refuse("approval_invalid", f"{field} must be an RFC 3339 UTC timestamp") from None
    text = db.format_ts(parsed)
    if value != text:
        raise _refuse("approval_invalid", f"{field} must be canonical UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    return text


def validate_approval(record: object) -> dict:
    """Strict approval document (exactly :data:`APPROVAL_FIELDS`)."""
    if not isinstance(record, dict) or set(record) != set(APPROVAL_FIELDS):
        raise _refuse("approval_invalid", f"approval must have exactly the fields {', '.join(APPROVAL_FIELDS)}")
    if record["version"] != APPROVAL_VERSION:
        raise _refuse("approval_invalid", "unsupported approval version")
    if not isinstance(record["plan_digest"], str) or not _HEX64.fullmatch(record["plan_digest"]):
        raise _refuse("approval_invalid", "plan_digest must be lowercase SHA-256 hex")
    pid = record["payment_id"]
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        raise _refuse("approval_invalid", "payment_id must be a positive integer")
    if not isinstance(record["order_code"], str) or not _CODE.fullmatch(record["order_code"]):
        raise _refuse("approval_invalid", "order_code must be a full order code")
    if not isinstance(record["scope"], str) or not 1 <= len(record["scope"]) <= 300:
        raise _refuse("approval_invalid", "scope must restate the plan scope")
    if not isinstance(record["operator"], str) or not _OPERATOR.fullmatch(record["operator"]):
        raise _refuse("approval_invalid", "operator must be an accountable identity (letters, digits, ._@:+-)")
    reason = record["reason"]
    if not isinstance(reason, str) or not 8 <= len(reason) <= 500 or not reason.isprintable() \
            or reason != reason.strip() or " ".join(reason.split()) != reason:
        raise _refuse("approval_invalid", "reason must be 8-500 printable characters, single-spaced")
    approved = _canonical_ts(record["approved_at"], "approved_at")
    deadline = _canonical_ts(record["deadline_at"], "deadline_at")
    if deadline <= approved:
        raise _refuse("approval_invalid", "deadline_at must be after approved_at")
    return {key: record[key] for key in APPROVAL_FIELDS}


def approval_record(plan: dict, *, operator: str, reason: str, approved_at: str, deadline_at: str) -> dict:
    """The approval document for ``plan`` (the deadline is always explicit; no default)."""
    return validate_approval({
        "version": APPROVAL_VERSION, "plan_digest": plan_digest(plan), "payment_id": plan["payment"]["id"],
        "order_code": plan["order"]["code"], "scope": plan["scope"], "operator": operator, "reason": reason,
        "approved_at": approved_at, "deadline_at": deadline_at})


def approval_digest(record: dict) -> str:
    return history.digest_of({key: record[key] for key in APPROVAL_FIELDS})


def correction_digest(record: dict) -> str:
    return history.digest_of({key: record[key] for key in CORRECTION_COLUMNS})


# ---------------------------------------------------------------------------
# Apply (inside the caller's BEGIN IMMEDIATE transaction)
# ---------------------------------------------------------------------------

def _invariants(conn: Any) -> dict:
    """Everything the correction must leave unchanged."""
    count, ledger, checkpoints = db._ledger_digest(conn)
    counts = {table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
              for table in ("history_evidence", "history_assessments", "history_batches", "history_dispositions",
                            "history_window_observations", "pre_boundary_evidence", "provisioning_boundary",
                            "delayed_confirmations", "history_profile_approvals")}
    boundaries = [tuple(r) for r in conn.execute("SELECT id, boundary_digest FROM provisioning_boundary ORDER BY id")]
    return {"payments": count, "ledger": ledger, "checkpoints": checkpoints, "counts": counts,
            "boundaries": boundaries}


def _stored_approval_dict(row: Any) -> dict:
    return {"version": row["approval_version"], "plan_digest": row["plan_digest"], "payment_id": row["payment_id"],
            "order_code": row["order_code"], "scope": row["scope"], "operator": row["operator"],
            "reason": row["reason"], "approved_at": row["approved_at"], "deadline_at": row["deadline_at"]}


def _result(status: str, correction: Any) -> dict:
    return {"status": status, "correction_id": correction["id"], "payment_id": correction["payment_id"],
            "order_code": correction["order_code"], "amount_nano": str(correction["amount_nano"]),
            "corrected_at": correction["corrected_at"], "plan_digest": correction["plan_digest"],
            "approval_digest": correction["approval_digest"], "correction_digest": correction["correction_digest"]}


def apply(conn: Any, approval: object, *, acknowledged_plan_digest: object, acknowledged_approval_digest: object,
          now: str, fault: Callable[[str], None] | None = None) -> dict:
    """Apply (or verify the exact replay of) one approved correction. Caller owns the transaction."""
    hook = fault or (lambda stage: None)
    record = validate_approval(approval)
    digest = approval_digest(record)
    if acknowledged_approval_digest != digest:
        raise _refuse("approval_digest_mismatch", "the approval document does not hash to the acknowledged digest")
    if acknowledged_plan_digest != record["plan_digest"]:
        raise _refuse("plan_digest_mismatch", "the approval is not for the acknowledged plan digest")
    if conn.execute("PRAGMA user_version").fetchone()[0] != db.SCHEMA_VERSION:
        raise _refuse("unsupported_schema", f"apply requires schema v{db.SCHEMA_VERSION}; migrate offline first")

    # 1. An already applied approval: exact replay, verified, no writes or notifications.
    stored = conn.execute("SELECT * FROM allocation_correction_approvals WHERE approval_digest = ?",
                          (digest,)).fetchone()
    if stored is not None:
        if _stored_approval_dict(stored) != record:
            raise CorrectionIntegrityError("stored approval differs from its digest")
        correction = conn.execute("SELECT * FROM allocation_corrections WHERE approval_id = ?",
                                  (stored["id"],)).fetchone()
        if correction is None:
            raise CorrectionIntegrityError("stored approval has no correction")
        _verify_correction(conn, correction)
        return _result("replay", correction)

    # 2. A new approval for an already corrected receipt or order is a conflict.
    if conn.execute("SELECT 1 FROM allocation_corrections WHERE payment_id = ? OR order_code = ? OR plan_digest = ?",
                    (record["payment_id"], record["order_code"], record["plan_digest"])).fetchone() \
            or conn.execute("SELECT 1 FROM allocation_correction_approvals WHERE payment_id = ? OR order_code = ? "
                            "OR plan_digest = ?", (record["payment_id"], record["order_code"],
                                                   record["plan_digest"])).fetchone():
        raise _refuse("already_corrected", "this receipt or order was already corrected under another approval")

    # 3. Re-derive every fact under the write lock; any drift refuses.
    plan = build_plan(conn, record["payment_id"])
    if plan_digest(plan) != record["plan_digest"]:
        raise _refuse("plan_drift", "the database no longer matches the approved plan; re-plan and re-approve")
    if plan["order"]["code"] != record["order_code"] or plan["scope"] != record["scope"]:
        raise _refuse("scope_mismatch", "the approval scope does not restate the plan scope")

    # 4. Timing: observation <= approval <= now <= the explicitly approved deadline.
    observed = plan["payment"]["observed_at"]
    if record["approved_at"] < observed:
        raise _refuse("approval_before_observation", "the approval predates the recorded observation")
    if now < record["approved_at"]:
        raise _refuse("approval_not_yet_valid", "the approval time is in the future")
    if now > record["deadline_at"]:
        raise _refuse("approval_expired", "the approved execution deadline has passed; obtain a new approval")
    if now < observed:
        raise _refuse("timing_ineligible", "apply time precedes the recorded observation")

    before = _invariants(conn)
    cursor = conn.execute(
        "INSERT INTO allocation_correction_approvals (approval_version, plan_digest, payment_id, order_code, scope, "
        "operator, reason, approved_at, deadline_at, approval_digest) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (record["version"], record["plan_digest"], record["payment_id"], record["order_code"], record["scope"],
         record["operator"], record["reason"], record["approved_at"], record["deadline_at"], digest))
    approval_id = cursor.lastrowid
    hook("after_correction_approval")
    payment, order = plan["payment"], plan["order"]
    values = {
        "network": "testnet", "seller_id": plan["seller"]["id"], "receiving_account": plan["seller"]["receiving_account"],
        "payment_id": payment["id"], "tx_hash": payment["tx_hash"], "tx_lt": payment["tx_lt"],
        "order_code": order["code"], "disposition_id": plan["provenance"]["disposition"]["id"],
        "approval_id": approval_id, "amount_nano": int(payment["amount_nano"]), "chain_time": payment["chain_time"],
        "observed_at": observed, "order_created_at": order["created_at"], "order_expires_at": order["expires_at"],
        "approved_at": record["approved_at"], "deadline_at": record["deadline_at"], "corrected_at": now,
        "checkpoint_tx_hash": plan["checkpoint"]["tx_hash"], "checkpoint_tx_lt": plan["checkpoint"]["tx_lt"],
        "boundary_digest": plan["boundary"]["boundary_digest"], "plan_digest": record["plan_digest"],
        "approval_digest": digest, "rule_version": RULE_VERSION,
        "observation_grace_seconds": OBSERVATION_GRACE_SECONDS,
    }
    names = list(CORRECTION_COLUMNS) + ["correction_digest"]
    cursor = conn.execute(f"INSERT INTO allocation_corrections ({', '.join(names)}) "
                          f"VALUES ({', '.join('?' * len(names))})",
                          tuple(values[key] for key in CORRECTION_COLUMNS) + (correction_digest(values),))
    hook("after_correction")
    correction = conn.execute("SELECT * FROM allocation_corrections WHERE id = ?", (cursor.lastrowid,)).fetchone()
    _verify_correction(conn, correction)
    if _invariants(conn) != before:
        raise CorrectionIntegrityError("the correction changed ledger, journal, boundary or checkpoint content")
    hook("before_correction_commit")
    return _result("applied", correction)


# ---------------------------------------------------------------------------
# Verification (apply post-check, replay and startup)
# ---------------------------------------------------------------------------

def _verify_correction(conn: Any, c: Any) -> None:
    label = f"allocation correction {c['id']}"
    record = {key: c[key] for key in CORRECTION_COLUMNS}
    if correction_digest(record) != c["correction_digest"]:
        raise CorrectionIntegrityError(f"{label} digest mismatch")
    a = conn.execute("SELECT * FROM allocation_correction_approvals WHERE id = ?", (c["approval_id"],)).fetchone()
    if a is None:
        raise CorrectionIntegrityError(f"{label} has no approval")
    approval = _stored_approval_dict(a)
    if approval_digest(approval) != a["approval_digest"] or a["approval_digest"] != c["approval_digest"] \
            or (a["plan_digest"], a["payment_id"], a["order_code"], a["approved_at"], a["deadline_at"]) \
            != (c["plan_digest"], c["payment_id"], c["order_code"], c["approved_at"], c["deadline_at"]):
        raise CorrectionIntegrityError(f"{label} approval does not verify")
    p = conn.execute("SELECT * FROM payments WHERE id = ?", (c["payment_id"],)).fetchone()
    if p is None or (p["classification"], p["order_code"], p["referenced_code"]) != ("late", None, c["order_code"]) \
            or (p["network"], p["seller_id"], p["receiving_account"], p["tx_hash"], p["tx_lt"], p["amount_nano"],
                p["chain_time"], p["observed_at"]) != (c["network"], c["seller_id"], c["receiving_account"],
                                                       c["tx_hash"], c["tx_lt"], c["amount_nano"], c["chain_time"],
                                                       c["observed_at"]):
        raise CorrectionIntegrityError(f"{label} does not match its original late receipt")
    o = conn.execute("SELECT * FROM orders WHERE code = ?", (c["order_code"],)).fetchone()
    if o is None or (o["status"], o["paid_at"], o["cancelled_at"], o["amount_nano"], o["seller_id"],
                     o["created_at"], o["expires_at"]) != ("paid", c["corrected_at"], None, c["amount_nano"],
                                                           c["seller_id"], c["order_created_at"],
                                                           c["order_expires_at"]):
        raise CorrectionIntegrityError(f"{label} is not settled as exactly one coherent paid order")
    if conn.execute("SELECT 1 FROM payments WHERE order_code = ?", (c["order_code"],)).fetchone() \
            or conn.execute("SELECT 1 FROM delayed_confirmations WHERE order_code = ?", (c["order_code"],)).fetchone():
        raise CorrectionIntegrityError(f"{label} order has other credit")
    d = conn.execute("SELECT * FROM history_dispositions WHERE id = ?", (c["disposition_id"],)).fetchone()
    if d is None or (
        d["payment_id"], d["kind"], d["network"], d["seller_id"], d["receiving_account"],
        d["tx_hash"], d["tx_lt"], d["incoming_value_nano"],
    ) != (
        c["payment_id"], history.PAYMENT_RECORDED, c["network"], c["seller_id"], c["receiving_account"],
        c["tx_hash"], c["tx_lt"], str(c["amount_nano"]),
    ):
        raise CorrectionIntegrityError(f"{label} disposition link does not verify")
    if c["rule_version"] != RULE_VERSION or c["observation_grace_seconds"] != OBSERVATION_GRACE_SECONDS:
        raise CorrectionIntegrityError(f"{label} rule mismatch")
    try:
        evidence, _, _, batch = _verify_evidence(conn, d, p, c["receiving_account"])
        pb, chain, _ = _journal_coverage(conn, c["seller_id"], c["receiving_account"], p, batch["id"])
        _evidence_variants(conn, c["receiving_account"], p, evidence)
    except CorrectionRefused as exc:
        raise CorrectionIntegrityError(f"{label} provenance no longer verifies ({exc.reason_code})") from None
    if pb["boundary_digest"] != c["boundary_digest"] or not any(
        (tx_hash, tx_lt) == (c["checkpoint_tx_hash"], c["checkpoint_tx_lt"])
        and batch_id >= batch["id"]
        for batch_id, _, tx_hash, tx_lt in chain
    ):
        raise CorrectionIntegrityError(f"{label} original boundary or checkpoint is missing from verified history")


def verify_database(conn: Any) -> None:
    """Startup coherence: every correction links one approval, one late receipt and one paid order."""
    corrections = conn.execute("SELECT * FROM allocation_corrections ORDER BY id").fetchall()
    for c in corrections:
        _verify_correction(conn, c)
    approvals = conn.execute("SELECT count(*) FROM allocation_correction_approvals").fetchone()[0]
    if approvals != len(corrections):
        raise CorrectionIntegrityError("an approval exists without its correction")
    # A paid order is backed either by allocated ledger credit or by exactly one correction.
    for o in conn.execute("SELECT code, amount_nano FROM orders WHERE status = 'paid'").fetchall():
        credit = sum(r[0] for r in conn.execute("SELECT amount_nano FROM payments WHERE order_code = ?", (o["code"],)))
        corrected = conn.execute("SELECT count(*) FROM allocation_corrections WHERE order_code = ?",
                                 (o["code"],)).fetchone()[0]
        if (credit >= o["amount_nano"]) == (corrected == 1) or corrected > 1:
            raise CorrectionIntegrityError(f"paid order {o['code']} is not backed by exactly one source of credit")


def list_corrections(conn: Any, seller_id: int) -> list[dict]:
    return [{key: (str(r[key]) if key == "amount_nano" else r[key]) for key in r.keys()}
            for r in conn.execute("SELECT * FROM allocation_corrections WHERE seller_id = ? ORDER BY id",
                                  (seller_id,))]
