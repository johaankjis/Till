"""M13 B-3 (docs/91 §2.1): the production-shaped v5 -> v7 rehearsal runs offline and passes.

``tools/m7d_migration_rehearsal.py`` exports the M7D release (9ba6bda) with ``git archive`` into a temporary
directory, lets THAT code write and fill a schema v5 database, then migrates it with the current code and
checks digests, rows, readiness, audit, backup-check, M7D's refusal of v7 and the restore. Skipped only when
the M7D commit is not in this clone (e.g. a shallow checkout).
"""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("m7d_migration_rehearsal", BACKEND / "tools" / "m7d_migration_rehearsal.py")
rehearsal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rehearsal)


def _has_m7d() -> bool:
    r = subprocess.run(["git", "-C", str(rehearsal.REPO), "cat-file", "-e", rehearsal.M7D_SHA + "^{commit}"],
                       capture_output=True)
    return r.returncode == 0


pytestmark = pytest.mark.skipif(not _has_m7d(), reason="M7D commit 9ba6bda not available in this clone")


def test_m7d_written_v5_database_migrates_to_v7_with_identical_ledger_and_restores_into_m7d(tmp_path):
    status = subprocess.run(["git", "-C", str(rehearsal.REPO), "status", "--porcelain"], capture_output=True,
                            text=True).stdout
    facts = rehearsal.rehearse(tmp_path / "work")
    assert facts["result"] == "PASS"
    assert all(s == "PASS" for s, _ in facts["report"]) and len(facts["report"]) >= 20
    built = facts["m7d_build"]
    assert built["user_version"] == 5 and built["allocation_corrections"] == 1 and built["delayed_confirmations"] == 1
    assert sorted(built["orders"].values()) == ["cancelled", "expired", "paid", "paid", "paid", "paid"]
    assert facts["v7_ledger_digest"] == facts["v5_ledger_digest_m7d"]
    assert facts["migrate_stdout"].startswith("Schema v7 ready")
    assert facts["migrate_stdout"].count("(identical).") == 2
    assert "1\tactive\taudited\teligible\tpresent" in facts["diagnose_stderr"]
    assert facts["m7d_on_v7"]["opened"] is False and "unsupported schema version 7" in facts["m7d_on_v7"]["error"]
    assert facts["m7d_on_restored_v5"]["ledger_digest"] == facts["v5_ledger_digest_m7d"]
    assert facts["backup_check"]["exit"] == 3 and facts["backup_check_v7"]["exit"] == 0
    for name, count in facts["v5_row_counts"].items():   # row counts unchanged by the migration
        assert facts["v7_row_counts"][name] == count or name == "till_schema_meta"
    # Read-only on the repository: git archive wrote nothing into the working tree.
    assert subprocess.run(["git", "-C", str(rehearsal.REPO), "status", "--porcelain"], capture_output=True,
                          text=True).stdout == status


def test_a_wrong_source_commit_is_refused_before_anything_is_built(tmp_path):
    with pytest.raises(subprocess.CalledProcessError):
        rehearsal.rehearse(tmp_path / "work", sha="0" * 40)
