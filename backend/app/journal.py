"""Engine-side audited history journal operations (M6B, docs/34-35).

Called only by :class:`app.orders.OrderEngine` with its connection, inside its
lock and explicit transactions. Pure preparation (canonical evidence, profile
assessment, complete-manifest continuity) happens in :func:`prepare` from the
retained canonical bytes, so the engine never trusts a caller's verdict.

Nothing here performs I/O, approves a profile, skips a record or resets a
checkpoint. Evidence/assessment/observation rows deduplicate by deterministic
content digest; repeated identical failures therefore do not grow storage.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any

from . import db
from .contracts import Checkpoint, DomainError
from .history import (ASSESSOR_VERSION, ADAPTER_VERSION, ENCODING_VERSION, MAX_BATCH_BYTES,
                      PAYMENT_RECORDED, PROJECTION_VERSION, Evidence, EvidenceError, HistorySource,
                      HistoryWindow, ProfileRegistry, RowAssessment, assess_row, build_evidence,
                      canonical_text, contradictions, digest_of, projection, strict_json_loads,
                      window_problems)

MAX_WINDOW_ROWS = 10_000
MAX_MANIFEST_ENTRIES = 500


@dataclass(frozen=True)
class PreparedRow:
    index: int
    evidence: Evidence
    assessment: RowAssessment


@dataclass(frozen=True)
class Prepared:
    rows: tuple[PreparedRow, ...]
    anchor: Evidence | None
    problems: tuple[tuple[str, str], ...]
    aggregate_bytes: int

    @property
    def blocked_rows(self) -> tuple[PreparedRow, ...]:
        return tuple(r for r in self.rows if r.assessment.verdict != "eligible")


# ---------------------------------------------------------------------------
# Validation and preparation (no database access)
# ---------------------------------------------------------------------------

def validate_window(window: object) -> HistoryWindow:
    if not isinstance(window, HistoryWindow):
        raise DomainError("history window must be a HistoryWindow")
    if not isinstance(window.expected, Checkpoint) or not isinstance(window.head, Checkpoint):
        raise DomainError("history window checkpoints must be Checkpoint values")
    if not isinstance(window.rows, (tuple, list)):
        raise DomainError("history window rows must be a sequence")
    if len(window.rows) > MAX_WINDOW_ROWS:
        raise DomainError("history window exceeds the row bound")
    if not isinstance(window.source, HistorySource):
        raise DomainError("history window source must be a HistorySource")
    window.source.validate()
    if window.check_continue is not None and not callable(window.check_continue):
        raise DomainError("history continuation check must be callable")
    window.ensure_active()
    return window


def prepare(window: HistoryWindow, receiver: str, registry: ProfileRegistry) -> Prepared:
    problems = list(window_problems(tuple(window.rows), receiver, window.expected, window.head,
                                    window.anchor))
    prepared: list[PreparedRow] = []
    aggregate = 0
    for index, row in enumerate(window.rows):
        window.ensure_active()
        evidence = build_evidence(row, window.source, receiver)
        aggregate += evidence.raw_bytes
        if evidence.error is not None:
            code = evidence.error.split(":")[0]
            problems.append((code, f"record {index}: {evidence.error}"))
            assessment = RowAssessment("blocked", code, evidence.error[:300])
        else:
            try:
                # Assess exactly the retained canonical bytes, not the caller's object.
                assessment = assess_row(strict_json_loads(evidence.raw_text), receiver, registry)
                if assessment.payment is not None:
                    # Fetch time is observation metadata only (the engine stores processing time).
                    assessment = replace(assessment, payment=replace(
                        assessment.payment, observed_at=window.source.fetched_at))
            except EvidenceError as exc:
                assessment = RowAssessment("blocked", "evidence_unencodable", str(exc)[:300])
        prepared.append(PreparedRow(index, evidence, assessment))
    if aggregate > MAX_BATCH_BYTES:
        problems.append(("evidence_batch_too_large",
                         f"captured batch has {aggregate} canonical bytes (limit {MAX_BATCH_BYTES})"))
    anchor = None
    if window.anchor is not None:
        anchor = build_evidence(window.anchor, window.source, receiver)
        if anchor.error is not None:
            anchor = None
    return Prepared(tuple(prepared), anchor, tuple(problems), aggregate)


def batch_manifest(window: HistoryWindow, receiver: str, prepared: Prepared) -> dict:
    return {
        "version": 1, "assessor": ASSESSOR_VERSION, "seller_id": window.seller_id, "receiver": receiver,
        "expected": [window.expected.tx_hash, window.expected.tx_lt],
        "head": [window.head.tx_hash, window.head.tx_lt],
        "source": {"provider": window.source.provider, "endpoint": window.source.endpoint,
                   "simulated": window.source.simulated},
        "members": [[r.evidence.identity[0], r.evidence.identity[1], r.evidence.evidence_digest,
                     assessment_digest(r.evidence, r.assessment), r.assessment.kind,
                     str(r.assessment.value_nano)] for r in prepared.rows],
    }


def assessment_digest(evidence: Evidence, assessment: RowAssessment) -> str:
    return digest_of({
        "evidence": evidence.evidence_digest, "assessor": ASSESSOR_VERSION, "verdict": assessment.verdict,
        "reason": assessment.reason_code, "explanation": assessment.explanation,
        "support": [list(item) for item in assessment.support],
        "approval": None if assessment.profile is None else assessment.profile.approval_digest,
        "kind": assessment.kind,
        "value": None if assessment.value_nano is None else str(assessment.value_nano),
    })


# ---------------------------------------------------------------------------
# Profile approvals (provenance)
# ---------------------------------------------------------------------------

def ensure_approvals(conn: Any, registry: ProfileRegistry, now: str) -> dict[tuple[str, int], int]:
    """Record the registry's approval provenance; refuse any mismatch or mixing."""
    if not registry.synthetic and conn.execute(
            "SELECT 1 FROM history_profile_approvals WHERE synthetic = 1").fetchone():
        raise db.SchemaError("synthetic test history profiles are present; refusing production use")
    ids: dict[tuple[str, int], int] = {}
    for profile in registry.profiles:
        record = profile.approval_record()
        fixtures = canonical_text(record["fixture_refs"])
        row = conn.execute("SELECT * FROM history_profile_approvals WHERE profile_id = ? AND profile_version = ?",
                           (profile.profile_id, profile.version)).fetchone()
        expected = (profile.disposition_kind, profile.validator_version, profile.validator_digest,
                    profile.rule_text, profile.reason_code, fixtures, profile.approval_provenance,
                    int(profile.synthetic), profile.approval_digest)
        if row is None:
            cursor = conn.execute(
                "INSERT INTO history_profile_approvals (profile_id, profile_version, disposition_kind, "
                "validator_version, validator_digest, rule_text, reason_code, fixture_refs_json, "
                "approval_provenance, synthetic, approval_digest, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (profile.profile_id, profile.version) + expected + (now,))
            ids[(profile.profile_id, profile.version)] = cursor.lastrowid
            continue
        stored = (row["disposition_kind"], row["validator_version"], row["validator_digest"], row["rule_text"],
                  row["reason_code"], row["fixture_refs_json"], row["approval_provenance"], row["synthetic"],
                  row["approval_digest"])
        if stored != expected:
            raise db.SchemaError(f"history profile {profile.profile_id}.v{profile.version} provenance mismatch; "
                                 "a changed validator requires a new reviewed profile version")
        ids[(profile.profile_id, profile.version)] = row["id"]
    return ids


# ---------------------------------------------------------------------------
# Append-only storage with digest deduplication
# ---------------------------------------------------------------------------

def store_evidence(conn: Any, sid: int, receiver: str, source: HistorySource, evidence: Evidence,
                   now: str) -> int:
    row = conn.execute("SELECT id FROM history_evidence WHERE evidence_digest = ?",
                       (evidence.evidence_digest,)).fetchone()
    if row is not None:
        return row["id"]
    identity = evidence.identity or (None, None)
    predecessor = evidence.predecessor or (None, None)
    cursor = conn.execute(
        "INSERT INTO history_evidence (network, seller_id, receiving_account, provider, endpoint, simulated, "
        "first_fetched_at, tx_hash, tx_lt, prev_tx_hash, prev_tx_lt, encoding_version, raw_json, raw_bytes, "
        "raw_sha256, projection_version, projection_json, projection_sha256, adapter_version, evidence_digest) "
        "VALUES ('testnet', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (sid, receiver, source.provider, source.endpoint, int(source.simulated),
         db.format_ts(db.parse_external_ts(source.fetched_at)), identity[0], identity[1],
         predecessor[0], predecessor[1], ENCODING_VERSION, evidence.raw_text, evidence.raw_bytes,
         evidence.raw_sha256, PROJECTION_VERSION, evidence.projection_text, evidence.projection_sha256,
         ADAPTER_VERSION, evidence.evidence_digest))
    return cursor.lastrowid


