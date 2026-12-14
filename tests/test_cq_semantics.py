"""Mandatory CQ diagnostics tests; fixtures are synthetic, not deployments."""
import csv
from collections import Counter

import pytest

from src.cq_semantics import EXPECTATIONS, blocking_findings, classify, write_diagnostics
from src.sparql_tester import _load_sparql_files


def test_reviewed_inventory_matches_all_query_files():
    ids = [q["id"] for q in _load_sparql_files()]
    assert len(ids) == len(set(ids)) == 43
    assert set(ids) == set(EXPECTATIONS)
    assert Counter(EXPECTATIONS.values()) == {
        "required": 15, "optional": 7, "violation": 20, "unvalidated": 1,
    }


@pytest.mark.parametrize("cq_id,status,count,expected", [
    ("CQ-FED-02", "PASS", 1, "VIOLATION_FOUND"),
    ("CQ-CMP-05", "FAIL", 0, "INSUFFICIENT_EVIDENCE"),
    ("CQ-FED-03", "PASS", 2, "VIOLATION_FOUND"),
    ("CQ-EVO-01", "FAIL", 1, "VIOLATION_FOUND"),
    ("CQ-EVO-01", "PASS", 0, "INSUFFICIENT_EVIDENCE"),
    ("CQ-008", "FAIL", 1, "RESULT_PRESENT"),
    ("CQ-008", "PASS", 0, "INSUFFICIENT_EVIDENCE"),
    ("CQ-001", "PASS", 6, "RESULT_PRESENT"),
    ("CQ-003", "FAIL", 0, "MISSING_REQUIRED_RESULTS"),
    ("CQ-MEM-05", "PASS", 1, "INSUFFICIENT_EVIDENCE"),
    ("CQ-MEM-05", "FAIL", 0, "INSUFFICIENT_EVIDENCE"),
    ("CQ-FED-02", "ERROR", 0, "ERROR"),
    ("CQ-FED-02", "SKIPPED", 0, "ERROR"),
])
def test_classification(cq_id, status, count, expected):
    assert classify(cq_id, status, count) == expected


@pytest.mark.parametrize("count", [-1, True, 1.5, "1"])
def test_invalid_count(count):
    with pytest.raises(ValueError, match="row count"):
        classify("CQ-001", "PASS", count)


def test_unknown_status_and_id():
    with pytest.raises(ValueError, match="legacy"):
        classify("CQ-001", "UNKNOWN", 0)
    with pytest.raises(KeyError):
        classify("CQ-UNKNOWN", "PASS", 0)


def _fixture(path, ids):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["cq_id", "sparql_file", "status", "row_count"])
        writer.writeheader()
        for cq_id in ids:
            writer.writerow({"cq_id": cq_id, "sparql_file": cq_id + ".sparql",
                             "status": "PASS" if cq_id == "CQ-FED-02" else "FAIL",
                             "row_count": 1 if cq_id == "CQ-FED-02" else 0})


def test_complete_deterministic_report_and_additive_gate(tmp_path):
    source, destination = tmp_path / "legacy.csv", tmp_path / "diagnostic.csv"
    _fixture(source, reversed(sorted(EXPECTATIONS)))
    before = source.read_bytes()
    rows = write_diagnostics(source, destination)
    assert source.read_bytes() == before
    assert [r["cq_id"] for r in rows] == sorted(EXPECTATIONS)
    assert len(rows) == 43
    assert blocking_findings(rows) == ["CQ-FED-02"]
    first = destination.read_bytes()
    _fixture(source, sorted(EXPECTATIONS))
    assert write_diagnostics(source, destination) == rows
    assert destination.read_bytes() == first
    with destination.open(newline="") as f:
        saved = {r["cq_id"]: r for r in csv.DictReader(f)}
    assert saved["CQ-FED-02"]["legacy_status"] == "PASS"
    assert saved["CQ-FED-02"]["diagnostic_status"] == "VIOLATION_FOUND"
    assert saved["CQ-CMP-05"]["diagnostic_status"] == "INSUFFICIENT_EVIDENCE"
    assert blocking_findings([{"cq_id": "x", "diagnostic_status": "ERROR"}]) == ["x"]
    assert blocking_findings([{"cq_id": "x", "diagnostic_status": "INSUFFICIENT_EVIDENCE"}]) == []


@pytest.mark.parametrize("ids,match", [
    (list(EXPECTATIONS)[:-1], "missing CQs"),
    (list(EXPECTATIONS) + ["CQ-001"], "duplicate CQ"),
    (list(EXPECTATIONS) + ["CQ-UNKNOWN"], "unknown or duplicate CQ"),
])
def test_inventory_fails_closed(tmp_path, ids, match):
    source, destination = tmp_path / "legacy.csv", tmp_path / "diagnostic.csv"
    _fixture(source, ids)
    with pytest.raises(ValueError, match=match):
        write_diagnostics(source, destination)
    assert not destination.exists()
