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


# Nonvacuous synthetic witnesses for repaired, tracked query files.
_CQ_PREFIXES = """
@prefix ex: <urn:cq:> .
@prefix tmf: <https://ontology.example.com/tmf/> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix evo: <https://ontology.example.com/evolution/> .
"""


def _cq_graph_and_query(filename, safe):
    from pathlib import Path
    from rdflib import Graph

    query = (Path(__file__).resolve().parent / "sparql" / filename).read_text(
        encoding="utf-8"
    )
    graph = Graph().parse(data=_CQ_PREFIXES + safe, format="turtle")
    assert len(graph) > 0
    assert list(graph.query(query)) == []
    return graph, query


@pytest.mark.parametrize("links", [
    "",
    "; prov:wasAttributedTo ex:agent",
    "; prov:wasGeneratedBy ex:activity",
    "; prov:wasGeneratedBy ex:unassociated ; prov:wasAttributedTo ex:agent",
])
def test_cq_cmp01_detects_each_missing_provenance_link(links):
    safe = """
        ex:activity prov:wasAssociatedWith ex:agent .
        ex:ok a tmf:ObservationRecord ; tmf:confidence_score 0.8 ;
            prov:wasGeneratedBy ex:activity ; prov:wasAttributedTo ex:agent .
        ex:low a tmf:ObservationRecord ; tmf:confidence_score 0.79 .
    """
    graph, query = _cq_graph_and_query("CQ-CMP-01-prov-chain-complete.sparql", safe)
    graph.parse(data=_CQ_PREFIXES +
                f"ex:bad a tmf:ObservationRecord ; tmf:confidence_score 0.8 {links} .",
                format="turtle")
    assert [(str(row.obs), str(row.confidence)) for row in graph.query(query)] == [
        ("urn:cq:bad", "0.8")
    ]


@pytest.mark.parametrize("value", [
    "",
    '; evo:candidateTurtle ""',
    '; evo:candidateTurtle "short"',
    '; evo:candidateTurtle "              "',
    "; evo:candidateTurtle ex:notATurtleLiteral",
])
def test_cq_evo02_detects_invalid_candidate_even_without_title(value):
    safe = """
        ex:ok a evo:EvolutionProposal ; evo:status "APPROVED" ; evo:title "ok" ;
            evo:candidateTurtle "<urn:s> <urn:p> <urn:o> ." .
        ex:draft a evo:EvolutionProposal ; evo:status "DRAFT" .
    """
    graph, query = _cq_graph_and_query("CQ-EVO-02-approved-turtle-valid.sparql", safe)
    graph.parse(data=_CQ_PREFIXES +
                f'ex:bad a evo:EvolutionProposal ; evo:status "APPROVED" {value} .',
                format="turtle")
    assert [str(row.proposal) for row in graph.query(query)] == ["urn:cq:bad"]

@pytest.mark.parametrize("value", [
    "",
    "; vec:owlClass ex:unresolvedLongClassName",
    '; vec:owlClass "urn:cq:ClassA"',
    "; vec:owlClass [ a owl:Class ]",
    "; vec:owlClass ex:notClass",
    "; vec:owlClass ex:rdfsClass",
    "; vec:owlClass ex:ClassA, ex:unresolvedLongClassName",
])
def test_cq_vec01_rejects_invalid_class_metadata(value):
    prefixes = """
        @prefix vec: <https://ontology.example.com/vector/> .
        @prefix owl: <http://www.w3.org/2002/07/owl#> .
        @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
    """
    safe = """
        ex:ClassA a owl:Class .
        ex:ClassB a owl:Class .
        ex:notClass a owl:ObjectProperty .
        ex:rdfsClass a rdfs:Class .
        ex:ok a vec:EmbeddingRecord ; vec:inIndex ex:index ;
            vec:owlClass ex:ClassA, ex:ClassB .
        ex:outside a vec:EmbeddingRecord .
    """
    graph, query = _cq_graph_and_query(
        "CQ-VEC-01-index-records-typed.sparql", prefixes + safe
    )
    graph.parse(
        data=_CQ_PREFIXES + prefixes +
        f"ex:bad a vec:EmbeddingRecord ; vec:inIndex ex:index {value} .",
        format="turtle",
    )
    assert [(str(row.record), str(row["index"])) for row in graph.query(query)] == [
        ("urn:cq:bad", "urn:cq:index")
    ]