def store_assessment(conn: Any, evidence_id: int, evidence: Evidence, assessment: RowAssessment,
                     approvals: dict[tuple[str, int], int], now: str) -> int:
    digest = assessment_digest(evidence, assessment)
    row = conn.execute("SELECT id FROM history_assessments WHERE assessment_digest = ?", (digest,)).fetchone()
    if row is not None:
        return row["id"]
    approval_id = None
    if assessment.profile is not None:
        approval_id = approvals[(assessment.profile.profile_id, assessment.profile.version)]
    cursor = conn.execute(
        "INSERT INTO history_assessments (evidence_id, assessor_version, verdict, reason_code, explanation, "
        "support_json, profile_approval_id, disposition_kind, incoming_value_nano, assessment_digest, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (evidence_id, ASSESSOR_VERSION, assessment.verdict, assessment.reason_code[:64],
         assessment.explanation[:300] or "no explanation", canonical_text([list(s) for s in assessment.support]),
         approval_id, assessment.kind,
         None if assessment.value_nano is None else str(assessment.value_nano), digest, now))
    return cursor.lastrowid


def store_observation(conn: Any, sid: int, receiver: str, expected: Checkpoint, reason_code: str,
                      explanation: str, entries: list, now: str) -> int:
    truncated = max(0, len(entries) - MAX_MANIFEST_ENTRIES)
    manifest = {"entries": entries[:MAX_MANIFEST_ENTRIES], "truncated": truncated}
    manifest_text = canonical_text(manifest)
    manifest_sha = digest_of(manifest)
    digest = digest_of({"seller": sid, "receiver": receiver, "expected": [expected.tx_hash, expected.tx_lt],
                        "reason": reason_code, "explanation": explanation, "manifest": manifest_sha})
    row = conn.execute("SELECT id FROM history_window_observations WHERE observation_digest = ?",
                       (digest,)).fetchone()
    if row is not None:
        return row["id"]
    cursor = conn.execute(
        "INSERT INTO history_window_observations (network, seller_id, receiving_account, expected_tx_hash, "
        "expected_tx_lt, reason_code, explanation, manifest_json, manifest_sha256, observation_digest, "
        "first_observed_at) VALUES ('testnet', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (sid, receiver, expected.tx_hash, expected.tx_lt, reason_code[:64], explanation[:300] or reason_code,
         manifest_text, manifest_sha, digest, now))
    return cursor.lastrowid


