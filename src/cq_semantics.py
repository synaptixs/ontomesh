"""Conservative row-level CQ diagnostics; never replace the legacy ratchet.

A row count is not proof of population completeness, cryptographic validity,
or successful production execution. Zero violation rows are inconclusive
without independently verified scope and positive/negative witnesses.
"""
import csv
from pathlib import Path

# Reviewed against the query bodies and documented intent, not just headers.
EXPECTATIONS = {
    **{f"CQ-{i:03}": "required" for i in range(1, 8)},
    "CQ-008": "optional",
    **{f"CQ-{group}-{i:02}": "violation" for group in ("CMP", "EVO", "FED", "VEC")
       for i in range(1, 6)},
    **{f"CQ-MEM-{i:02}": "required" for i in range(1, 5)},
    "CQ-MEM-05": "unvalidated",  # no target-time constraint in the query
    "CQ-P2B-01": "optional",
    "CQ-P2B-02": "optional",
    "CQ-P2B-03": "required",
    **{f"CQ-RT-{i:02}": "required" for i in range(1, 4)},
    **{f"CQ-TMF{i}": "optional" for i in range(10, 14)},
}


def classify(cq_id: str, legacy_status: str, row_count: int) -> str:
    """Classify observed rows without treating absence as policy compliance."""
    expectation = EXPECTATIONS[cq_id]
    if type(row_count) is not int or row_count < 0:
        raise ValueError("invalid CQ row count")
    if legacy_status in ("ERROR", "SKIPPED"):
        return "ERROR"
    if legacy_status not in ("PASS", "FAIL"):
        raise ValueError("unknown legacy CQ status")
    if expectation == "unvalidated":
        return "INSUFFICIENT_EVIDENCE"
    if expectation == "violation":
        return "VIOLATION_FOUND" if row_count else "INSUFFICIENT_EVIDENCE"
    if row_count:
        return "RESULT_PRESENT"
    return "MISSING_REQUIRED_RESULTS" if expectation == "required" else "INSUFFICIENT_EVIDENCE"


def write_diagnostics(source: Path, destination: Path) -> list[dict]:
    """Require exactly the reviewed CQ inventory; retain every legacy outcome."""
    rows = []
    seen = set()
    with source.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            cq_id = row["cq_id"]
            if cq_id not in EXPECTATIONS or cq_id in seen:
                raise ValueError(f"unknown or duplicate CQ: {cq_id}")
            seen.add(cq_id)
            count = int(row["row_count"])
            rows.append({
                "cq_id": cq_id,
                "sparql_file": row["sparql_file"],
                "legacy_status": row["status"],
                "row_count": count,
                "expectation": EXPECTATIONS[cq_id],
                "diagnostic_status": classify(cq_id, row["status"], count),
            })
    if seen != set(EXPECTATIONS):
        raise ValueError(f"missing CQs: {sorted(set(EXPECTATIONS) - seen)}")
    rows.sort(key=lambda row: row["cq_id"])
    with destination.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return rows


def blocking_findings(rows: list[dict]) -> list[str]:
    """New additive gate: errors, unavailable queries and observed violations."""
    return [row["cq_id"] for row in rows
            if row["diagnostic_status"] in ("ERROR", "VIOLATION_FOUND")]
