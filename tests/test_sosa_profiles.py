"""Strict application-profile tests. Synthetic fixtures only; no network."""

from dataclasses import replace
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from hypothesis import given, strategies as st
from owlrl import DeductiveClosure, OWLRL_Semantics
from pyshacl import validate
from rdflib import Graph, Namespace, Literal, URIRef
from rdflib.namespace import RDF, OWL, SKOS, XSD, PROV

from src.sosa_profile import ENT, SID, SOSA, SSN, DISCOVERY_RULES, export_profile
from src.sosa_projection import DQV, TIME, LOCAL, ObservationEvidence, project_observation, collect_observations

EX = Namespace("https://example.org/synthetic-sosa/")
NOW = datetime(2026, 12, 13, 15, tzinfo=timezone.utc)

LEGACY = {
    (ENT.ObservationRecord, OWL.equivalentClass, SOSA.Observation),
    (ENT.PerformanceIndicator, OWL.equivalentClass, SOSA.Observation),
    (ENT.Resource, SKOS.closeMatch, SOSA.FeatureOfInterest),
    (SID.NetworkFunction, SKOS.closeMatch, SOSA.FeatureOfInterest),
    (ENT.Agent, SKOS.closeMatch, SOSA.Sensor),
    (ENT.ServiceQualityReport, SKOS.closeMatch, SOSA.Result),
    (ENT.DriftObservation, OWL.equivalentClass, SOSA.Observation),
    (ENT.NetworkSliceProfile, SKOS.closeMatch, SSN.System),
    (ENT.hasConfidenceScore, SKOS.closeMatch, SOSA.resultQuality),
    (ENT.hasObservedAt, OWL.equivalentProperty, SOSA.resultTime),
    (ENT.recordedBy, OWL.equivalentProperty, SOSA.madeBySensor),
    (ENT.refersToResource, OWL.equivalentProperty, SOSA.hasFeatureOfInterest),
}