def manifest_entry(index: int, evidence: Evidence, assessment: RowAssessment | None) -> list:
    return [index, list(evidence.identity) if evidence.identity else None, evidence.raw_sha256,
            evidence.raw_bytes, evidence.evidence_digest,
            None if assessment is None else assessment.verdict,
            None if assessment is None else assessment.reason_code]


# ---------------------------------------------------------------------------
# Conflict detection (identity guards across journal and payment ledger)
# ---------------------------------------------------------------------------

def _projection(text: str) -> list:
    return strict_json_loads(text)


def _evidence_variants(conn: Any, receiver: str, identity: tuple[str, str]) -> list:
    return conn.execute(
        "SELECT id, tx_hash, tx_lt, projection_json, evidence_digest FROM history_evidence "
        "WHERE network = 'testnet' AND receiving_account = ? AND (tx_hash = ? OR tx_lt = ?)",
        (receiver, identity[0], identity[1])).fetchall()


def is_pre_boundary(conn: Any, receiver: str, identity: tuple[str, str] | None) -> bool:
    """True when ``identity`` lies at/before the receiver's provisioning boundary head
    or matches any retained pre-boundary identity (M6D; the same rule the v3 SQL
    triggers enforce, with length-then-lexicographic decimal LT comparison)."""
    if identity is None:
        return False
    tx_hash, tx_lt = identity
    return conn.execute(
        "SELECT 1 WHERE EXISTS (SELECT 1 FROM provisioning_boundary b WHERE b.network = 'testnet' "
        "AND b.receiving_account = :r AND b.head_tx_lt IS NOT NULL AND (length(:lt) < length(b.head_tx_lt) "
        "OR (length(:lt) = length(b.head_tx_lt) AND :lt <= b.head_tx_lt))) "
        "OR EXISTS (SELECT 1 FROM pre_boundary_evidence e WHERE e.receiving_account = :r "
        "AND (e.tx_hash = lower(:h) OR e.tx_lt = :lt))",
        {"r": receiver, "lt": tx_lt, "h": tx_hash}).fetchone() is not None