@pytest.mark.parametrize("scenario", [
    "valid", "missing", "duplicate", "multi", "empty", "invalid-tier",
    "extension", "legacy",
])
def test_cq_rt01_materialized_registry_mapping_and_cardinality(scenario):
    from pathlib import Path
    from rdflib import Graph, Literal, Namespace, RDF

    query = (Path(__file__).resolve().parent / "sparql" /
             "CQ-RT-01-flavor-registry.sparql").read_text(encoding="utf-8")
    ent = Namespace("https://ontology.example.com/enterprise/")
    tmf = Namespace("https://ontology.example.com/tmf/")
    ex = Namespace("urn:cq:")
    names = ("network-ops", "billing", "compliance", "customer", "fault-management")
    graph = Graph()
    for name in names:
        subject = ex[name]
        graph.add((subject, RDF.type, ent.RuntimeFlavor))
        graph.add((subject, ent.hasName, Literal(name)))
        # Mirror the generated enterprise ABox: the row classification is
        # distinct from the runtime policy tier (billing is Confidential).
        graph.add((subject, ent.sensitivityTier, ent.Internal))
        graph.add((subject, ent.hasSensitivityTier,
                   Literal("Confidential" if name == "billing" else "Internal")))
        graph.add((subject, ent.hasOwlClasses, Literal('["Alarm"]')))
        graph.add((subject, ent.hasDbTables, Literal('["alarm"]')))

    if scenario == "missing":
        graph.remove((ex["billing"], ent.hasName, None))
    elif scenario == "duplicate":
        graph.add((ex.duplicate, RDF.type, ent.RuntimeFlavor))
        graph.add((ex.duplicate, ent.hasName, Literal("billing")))
    elif scenario == "multi":
        graph.add((ex["billing"], ent.hasName, Literal("customer")))
    elif scenario == "empty":
        graph.set((ex["billing"], ent.hasOwlClasses, Literal("[]")))
    elif scenario == "invalid-tier":
        graph.set((ex["billing"], ent.hasSensitivityTier, Literal("Unknown")))
    elif scenario == "extension":
        graph.add((ex.extension, RDF.type, ent.RuntimeFlavor))
        graph.add((ex.extension, ent.hasName, Literal("clinical-research")))
    elif scenario == "legacy":
        graph = Graph()
        graph.add((ex.legacy, RDF.type, tmf.RuntimeFlavor))
        graph.add((ex.legacy, tmf.sensitivityTier, Literal("Internal")))
        graph.add((ex.legacy, tmf.hasOwlClasses, Literal("Alarm")))
        graph.add((ex.legacy, tmf.hasDbTables, Literal("alarm")))

    actual = [(str(row.flavor), str(row.sensitivityTier)) for row in graph.query(query)]
    if scenario in ("valid", "extension"):
        assert len(actual) == 5
        assert set(actual) == {
            (str(ex[name]), "Confidential" if name == "billing" else "Internal")
            for name in names
        }
    elif scenario == "legacy":
        assert actual == [("urn:cq:legacy", "Internal")]
    else:
        assert actual == []


@pytest.mark.parametrize("cutoff,datatype,expected", [
    ("2026-01-01T00:00:00Z", "dateTime", {"before", "equal", "offset"}),
    ("2025-12-31T23:59:59Z", "dateTime", {"before"}),
    ("2025-12-31T00:00:00Z", "dateTime", set()),
    (None, None, {"before", "equal", "offset", "future"}),
    ("2026-01-01T00:00:00", "dateTime", set()),
    ("2026-01-01T00:00:00Z", "string", set()),
])
def test_cq_mem05_explicit_cutoff_and_current_invalidation(cutoff, datatype, expected):
    from pathlib import Path
    from rdflib import Graph, Literal, Namespace, RDF, XSD

    query = (Path(__file__).resolve().parent / "sparql" /
             "CQ-MEM-05-temporal-snapshot-correctness.sparql").read_text(encoding="utf-8")
    tmf = Namespace("https://ontology.example.com/tmf/")
    prov = Namespace("http://www.w3.org/ns/prov#")
    ex = Namespace("urn:cq:")
    graph = Graph()
    for name, stamp, kind in [
        ("before", "2025-12-31T23:59:59Z", XSD.dateTime),
        ("equal", "2026-01-01T00:00:00Z", XSD.dateTime),
        ("offset", "2025-12-31T19:00:00-05:00", XSD.dateTime),
        ("future", "2026-01-01T00:00:01Z", XSD.dateTime),
        ("invalidated", "2025-12-31T23:59:59Z", XSD.dateTime),
        ("naive", "2025-12-31T23:59:59", XSD.dateTime),
        ("string", "2025-12-31T23:59:59Z", XSD.string),
        ("missing", None, None),
    ]:
        record = ex[name]
        graph.add((record, RDF.type, tmf.ObservationRecord))
        graph.add((record, tmf.entity_iri, ex.entity))
        graph.add((record, tmf.derivation_method, Literal("MEASURED")))
        if stamp is not None:
            graph.add((record, prov.generatedAtTime, Literal(stamp, datatype=kind)))
    # Invalidation happens after the earlier cutoff, but the existing
    # runtime contract excludes all currently invalidated records.
    graph.add((ex.invalidated, prov.wasInvalidatedBy, ex.future))
    bindings = {} if cutoff is None else {"at": Literal(cutoff, datatype=XSD[datatype])}
    rows = list(graph.query(query, initBindings=bindings))
    assert len(rows) == len(expected)
    assert {row.record for row in rows} == {ex[name] for name in expected}
    assert all(row.entity == ex.entity and str(row.method) == "MEASURED" for row in rows)
    assert list(graph.query(query, initBindings=bindings)) == rows