SHAPES = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix sosa: <http://www.w3.org/ns/sosa/> .
@prefix dqv: <http://www.w3.org/ns/dqv#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix local: <https://ontology.example.com/enterprise/sosa-projection/> .
@prefix ex: <https://example.org/synthetic-sosa/> .
ex:ObservationShape a sh:NodeShape ; sh:targetClass sosa:Observation ;
  sh:property [ sh:path sosa:hasFeatureOfInterest ; sh:minCount 1 ; sh:maxCount 1 ; sh:nodeKind sh:IRI ] ;
  sh:property [ sh:path sosa:observedProperty ; sh:minCount 1 ; sh:maxCount 1 ; sh:class sosa:Property ] ;
  sh:property [ sh:path sosa:madeBySensor ; sh:minCount 1 ; sh:maxCount 1 ; sh:class sosa:Sensor ] ;
  sh:property [ sh:path sosa:usedProcedure ; sh:minCount 1 ; sh:maxCount 1 ; sh:class sosa:ObservingProcedure ] ;
  sh:property [ sh:path sosa:hasSimpleResult ; sh:minCount 1 ; sh:maxCount 1 ; sh:datatype xsd:decimal ] ;
  sh:property [ sh:path sosa:hasResult ; sh:maxCount 0 ] ;
  sh:property [ sh:path sosa:resultTime ; sh:minCount 1 ; sh:maxCount 1 ; sh:datatype xsd:dateTime ] ;
  sh:property [ sh:path local:resultUnit ; sh:minCount 1 ; sh:maxCount 1 ; sh:nodeKind sh:IRI ] ;
  sh:property [ sh:path local:sourceRecord ; sh:minCount 1 ; sh:maxCount 1 ; sh:nodeKind sh:IRI ] ;
  sh:property [ sh:path local:sourceSnapshot ; sh:minCount 1 ; sh:maxCount 1 ; sh:nodeKind sh:IRI ] ;
  sh:property [ sh:path sosa:resultQuality ; sh:nodeKind sh:IRI ; sh:node ex:QualityShape ] ;
  sh:sparql [ sh:message "Quality must refer back to the same observation" ;
    sh:select \"SELECT $this WHERE { $this <http://www.w3.org/ns/sosa/resultQuality> ?q . FILTER NOT EXISTS { ?q <http://www.w3.org/ns/sosa/qualityOf> $this } }\" ] .
ex:QualityShape a sh:NodeShape ; sh:targetObjectsOf sosa:resultQuality ;
  sh:class dqv:QualityMeasurement ;
  sh:property [ sh:path dqv:value ; sh:minCount 1 ; sh:maxCount 1 ; sh:datatype xsd:decimal ; sh:minInclusive 0.0 ; sh:maxInclusive 1.0 ] ;
  sh:property [ sh:path dqv:isMeasurementOf ; sh:minCount 1 ; sh:maxCount 1 ; sh:class dqv:Metric ] ;
  sh:property [ sh:path local:confidenceMethod ; sh:minCount 1 ; sh:maxCount 1 ; sh:datatype xsd:string ; sh:minLength 1 ] ;
  sh:property [ sh:path sosa:qualityOf ; sh:minCount 1 ; sh:maxCount 1 ; sh:class sosa:Observation ] .
ex:CollectionShape a sh:NodeShape ; sh:targetClass sosa:ObservationCollection ;
  sh:property [ sh:path sosa:hasMember ; sh:minCount 1 ; sh:class sosa:Observation ] .
"""


def evidence(**kw):
    base = ObservationEvidence(str(EX.record), "execution-1", str(EX.snapshot),
                               str(EX.feature), str(EX.latency), str(EX.sensor),
                               str(EX.procedure), Decimal("0"), str(EX.ms), NOW)
    return replace(base, **kw)


def quality_evidence(**kw):
    return replace(evidence(confidence=Decimal("0.92"), confidence_metric=str(EX.metric),
                            confidence_method="synthetic calibration"), **kw)


def only_obs(graph):
    obs, = graph.subjects(RDF.type, SOSA.Observation)
    return obs


def conforms(graph):
    ok, _, report = validate(graph, shacl_graph=Graph().parse(data=SHAPES, format="turtle"),
                             inference="none", do_owl_imports=False)
    return bool(ok), str(report)


def source_files(path):
    path.mkdir()
    graph = Graph()
    for local, _ in DISCOVERY_RULES:
        graph.add((local, RDF.type, OWL.Class))
    graph.serialize(path / "enterprise.ttl", format="turtle")
    # Intentionally unsafe legacy input, which must never be loaded.
    (path / "alignment.ttl").write_text("not Turtle", encoding="utf-8")


def test_profile_export_deterministic_and_separate(tmp_path):
    source = tmp_path / "source"
    source_files(source)
    before = (source / "enterprise.ttl").read_bytes()
    a, b = tmp_path / "a", tmp_path / "b"
    manifest = export_profile(source, a)
    assert export_profile(source, b) == manifest
    for name in ("alignment-sosa2023.ttl", "discovery-sosa2023.ttl", "manifest.json"):
        assert (a / name).read_bytes() == (b / name).read_bytes()
    assert (source / "enterprise.ttl").read_bytes() == before
    assert manifest["legacy_alignment_loaded"] is False
    assert manifest["conformance"] == "not evaluated"
    assert manifest["vocabulary_module_lock"] == "pending"
    assert "alignment.ttl" not in manifest["source_sha256"]
    assert set(Graph().parse(a / "discovery-sosa2023.ttl", format="turtle")) == {
        (local, SKOS.closeMatch, external) for local, external in DISCOVERY_RULES
    }
    operational = Graph().parse(a / "alignment-sosa2023.ttl", format="turtle")
    for predicate in (OWL.equivalentClass, OWL.equivalentProperty, SKOS.closeMatch, OWL.imports):
        assert not list(operational.triples((None, predicate, None)))
    assert not list(operational.triples((None, None, SSN.System)))


@pytest.mark.parametrize("kind", ["missing", "wrong-type", "wrong-namespace"])
def test_resolver_rejects_unqualified_declarations(tmp_path, kind):
    source = tmp_path / "source"
    source.mkdir()
    g = Graph()
    if kind == "wrong-type":
        g.add((ENT.NetworkSliceProfile, RDF.type, OWL.DatatypeProperty))
    if kind == "wrong-namespace":
        g.add((SID.NetworkSliceProfile, RDF.type, OWL.Class))
    g.serialize(source / "enterprise.ttl", format="turtle")
    manifest = export_profile(source, tmp_path / "modern")
    assert str(ENT.NetworkSliceProfile) in manifest["discovery_missing"]
    assert not list(Graph().parse(tmp_path / "modern/discovery-sosa2023.ttl", format="turtle"))


@pytest.mark.parametrize("kind", ["same", "child", "parent", "nonempty", "missing", "malformed"])
def test_profile_fails_closed(tmp_path, kind):
    source = tmp_path / "source"
    source_files(source)
    output = tmp_path / "modern"
    if kind == "same":
        output = source
    elif kind == "child":
        output = source / "child"
    elif kind == "parent":
        output = tmp_path
    elif kind == "nonempty":
        output.mkdir()
        (output / "keep").write_text("keep")
    elif kind == "missing":
        (source / "enterprise.ttl").unlink()
    elif kind == "malformed":
        (source / "enterprise.ttl").write_text("broken RDF")
    with pytest.raises(Exception if kind == "malformed" else (ValueError, FileNotFoundError)):
        export_profile(source, output)
    assert not (output / "manifest.json").exists()


def test_generated_legacy_baseline():
    path = os.environ.get("ONTOMESH_SOSA_BASELINE")
    if not path:
        pytest.skip("set ONTOMESH_SOSA_BASELINE to the generated ontology directory")
    source = Path(path)
    g = Graph().parse(source / "alignment.ttl", format="turtle")
    actual = {(s,p,o) for s,p,o in g if str(o).startswith((str(SOSA),str(SSN)))}
    assert actual == LEGACY
    with TemporaryDirectory() as d:
        output = Path(d) / "modern"
        manifest = export_profile(source, output)
        assert str(ENT.NetworkSliceProfile) in manifest["discovery_applied"]
        assert str(SID.NetworkFunction) in manifest["discovery_applied"]
        modern = Graph().parse(output / "discovery-sosa2023.ttl", format="turtle")
        assert (ENT.NetworkSliceProfile, SKOS.closeMatch, SOSA.System) in modern
        assert not any(str(o).startswith(str(SSN)) or o == SOSA.Result for _,_,o in modern)


def test_projection_quality_and_time_and_provenance():
    g = project_observation(quality_evidence(phenomenon_time=NOW-timedelta(seconds=1),
                                            recorder=str(EX.recorder)), enable_quality=True)
    obs = only_obs(g)
    assert (obs, SOSA.hasSimpleResult, Literal(Decimal("0"), datatype=XSD.decimal)) in g
    assert (obs, LOCAL.sourceRecord, EX.record) in g
    assert (obs, LOCAL.sourceSnapshot, EX.snapshot) in g
    assert (EX.record, ENT.recordedBy, EX.recorder) in g
    assert (obs, SOSA.madeBySensor, EX.recorder) not in g
    instant = g.value(obs, SOSA.phenomenonTime)
    assert (instant, RDF.type, TIME.Instant) in g
    assert g.value(instant, TIME.inXSDDateTime).toPython() < g.value(obs, SOSA.resultTime).toPython()
    q = g.value(obs, SOSA.resultQuality)
    assert (q, SOSA.qualityOf, obs) in g
    assert g.value(q, DQV.value).toPython() == Decimal("0.92")
    ok, report = conforms(g)
    assert ok, report
    rows = list(g.query("SELECT ?v WHERE { ?o <http://www.w3.org/ns/sosa/resultQuality> ?q . ?q <http://www.w3.org/ns/dqv#value> ?v }"))
    assert len(rows) == 1 and rows[0][0].toPython() == Decimal("0.92")


def test_projection_no_quality_without_evidence():
    g = project_observation(evidence())
    obs = only_obs(g)
    assert not list(g.objects(obs, SOSA.resultQuality))
    assert not list(g.objects(obs, SOSA.phenomenonTime))
    assert not list(g.objects(EX.record, ENT.recordedBy))
    assert conforms(g)[0]


def test_stable_identity_and_separate_execution():
    g = project_observation(evidence())
    assert set(g) == set(project_observation(evidence()))
    assert only_obs(g) == only_obs(project_observation(evidence(source_snapshot=str(EX.snapshot2))))
    assert only_obs(g) != only_obs(project_observation(evidence(execution_key="execution-2")))


@pytest.mark.parametrize("field,value", [
    ("source_record","relative"), ("source_snapshot","https://"), ("feature","https://bad host/x"),
    ("observed_property","file:///etc/passwd"), ("sensor",""), ("procedure",None),
    ("result_unit","urn:"), ("execution_key"," "), ("result",Decimal("NaN")),
    ("result",Decimal("Infinity")), ("result",1.2), ("result_time",NOW.replace(tzinfo=None)),
    ("phenomenon_time",NOW+timedelta(seconds=1)), ("phenomenon_time",NOW.replace(tzinfo=None)),
    ("recorder","relative"), ("source_record",str(EX.feature)),
    ("confidence_metric",str(EX.metric)), ("confidence_method","orphan"),
])
def test_projection_invalid_input(field,value):
    with pytest.raises(ValueError):
        project_observation(evidence(**{field:value}))


@pytest.mark.parametrize("field,value", [
    ("confidence",Decimal("-0.01")), ("confidence",Decimal("1.01")),
    ("confidence",Decimal("NaN")), ("confidence",0.9),
    ("confidence_metric",None), ("confidence_method"," "), ("confidence_method",None),
])
def test_quality_invalid_input(field,value):
    with pytest.raises(ValueError):
        project_observation(quality_evidence(**{field:value}),enable_quality=True)


def test_quality_opt_in():
    with pytest.raises(ValueError):
        project_observation(quality_evidence())


@given(st.decimals(min_value="-1000000",max_value="1000000",places=4,allow_nan=False,allow_infinity=False))
def test_numeric_roundtrip(value):
    g = project_observation(evidence(result=value))
    assert g.value(only_obs(g), SOSA.hasSimpleResult).toPython() == value


@pytest.mark.parametrize("score", [Decimal("0"),Decimal("1")])
def test_quality_boundary_values(score):
    assert conforms(project_observation(quality_evidence(confidence=score),enable_quality=True))[0]


@pytest.mark.parametrize("mutation", ["sensor","property","time","unit","source","double-result","literal-quality","out-of-range","wrong-type","missing-method","wrong-inverse","missing-member"])
def test_shacl_negative_mutations(mutation):
    g = project_observation(quality_evidence(),enable_quality=True)
    obs = only_obs(g)
    q = g.value(obs,SOSA.resultQuality)
    if mutation in {"sensor","property","time","unit","source"}:
        pred = {"sensor":SOSA.madeBySensor,"property":SOSA.observedProperty,"time":SOSA.resultTime,
                "unit":LOCAL.resultUnit,"source":LOCAL.sourceRecord}[mutation]
        g.remove((obs,pred,None))
    elif mutation == "double-result":
        g.add((obs,SOSA.hasResult,EX.other))
    elif mutation == "literal-quality":
        g.add((obs,SOSA.resultQuality,Literal("0.92")))
    elif mutation == "out-of-range":
        g.set((q,DQV.value,Literal(Decimal("1.01"),datatype=XSD.decimal)))
    elif mutation == "wrong-type":
        g.set((q,DQV.value,Literal("0.92")))
    elif mutation == "missing-method":
        g.remove((q,LOCAL.confidenceMethod,None))
    elif mutation == "wrong-inverse":
        g.remove((q,SOSA.qualityOf,None))
    elif mutation == "missing-member":
        g.add((EX.collection,RDF.type,SOSA.ObservationCollection))
    assert not conforms(g)[0], mutation


def test_collection_and_reasoning():
    g = project_observation(evidence(recorder=str(EX.recorder)))
    obs = only_obs(g)
    g += collect_observations(g,str(EX.collection),[str(obs)])
    assert (EX.collection,SOSA.hasMember,obs) in g
    assert (obs,SOSA.isMemberOf,EX.collection) in g
    assert conforms(g)[0]
    DeductiveClosure(OWLRL_Semantics).expand(g)
    assert (EX.recorder,RDF.type,SOSA.Sensor) not in g
    assert (EX.record,RDF.type,SOSA.Observation) not in g
    assert (obs,RDF.type,ENT.DriftObservation) not in g


@pytest.mark.parametrize("case", ["empty","duplicate","unknown","self","existing"])
def test_collection_invalid(case):
    g = project_observation(evidence())
    obs = only_obs(g)
    members = [str(obs)]
    collection = str(EX.collection)
    if case == "empty":
        members = []
    elif case == "duplicate":
        members *= 2
    elif case == "unknown":
        members = [str(EX.unknown)]
    elif case == "self":
        collection = str(obs)
    elif case == "existing":
        collection = str(EX.record)
    with pytest.raises(ValueError):
        collect_observations(g,collection,members)


def test_profile_cli(tmp_path,monkeypatch):
    from src.sosa_profile import main
    source = tmp_path / "source"
    source_files(source)
    out = tmp_path / "output"
    monkeypatch.setattr("sys.argv",["sosa_profile","--source",str(source),"--out",str(out)])
    main()
    assert json.loads((out / "manifest.json").read_text())["profile"] == "sosa2023-experimental"


@pytest.mark.parametrize("iri",["https://example.org/x\\y","https://example.org/<bad>","https://example.org/line\nfeed","urn:"])
def test_unsafe_iri_rejected(iri):
    with pytest.raises(ValueError):
        project_observation(evidence(feature=iri))


def test_collection_iri_validation():
    g = project_observation(evidence())
    with pytest.raises(ValueError):
        collect_observations(g,"relative",[str(only_obs(g))])


def test_urn_valid():
    g = project_observation(evidence(sensor="urn:example:sensor:42"))
    assert (only_obs(g),SOSA.madeBySensor,URIRef("urn:example:sensor:42")) in g