def _pre_boundary_anchor_conflicts(conn: Any, receiver: str, anchor: Evidence) -> list[tuple[str, str]]:
    """Compare a refetched boundary-head anchor with its retained pre-boundary evidence."""
    label = f"checkpoint lt {anchor.identity[1]} hash {anchor.identity[0]}"
    rows = conn.execute("SELECT tx_hash, tx_lt, raw_json FROM pre_boundary_evidence WHERE receiving_account = ? "
                        "AND (tx_hash = ? OR tx_lt = ?)", (receiver,) + anchor.identity).fetchall()
    conflicts = []
    for row in rows:
        if (row["tx_hash"], row["tx_lt"]) != anchor.identity:
            conflicts.append(("anchor_conflict", f"{label} collides with pre-boundary evidence"))
            continue
        stored = canonical_text(projection(strict_json_loads(row["raw_json"])))
        paths = contradictions(_projection(stored), _projection(anchor.projection_text))
        if paths:
            conflicts.append(("anchor_conflict",
                              f"{label} contradicts retained pre-boundary evidence at {','.join(paths)}"))
    return conflicts


def find_conflicts(conn: Any, receiver: str, prepared: Prepared) -> list[tuple[str, str]]:
    conflicts: list[tuple[str, str]] = []
    for item in prepared.rows:
        evidence = item.evidence
        if evidence.identity is None or evidence.projection_text is None:
            continue
        tx_hash, tx_lt = evidence.identity
        label = f"lt {tx_lt} hash {tx_hash}"
        if is_pre_boundary(conn, receiver, evidence.identity):
            conflicts.append(("pre_boundary_identity",
                              f"{label} is pre-boundary history; it can never be disposed or credited"))
            continue
        if conn.execute("SELECT 1 FROM history_dispositions WHERE network = 'testnet' AND receiving_account = ? "
                        "AND (tx_hash = ? OR tx_lt = ?)", (receiver, tx_hash, tx_lt)).fetchone():
            conflicts.append(("identity_already_disposed", f"{label} already has a committed disposition"))
        for payment in conn.execute("SELECT * FROM payments WHERE network = 'testnet' AND receiving_account = ? "
                                    "AND (tx_hash = ? OR tx_lt = ?)", (receiver, tx_hash, tx_lt)):
            if (payment["tx_hash"], payment["tx_lt"]) != (tx_hash, tx_lt):
                conflicts.append(("ledger_identity_collision", f"{label} collides with a ledger hash/LT"))
            elif item.assessment.kind == "verified_non_credit":
                conflicts.append(("payment_non_credit_conflict", f"{label} is a recorded payment"))
            elif item.assessment.kind == PAYMENT_RECORDED:
                obs = item.assessment.payment
                if (payment["amount_nano"], payment["comment"]) != (obs.amount_nano, obs.comment) or \
                        payment["chain_time"] != db.format_ts(db.parse_external_ts(obs.chain_time)):
                    conflicts.append(("ledger_content_conflict", f"{label} differs from its ledger entry"))
        mine = _projection(evidence.projection_text)
        for variant in _evidence_variants(conn, receiver, evidence.identity):
            if variant["evidence_digest"] == evidence.evidence_digest:
                continue
            if (variant["tx_hash"], variant["tx_lt"]) != (tx_hash, tx_lt):
                conflicts.append(("evidence_identity_collision", f"{label} collides with retained evidence"))
                continue
            paths = contradictions(_projection(variant["projection_json"]), mine)
            if paths:
                conflicts.append(("evidence_fact_conflict",
                                  f"{label} contradicts retained evidence {variant['id']} at {','.join(paths)}"))
    anchor = prepared.anchor
    if anchor is not None and anchor.identity is not None and anchor.projection_text is not None:
        conflicts.extend(_pre_boundary_anchor_conflicts(conn, receiver, anchor))
    if anchor is not None and anchor.identity is not None and anchor.projection_text is not None:
        mine = _projection(anchor.projection_text)
        label = f"checkpoint lt {anchor.identity[1]} hash {anchor.identity[0]}"
        for variant in _evidence_variants(conn, receiver, anchor.identity):
            if variant["evidence_digest"] == anchor.evidence_digest:
                continue
            if (variant["tx_hash"], variant["tx_lt"]) != anchor.identity:
                conflicts.append(("anchor_conflict", f"{label} collides with retained evidence"))
                continue
            paths = contradictions(_projection(variant["projection_json"]), mine)
            if paths:
                conflicts.append(("anchor_conflict", f"{label} contradicts retained evidence at {','.join(paths)}"))
        value = dict(mine).get("in_msg.value")
        for payment in conn.execute("SELECT tx_hash, tx_lt, amount_nano FROM payments WHERE network = 'testnet' "
                                    "AND receiving_account = ? AND (tx_hash = ? OR tx_lt = ?)",
                                    (receiver,) + anchor.identity):
            if (payment["tx_hash"], payment["tx_lt"]) != anchor.identity:
                conflicts.append(("anchor_conflict", f"{label} collides with a ledger identity"))
            elif isinstance(value, str) and value != str(payment["amount_nano"]):
                conflicts.append(("anchor_conflict", f"{label} reports a different value than its ledger entry"))
        disposed = conn.execute("SELECT kind FROM history_dispositions WHERE network = 'testnet' AND "
                                "receiving_account = ? AND tx_hash = ? AND tx_lt = ?",
                                (receiver,) + anchor.identity).fetchone()
        if disposed is not None and disposed["kind"] == "verified_non_credit" and isinstance(value, str) \
                and value != "0":
            conflicts.append(("anchor_conflict", f"{label} now reports value for a committed non-credit record"))
    return conflicts