def test_cq_mem05_no_timestamp_evidence():
    from pathlib import Path
    from rdflib import Graph, Literal, Namespace, RDF

    query = (Path(__file__).resolve().parent / "sparql" /
             "CQ-MEM-05-temporal-snapshot-correctness.sparql").read_text(encoding="utf-8")
    graph = Graph()
    assert list(graph.query(query)) == []
    tmf = Namespace("https://ontology.example.com/tmf/")
    ex = Namespace("urn:cq:")
    graph.add((ex.record, RDF.type, tmf.ObservationRecord))
    graph.add((ex.record, tmf.entity_iri, ex.entity))
    graph.add((ex.record, tmf.derivation_method, Literal("MEASURED")))
    assert list(graph.query(query)) == []


@pytest.mark.parametrize("scenario", [
    "missing-id", "missing-signature", "missing-hash", "blank-id",
    "short-signature", "padded-signature", "noncanonical-signature",
    "invalid-hash", "iri-signature", "language-hash", "mixed-signature",
    "conflicting-hash", "conflicting-id", "iri-id", "valid",
])
def test_cq_cmp03_bundle_metadata(scenario):
    from pathlib import Path
    from rdflib import Graph, Literal, Namespace, RDF

    query = (Path(__file__).resolve().parent / "sparql" /
             "CQ-CMP-03-bundles-signed-verifiable.sparql").read_text(encoding="utf-8")
    cmp = Namespace("https://ontology.example.com/compliance/")
    ex = Namespace("urn:cq:")
    graph = Graph()
    # Canonical 64-byte base64url encoding shape only, not a real signature.
    sig = Literal("A" * 86)
    digest = Literal("a" * 64)
    for bundle in (ex.ok, ex.candidate):
        graph.add((bundle, RDF.type, cmp.EvidenceBundle))
        graph.add((bundle, cmp.regulationId, Literal("reg-1")))
        graph.add((bundle, cmp.signature, sig))
        graph.add((bundle, cmp.sha256, digest))
    assert list(graph.query(query)) == []
    b = ex.candidate
    changes = {
        "missing-id": (cmp.regulationId, None),
        "missing-signature": (cmp.signature, None),
        "missing-hash": (cmp.sha256, None),
        "blank-id": (cmp.regulationId, Literal(" \t")),
        "short-signature": (cmp.signature, Literal("A" * 85)),
        "padded-signature": (cmp.signature, Literal("A" * 86 + "==")),
        "noncanonical-signature": (cmp.signature, Literal("A" * 85 + "B")),
        "invalid-hash": (cmp.sha256, Literal("z" * 64)),
        "iri-signature": (cmp.signature, ex.sig),
        "language-hash": (cmp.sha256, Literal("a" * 64, lang="en")),
        "iri-id": (cmp.regulationId, ex.reg),
    }
    if scenario in changes:
        prop, value = changes[scenario]
        graph.remove((b, prop, None))
        if value is not None:
            graph.add((b, prop, value))
    elif scenario == "mixed-signature":
        graph.add((b, cmp.signature, Literal("invalid")))
    elif scenario == "conflicting-hash":
        graph.add((b, cmp.sha256, Literal("b" * 64)))
    elif scenario == "conflicting-id":
        graph.add((b, cmp.regulationId, Literal("reg-2")))
    rows = list(graph.query(query))
    assert {row.bundle for row in rows} == (set() if scenario == "valid" else {b})
    assert list(graph.query(query)) == rows