def batch_exists(conn: Any, sid: int, manifest_sha: str) -> bool:
    return conn.execute("SELECT 1 FROM history_batches WHERE seller_id = ? AND manifest_sha256 = ?",
                        (sid, manifest_sha)).fetchone() is not None


def audit_summary(conn: Any, sid: int) -> dict:
    """Read-only, redacted journal summary: counts, reason codes and evidence IDs only."""
    def count(sql: str, *params: Any) -> int:
        return conn.execute(sql, params).fetchone()[0]
    boundary = conn.execute("SELECT origin, migrated_at, payment_count, ledger_digest, boundary_digest "
                            "FROM legacy_audit_boundary").fetchone()
    blocked = conn.execute(
        "SELECT s.reason_code, s.evidence_id, e.tx_lt FROM history_assessments s "
        "JOIN history_evidence e ON e.id = s.evidence_id WHERE e.seller_id = ? AND s.verdict = 'blocked' "
        "ORDER BY s.id DESC LIMIT 20", (sid,)).fetchall()
    observations = conn.execute("SELECT id, reason_code FROM history_window_observations WHERE seller_id = ? "
                                "ORDER BY id DESC LIMIT 20", (sid,)).fetchall()
    from .boundary import summary as boundary_summary
    return {
        "legacy_boundary": dict(boundary) if boundary is not None else None,
        "provisioning_boundary": boundary_summary(conn, sid),
        "evidence": count("SELECT count(*) FROM history_evidence WHERE seller_id = ?", sid),
        "assessments_blocked": count("SELECT count(*) FROM history_assessments s JOIN history_evidence e "
                                     "ON e.id = s.evidence_id WHERE e.seller_id = ? AND verdict = 'blocked'", sid),
        "assessments_eligible": count("SELECT count(*) FROM history_assessments s JOIN history_evidence e "
                                      "ON e.id = s.evidence_id WHERE e.seller_id = ? AND verdict = 'eligible'", sid),
        "observations": count("SELECT count(*) FROM history_window_observations WHERE seller_id = ?", sid),
        "batches": count("SELECT count(*) FROM history_batches WHERE seller_id = ?", sid),
        "payment_dispositions": count("SELECT count(*) FROM history_dispositions WHERE seller_id = ? "
                                      "AND kind = 'payment_recorded'", sid),
        "non_credit_dispositions": count("SELECT count(*) FROM history_dispositions WHERE seller_id = ? "
                                         "AND kind = 'verified_non_credit'", sid),
        "recent_blocked": [{"reason_code": r["reason_code"], "evidence_id": r["evidence_id"], "tx_lt": r["tx_lt"]}
                           for r in blocked],
        "recent_observations": [{"observation_id": r["id"], "reason_code": r["reason_code"]}
                                for r in observations],
    }


def json_text(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"))
