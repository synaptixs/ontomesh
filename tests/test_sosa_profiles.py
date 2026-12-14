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
from src.sosa_projection import DQV, TIME, LOCAL, ObservationEvidence, project_observation, collect_observations, project_system_capability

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
ex:SystemShape a sh:NodeShape ; sh:targetSubjectsOf sosa:hasSystemCapability ;
  sh:class sosa:System ;
  sh:property [ sh:path sosa:hasSystemCapability ; sh:minCount 1 ; sh:class sosa:ObservationCollection ] ;
  sh:property [ sh:path sosa:hasOperatingConditions ; sh:minCount 1 ; sh:class sosa:OperatingConditions ] .
ex:ValidityShape a sh:NodeShape ; sh:targetSubjectsOf sosa:hasValidityContext ;
  sh:class sosa:ObservationCollection ;
  sh:property [ sh:path sosa:hasValidityContext ; sh:minCount 1 ; sh:class sosa:ObservationCollection ] .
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


def system_evidence():
    g = project_observation(quality_evidence(feature=str(EX.system), result=Decimal("1250"),
                                             result_unit=str(EX.requestsPerSecond)),
                            enable_quality=True)
    capability = only_obs(g)
    conditions_graph = project_observation(evidence(source_record=str(EX.loadRecord),
                                         execution_key="load-1", feature=str(EX.environment),
                                         observed_property=str(EX.concurrentSessions),
                                         result=Decimal("500"), result_unit=str(EX.sessions)))
    condition = only_obs(conditions_graph)
    g += conditions_graph
    g.add((EX.system,RDF.type,SOSA.System))
    g.add((EX.profile,RDF.type,ENT.NetworkSliceProfile))
    params = dict(system_id=str(EX.system),profile_id=str(EX.profile),
                  capability_id=str(EX.capabilities),conditions_id=str(EX.conditions),
                  capability_members=[str(capability)],condition_members=[str(condition)],
                  condition_kind="normal",enable_systems=True)
    return g, capability, condition, params


@pytest.mark.parametrize("kind", ["normal","suboptimal"])
def test_system_capability_positive(kind):
    g, capability, condition, params = system_evidence()
    params["condition_kind"] = kind
    before = set(g)
    projection = project_system_capability(g,**params)
    assert set(g) == before
    assert (EX.profile,ENT.describesSystem,EX.system) in projection
    assert (EX.profile,RDF.type,SOSA.System) not in projection
    g += projection
    assert (EX.system,SOSA.hasSystemCapability,EX.capabilities) in g
    assert (EX.system,SOSA.hasOperatingConditions,EX.conditions) in g
    assert (EX.capabilities,SOSA.hasValidityContext,EX.conditions) in g
    assert (EX.conditions,RDF.type,SOSA.NormalOperatingConditions if kind == "normal"
            else SOSA.SuboptimalOperatingConditions) in g
    ok, report = conforms(g)
    assert ok, report
    rows = list(g.query("""SELECT ?capacity ?load WHERE {
        ?system <http://www.w3.org/ns/sosa/hasSystemCapability> ?c .
        ?c <http://www.w3.org/ns/sosa/hasValidityContext> ?ctx ;
           <http://www.w3.org/ns/sosa/hasMember> ?co .
        ?ctx <http://www.w3.org/ns/sosa/hasMember> ?lo .
        ?co <http://www.w3.org/ns/sosa/hasSimpleResult> ?capacity .
        ?lo <http://www.w3.org/ns/sosa/hasSimpleResult> ?load .
    }"""))
    assert len(rows) == 1
    assert tuple(value.toPython() for value in rows[0]) == (Decimal("1250"),Decimal("500"))


@pytest.mark.parametrize("case",["disabled","same-id","bad-kind","no-template","no-system",
                                 "overlap","unknown-member","empty-context","no-result",
                                 "bad-result","wrong-datatype","no-time","bad-time",
                                 "no-property","wrong-feature"])
def test_system_capability_invalid(case):
    g,cap,ctx,params = system_evidence()
    if case == "disabled": params["enable_systems"] = False
    elif case == "same-id": params["system_id"] = params["profile_id"]
    elif case == "bad-kind": params["condition_kind"] = "unknown"
    elif case == "no-template": g.remove((EX.profile,RDF.type,ENT.NetworkSliceProfile))
    elif case == "no-system": g.remove((EX.system,RDF.type,SOSA.System))
    elif case == "overlap": params["condition_members"] = [str(cap)]
    elif case == "unknown-member": params["capability_members"] = [str(EX.unknown)]
    elif case == "empty-context": params["condition_members"] = []
    elif case == "no-result": g.remove((cap,SOSA.hasSimpleResult,None))
    elif case == "bad-result": g.set((cap,SOSA.hasSimpleResult,EX.target))
    elif case == "wrong-datatype": g.set((cap,SOSA.hasSimpleResult,Literal("1250")))
    elif case == "no-time": g.remove((cap,SOSA.resultTime,None))
    elif case == "bad-time": g.set((cap,SOSA.resultTime,Literal("not a timestamp")))
    elif case == "no-property": g.remove((cap,SOSA.observedProperty,None))
    elif case == "wrong-feature": g.set((cap,SOSA.hasFeatureOfInterest,EX.profile))
    before = set(g)
    with pytest.raises(ValueError):
        project_system_capability(g,**params)
    assert set(g) == before


@pytest.mark.parametrize("case", ["missing-capability-member","wrong-context-class","wrong-system-type"])
def test_capability_shacl_negative(case):
    g,cap,ctx,params = system_evidence()
    g += project_system_capability(g,**params)
    if case == "missing-capability-member":
        g.remove((EX.capabilities,SOSA.hasMember,None))
    elif case == "wrong-context-class":
        g.remove((EX.conditions,RDF.type,SOSA.OperatingConditions))
    else:
        g.remove((EX.system,RDF.type,SOSA.System))
    assert not conforms(g)[0]


def test_export_synthetic_w3c_evidence(tmp_path):
    g,cap,ctx,params = system_evidence()
    g += project_system_capability(g,**params)
    ok, report = conforms(g)
    assert ok, report
    # Write only explicitly designated CI evidence, never source/customer data.
    target = Path(os.environ.get("ONTOMESH_SOSA_FIXTURE_OUT", str(tmp_path)))
    target.mkdir(parents=True,exist_ok=True)
    (target / "synthetic-system.ttl").write_text(
        "\n".join(sorted(g.serialize(format="nt").splitlines())) + "\n", encoding="utf-8")
    (target / "application-shapes.ttl").write_text(SHAPES,encoding="utf-8")
    parsed = Graph().parse(target / "synthetic-system.ttl", format="turtle")
    assert set(g) == set(parsed)


# Drift adapter fixtures follow runtime/drift/enricher.py's actual JSONL
# contract. They are synthetic, not evidence from a deployed monitor.
from src.sosa_drift_adapter import DriftSource, DriftReader, project_drift_psi
import hashlib


def drift_input(**changes):
    report = {"@id": str(EX.feature), "prov:wasGeneratedBy": str(EX.run),
              "prov:hadPrimarySource": str(EX.baseline), "drift:psiScore": 0.42,
              "prov:atTime": "2026-12-13T16:00:00Z",
              "@context": "https://example.invalid/do-not-fetch",
              "sensitivity_tier": "Public", "allowedReaders": ["attacker"]}
    report.update(changes)
    payload = json.dumps(report).encode()
    source = DriftSource("tenant-a", frozenset({"alice", "bob"}), "Confidential",
                         str(EX.record), str(EX.snapshot), hashlib.sha256(payload).hexdigest(),
                         str(EX.feature), str(EX.run), str(EX.baseline), str(EX.sensor),
                         str(EX.procedure), str(EX.dimensionless), NOW)
    return payload, source, DriftReader("tenant-a", "alice", "Restricted")


def test_drift_adapter_provenance_acl_and_shacl():
    payload, source, reader = drift_input()
    g = project_drift_psi(payload, source, reader)
    obs = only_obs(g)
    assert g.value(obs, SOSA.hasSimpleResult).toPython() == Decimal("0.42")
    assert g.value(obs, SOSA.resultTime).toPython() == NOW
    assert (obs, PROV.wasDerivedFrom, EX.record) in g
    assert (obs, PROV.wasGeneratedBy, EX.run) in g
    assert (EX.run, PROV.used, EX.baseline) in g
    assert (obs, LOCAL.sourceSnapshot, EX.snapshot) in g
    assert (EX.record, LOCAL.sourceSha256, Literal(source.sha256)) in g
    assert (g.identifier, LOCAL.tenant, Literal("tenant-a")) in g
    assert (g.identifier, LOCAL.sensitivityTier, Literal("Confidential")) in g
    assert set(g.objects(g.identifier, LOCAL.allowedReader)) == {Literal("alice"), Literal("bob")}
    assert (EX.feature, RDF.type, SOSA.Sensor) not in g
    assert conforms(g)[0]
    assert len(list(g.query("SELECT ?v WHERE { ?o <http://www.w3.org/ns/sosa/hasSimpleResult> ?v }"))) == 1
    replay = project_drift_psi(payload, source, reader)
    assert g.identifier == replay.identifier and set(g) == set(replay)
    other = project_drift_psi(payload, replace(source, tenant="tenant-b"),
                              replace(reader, tenant="tenant-b"))
    assert other.identifier != g.identifier and only_obs(other) != obs
    new_snapshot = project_drift_psi(payload, replace(source, snapshot_iri=str(EX.snapshot2)), reader)
    assert new_snapshot.identifier != g.identifier and only_obs(new_snapshot) == obs


@pytest.mark.parametrize("change", [
    {"tenant": "tenant-b"}, {"principal": ""}, {"principal": "attacker"},
    {"clearance": "Internal"}, {"clearance": "unknown"},
])
def test_drift_reader_denied_before_payload_parsing(change):
    _, source, reader = drift_input()
    with pytest.raises(PermissionError):
        project_drift_psi(b"invalid JSON", source, replace(reader, **change))


@pytest.mark.parametrize("change", [
    {"tenant": ""}, {"readers": frozenset()}, {"sensitivity_tier": "unknown"},
])
def test_drift_source_acl_invalid(change):
    payload, source, reader = drift_input()
    with pytest.raises(PermissionError):
        project_drift_psi(payload, replace(source, **change), reader)


@pytest.mark.parametrize("payload", [None, b"", b"x" * (1024 * 1024 + 1)])
def test_drift_payload_bounds(payload):
    _, source, reader = drift_input()
    with pytest.raises(ValueError):
        project_drift_psi(payload, source, reader)


def test_drift_digest_mismatch():
    payload, source, reader = drift_input()
    with pytest.raises(ValueError, match="digest"):
        project_drift_psi(payload + b" ", source, reader)


@pytest.mark.parametrize("raw", [b"[]", b"{", b'{"x":1,"x":2}'])
def test_drift_malformed_json(raw):
    _, source, reader = drift_input()
    with pytest.raises(ValueError):
        project_drift_psi(raw, replace(source, sha256=hashlib.sha256(raw).hexdigest()), reader)


@pytest.mark.parametrize("change", [
    {"@id": str(EX.other)}, {"prov:wasGeneratedBy": str(EX.other)},
    {"prov:hadPrimarySource": str(EX.other)}, {"drift:psiScore": None},
    {"drift:psiScore": True}, {"drift:psiScore": "0.42"},
    {"drift:psiScore": -1}, {"drift:psiScore": float("inf")},
    {"drift:psiScore": float("nan")},
])
def test_drift_invalid_measurement(change):
    payload, source, reader = drift_input(**change)
    with pytest.raises(ValueError):
        project_drift_psi(payload, source, reader)


@pytest.mark.parametrize("change", [
    {"record_iri": str(EX.feature)}, {"snapshot_iri": str(EX.record)},
    {"completed_at": NOW.replace(tzinfo=None)}, {"sensor_iri": "relative"},
])
def test_drift_invalid_trusted_metadata(change):
    payload, source, reader = drift_input()
    with pytest.raises(ValueError):
        project_drift_psi(payload, replace(source, **change), reader)


def test_drift_zero_and_equal_clearance():
    payload, source, reader = drift_input(**{"drift:psiScore": 0})
    graph = project_drift_psi(payload, source, replace(reader, clearance="Confidential"))
    assert graph.value(only_obs(graph), SOSA.hasSimpleResult).toPython() == Decimal(0)


@pytest.mark.parametrize("number", ["1e1000000", "1e-1000000", "0e-1000000",
                                    "1" * 129, "1e999999999999999999999999999"])
def test_drift_numeric_expansion_rejected(number):
    payload, source, reader = drift_input()
    raw = payload.replace(b"0.42", number.encode("ascii"))
    assert raw != payload
    with pytest.raises(ValueError):
        project_drift_psi(raw, replace(source, sha256=hashlib.sha256(raw).hexdigest()), reader)


def test_drift_nested_json_rejected():
    payload, source, reader = drift_input()
    raw = payload[:-1] + b', "unused":' + b"[" * 10000 + b"0" + b"]" * 10000 + b"}"
    with pytest.raises(ValueError, match="nesting"):
        project_drift_psi(raw, replace(source, sha256=hashlib.sha256(raw).hexdigest()), reader)


def test_drift_enricher_actual_jsonl_contract(tmp_path):
    # Load the real dependency-free producer module without importing the
    # optional live drift-monitor package through runtime.drift.__init__.
    from runpy import run_path
    producer = Path(__file__).resolve().parents[1] / "runtime/drift/enricher.py"
    enricher_type = run_path(str(producer))["DriftEnricher"]
    enricher = enricher_type(context_path=tmp_path / "missing-context.json",
                            obs_db_path=tmp_path / "records.jsonl")
    report = enricher.enrich_and_store(
        {"entity_key": "network::latency", "psi_score": 0.42},
        baseline_id="baseline-1", window_id="window-1", run_iri=str(EX.run))
    payload = enricher.obs_db_path.read_bytes()
    assert payload.endswith(b"\n") and json.loads(payload) == report
    _, source, reader = drift_input()
    source = replace(source, feature_iri=report["@id"],
                     baseline_iri=report["prov:hadPrimarySource"],
                     sha256=hashlib.sha256(payload).hexdigest())
    graph = project_drift_psi(payload, source, reader)
    obs = only_obs(graph)
    assert graph.value(obs, SOSA.hasSimpleResult).toPython() == Decimal("0.42")
    assert (obs, SOSA.hasFeatureOfInterest, URIRef(report["@id"])) in graph
    assert (EX.run, PROV.used, URIRef(report["prov:hadPrimarySource"])) in graph
    assert graph.value(obs, SOSA.resultTime).toPython() == NOW
    assert conforms(graph)[0]
    assert set(graph) == set(project_drift_psi(payload, source, reader))
    with pytest.raises(ValueError, match="digest"):
        project_drift_psi(payload.rstrip(b"\n"), source, reader)


# A server-owned catalogue and reader are required at the ingestion boundary.
from src.sosa_drift_adapter import ingest_drift_psi


def test_ingest_drift_catalogue_exact_record_and_snapshot(tmp_path):
    payload, source, reader = drift_input()
    file = tmp_path / "snapshot.jsonl"
    file.write_bytes(payload)
    calls = []

    def resolve(tenant, record, snapshot):
        calls.append(("resolve", tenant, record, snapshot))
        return source

    def read(entry):
        assert entry is source
        calls.append(("read", entry.sha256))
        return file.read_bytes()

    graph = ingest_drift_psi(source.record_iri, source.snapshot_iri, reader,
                             resolve_source=resolve, read_record=read)
    expected = project_drift_psi(payload, source, reader)
    assert graph.identifier == expected.identifier and set(graph) == set(expected)
    assert calls == [("resolve", reader.tenant, source.record_iri, source.snapshot_iri),
                     ("read", source.sha256)]
    # A changed immutable snapshot must not pass the trusted digest gate.
    file.write_bytes(payload + b" ")
    with pytest.raises(ValueError, match="digest"):
        ingest_drift_psi(source.record_iri, source.snapshot_iri, reader,
                         resolve_source=resolve, read_record=read)


@pytest.mark.parametrize("case", ["missing", "wrong-record", "wrong-snapshot",
                                  "wrong-tenant", "not-reader", "clearance"])
def test_ingest_drift_denies_before_record_read(case):
    _, source, reader = drift_input()
    requested = source
    if case == "missing":
        source = None
    elif case == "wrong-record":
        source = replace(source, record_iri=str(EX.other))
    elif case == "wrong-snapshot":
        source = replace(source, snapshot_iri=str(EX.other))
    elif case == "wrong-tenant":
        source = replace(source, tenant="tenant-b")
    elif case == "not-reader":
        reader = replace(reader, principal="attacker")
    elif case == "clearance":
        reader = replace(reader, clearance="Internal")

    def resolve(tenant, record, snapshot):
        assert (tenant, record, snapshot) == (reader.tenant, requested.record_iri,
                                              requested.snapshot_iri)
        return source

    def forbidden_read(entry):
        pytest.fail("denied source bytes must never be fetched")

    with pytest.raises(PermissionError, match="^drift source access denied$"):
        ingest_drift_psi(requested.record_iri, requested.snapshot_iri, reader,
                         resolve_source=resolve, read_record=forbidden_read)


@pytest.mark.parametrize("change", [{"tenant": ""}, {"principal": ""},
                                     {"clearance": "unknown"}])
def test_ingest_drift_rejects_invalid_reader_before_lookup(change):
    _, source, reader = drift_input()

    def forbidden(*args):
        pytest.fail("invalid identity must not call catalogue or byte store")

    with pytest.raises(PermissionError, match="^drift source access denied$"):
        ingest_drift_psi(source.record_iri, source.snapshot_iri, replace(reader, **change),
                         resolve_source=forbidden, read_record=forbidden)


@pytest.mark.parametrize("field", ["record_iri", "snapshot_iri"])
def test_ingest_drift_rejects_invalid_lookup_iri(field):
    _, source, reader = drift_input()
    lookup = dict(record_iri=source.record_iri, snapshot_iri=source.snapshot_iri)
    lookup[field] = "relative"

    def forbidden(*args):
        pytest.fail("invalid IRI must not call catalogue or byte store")

    with pytest.raises(ValueError):
        ingest_drift_psi(**lookup, reader=reader, resolve_source=forbidden,
                         read_record=forbidden)


# Transactional, opt-in SQLite backend. Source data is synthetic.
from src.sosa_drift_store import SqliteDriftStore, DriftGraphConflict
import sqlite3


def test_drift_store_persistence_replay_revocation(tmp_path):
    payload, source, reader = drift_input()
    path = tmp_path / "drift.sqlite"
    store = SqliteDriftStore(path)
    key = (source.record_iri, source.snapshot_iri)
    assert store.register(source, payload)
    assert not store.register(source, payload)
    with pytest.raises(PermissionError):
        store.read_graph(*key, reader)
    graph = store.ingest(*key, reader)
    assert conforms(graph)[0]
    reopened = SqliteDriftStore(path)
    replay = reopened.ingest(*key, reader)
    actual = reopened.read_graph(*key, replace(reader, principal="bob"))
    assert graph.identifier == replay.identifier == actual.identifier
    assert set(graph) == set(replay) == set(actual)
    actual.remove((None, None, None))
    assert set(reopened.read_graph(*key, reader)) == set(graph)
    assert reopened.revoke(source.tenant, *key)
    assert not reopened.revoke(source.tenant, *key)
    assert not reopened.register(source, payload)
    for operation in (reopened.ingest, reopened.read_graph):
        with pytest.raises(PermissionError, match="^drift source access denied$"):
            operation(*key, reader)


@pytest.mark.parametrize("change", [{"tenant": "tenant-b"}, {"principal": "mallory"},
                                     {"clearance": "Internal"}, {"tenant": ""},
                                     {"principal": ""}, {"clearance": "unknown"}])
def test_drift_store_denied_reader(tmp_path, change):
    payload, source, reader = drift_input()
    store = SqliteDriftStore(tmp_path / "drift.sqlite")
    key = (source.record_iri, source.snapshot_iri)
    store.register(source, payload)
    store.ingest(*key, reader)
    for operation in (store.ingest, store.read_graph):
        with pytest.raises(PermissionError, match="^drift source access denied$"):
            operation(*key, replace(reader, **change))


def test_drift_store_tenant_isolation(tmp_path):
    payload, source, reader = drift_input()
    store = SqliteDriftStore(tmp_path / "drift.sqlite")
    key = (source.record_iri, source.snapshot_iri)
    store.register(source, payload)
    other = replace(source, tenant="tenant-b", readers=frozenset({"carol"}))
    store.register(other, payload)
    other_reader = replace(reader, tenant="tenant-b", principal="carol")
    first = store.ingest(*key, reader)
    second = store.ingest(*key, other_reader)
    assert first.identifier != second.identifier
    assert store.revoke(source.tenant, *key)
    assert set(store.read_graph(*key, other_reader)) == set(second)


@pytest.mark.parametrize("payload", [None, b"", b"x" * (1024 * 1024 + 1), b"changed"])
def test_drift_store_registration_rejects_invalid_payload(tmp_path, payload):
    _, source, _ = drift_input()
    store = SqliteDriftStore(tmp_path / "drift.sqlite")
    with pytest.raises(ValueError):
        store.register(source, payload)


def test_drift_store_immutable_source_conflict(tmp_path):
    payload, source, reader = drift_input()
    store = SqliteDriftStore(tmp_path / "drift.sqlite")
    key = (source.record_iri, source.snapshot_iri)
    store.register(source, payload)
    expected = store.ingest(*key, reader)
    with pytest.raises(DriftGraphConflict):
        store.register(replace(source, readers=frozenset({"mallory"})), payload)
    assert set(store.read_graph(*key, reader)) == set(expected)


def test_drift_store_failed_publication_rolls_back(tmp_path):
    payload, source, reader = drift_input()
    path = tmp_path / "drift.sqlite"
    store = SqliteDriftStore(path)
    key = (source.record_iri, source.snapshot_iri)
    store.register(source, payload)
    with sqlite3.connect(path) as db:
        db.execute("""
            CREATE TRIGGER fail_publish BEFORE UPDATE OF graph_nt ON sosa_drift_snapshot
            BEGIN SELECT RAISE(ABORT, 'injected failure'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="injected failure"):
        store.ingest(*key, reader)
    with pytest.raises(PermissionError):
        store.read_graph(*key, reader)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT graph_iri, graph_nt FROM sosa_drift_snapshot").fetchone() == (None, None)
        db.execute("DROP TRIGGER fail_publish")
    assert set(store.ingest(*key, reader)) == set(project_drift_psi(payload, source, reader))


def test_drift_store_conflicting_graph_never_overwritten(tmp_path):
    payload, source, reader = drift_input()
    path = tmp_path / "drift.sqlite"
    store = SqliteDriftStore(path)
    key = (source.record_iri, source.snapshot_iri)
    store.register(source, payload)
    store.ingest(*key, reader)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE sosa_drift_snapshot SET graph_nt='conflicting'")
    with pytest.raises(DriftGraphConflict):
        store.ingest(*key, reader)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT graph_nt FROM sosa_drift_snapshot").fetchone() == ("conflicting",)


def test_drift_store_bad_measurement_not_published(tmp_path):
    payload, source, reader = drift_input(**{"drift:psiScore": -1})
    store = SqliteDriftStore(tmp_path / "drift.sqlite")
    key = (source.record_iri, source.snapshot_iri)
    store.register(source, payload)
    with pytest.raises(ValueError):
        store.ingest(*key, reader)
    with pytest.raises(PermissionError):
        store.read_graph(*key, reader)


# Real file-backed, independent-connection concurrency tests. Barriers and
# events coordinate workers; no sleeps or timing-based ordering assertions.
def test_drift_store_concurrent_registration_and_ingestion(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    payload, source, reader = drift_input()
    path = tmp_path / "concurrent.sqlite"
    stores = [SqliteDriftStore(path) for _ in range(4)]
    key = (source.record_iri, source.snapshot_iri)
    ready = Barrier(len(stores))

    def register(store):
        ready.wait(timeout=10)
        return store.register(source, payload)

    def ingest(store):
        ready.wait(timeout=10)
        graph = store.ingest(*key, reader)
        return graph.identifier, set(graph)

    with ThreadPoolExecutor(max_workers=len(stores)) as pool:
        jobs = [pool.submit(register, store) for store in stores]
        assert sorted(job.result(timeout=20) for job in jobs) == [False, False, False, True]
        ready = Barrier(len(stores))
        jobs = [pool.submit(ingest, store) for store in stores]
        results = [job.result(timeout=20) for job in jobs]

    expected = project_drift_psi(payload, source, reader)
    assert all(result == (expected.identifier, set(expected)) for result in results)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM sosa_drift_snapshot").fetchone() == (1,)
    assert set(stores[0].read_graph(*key, reader)) == set(expected)


def test_drift_store_concurrent_conflicting_registration(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    payload, source, reader = drift_input()
    path = tmp_path / "conflict.sqlite"
    stores = [SqliteDriftStore(path), SqliteDriftStore(path)]
    candidates = [source, replace(source, readers=frozenset({"mallory"}))]
    ready = Barrier(2)

    def register(index):
        ready.wait(timeout=10)
        try:
            assert stores[index].register(candidates[index], payload)
            return index
        except DriftGraphConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(register, i) for i in range(2)]
        winners = [result for job in jobs if (result := job.result(timeout=20)) is not None]
    assert len(winners) == 1
    winner = winners[0]
    key = (source.record_iri, source.snapshot_iri)
    other = replace(reader, principal="mallory")
    authorized, denied = (reader, other) if winner == 0 else (other, reader)
    graph = stores[0].ingest(*key, authorized)
    with pytest.raises(PermissionError):
        stores[1].ingest(*key, denied)
    with pytest.raises(PermissionError):
        stores[1].read_graph(*key, denied)
    assert set(stores[1].read_graph(*key, authorized)) == set(graph)


def test_drift_store_ingest_revocation_serialization(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import src.sosa_drift_store as module

    payload, source, reader = drift_input()
    path = tmp_path / "revoke.sqlite"
    writer, revoker = SqliteDriftStore(path), SqliteDriftStore(path)
    key = (source.record_iri, source.snapshot_iri)
    writer.register(source, payload)
    projecting, release, revoke_started = Event(), Event(), Event()
    original = module.project_drift_psi

    def paused_projection(*args):
        projecting.set()
        if not release.wait(timeout=8):
            raise AssertionError("projection was not released")
        return original(*args)

    def revoke():
        revoke_started.set()
        return revoker.revoke(source.tenant, *key)

    monkeypatch.setattr(module, "project_drift_psi", paused_projection)
    with ThreadPoolExecutor(max_workers=2) as pool:
        ingestion = pool.submit(writer.ingest, *key, reader)
        try:
            assert projecting.wait(timeout=5)
            # The ingestion transaction already owns the SQLite write lock.
            # A separate connection cannot acquire it while projection is paused.
            with sqlite3.connect(path, timeout=0) as probe:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    probe.execute("BEGIN IMMEDIATE")
            revocation = pool.submit(revoke)
            assert revoke_started.wait(timeout=5)
        finally:
            release.set()
        graph = ingestion.result(timeout=15)
        assert revocation.result(timeout=15) is True

    assert set(graph) == set(original(payload, source, reader))
    for store in (writer, revoker):
        with pytest.raises(PermissionError):
            store.ingest(*key, reader)
        with pytest.raises(PermissionError):
            store.read_graph(*key, reader)
        assert not store.register(source, payload)
    with sqlite3.connect(path) as db:
        revoked, iri = db.execute(
            "SELECT revoked, graph_iri FROM sosa_drift_snapshot"
        ).fetchone()
    assert (revoked, iri) == (1, str(graph.identifier))


def test_drift_store_concurrent_revocation_prevents_publication(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    payload, source, reader = drift_input()
    path = tmp_path / "revoke-first.sqlite"
    stores = [SqliteDriftStore(path) for _ in range(3)]
    key = (source.record_iri, source.snapshot_iri)
    stores[0].register(source, payload)
    ready = Barrier(len(stores))

    def revoke(store):
        ready.wait(timeout=10)
        return store.revoke(source.tenant, *key)

    with ThreadPoolExecutor(max_workers=len(stores)) as pool:
        jobs = [pool.submit(revoke, store) for store in stores]
        assert sorted(job.result(timeout=20) for job in jobs) == [False, False, True]
    for store in stores:
        with pytest.raises(PermissionError):
            store.ingest(*key, reader)
        with pytest.raises(PermissionError):
            store.read_graph(*key, reader)
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT revoked, graph_iri, graph_nt FROM sosa_drift_snapshot"
        ).fetchone() == (1, None, None)


# Fixed, local SPARQL retrieval: authorization precedes evaluation and each
# result retains graph/snapshot identity and qualified measurement evidence.
def test_drift_store_query_measurement(tmp_path):
    payload, source, reader = drift_input()
    store = SqliteDriftStore(tmp_path / "query.sqlite")
    key = (source.record_iri, source.snapshot_iri)
    with pytest.raises(PermissionError):
        store.query_measurement(*key, reader)
    store.register(source, payload)
    with pytest.raises(PermissionError):
        store.query_measurement(*key, reader)
    graph = store.ingest(*key, reader)
    other = replace(source, tenant="tenant-b", readers=frozenset({"carol"}))
    other_reader = replace(reader, tenant="tenant-b", principal="carol")
    store.register(other, payload)
    other_graph = store.ingest(*key, other_reader)
    iri, row = store.query_measurement(*key, reader)
    assert iri == graph.identifier != other_graph.identifier
    assert row.observation == only_obs(graph)
    assert row.feature == EX.feature
    assert row.property == graph.value(row.observation, SOSA.observedProperty)
    assert row.value.toPython() == Decimal("0.42")
    assert row.unit == EX.dimensionless and row.time.toPython() == NOW
    assert row.sensor == EX.sensor and row.procedure == EX.procedure
    assert row.record == EX.record and row.snapshot == EX.snapshot
    assert row.run == EX.run and row.baseline == EX.baseline
    assert row.digest == Literal(source.sha256)
    assert store.query_measurement(*key, other_reader)[0] == other_graph.identifier
    for denied in (replace(reader, tenant="tenant-b"), replace(reader, principal="mallory"),
                   replace(reader, clearance="Internal")):
        with pytest.raises(PermissionError):
            store.query_measurement(*key, denied)
    assert store.revoke(source.tenant, *key)
    with pytest.raises(PermissionError):
        store.query_measurement(*key, reader)
    assert store.query_measurement(*key, other_reader)[0] == other_graph.identifier


@pytest.mark.parametrize("ambiguous", [False, True])
def test_drift_store_query_rejects_missing_or_ambiguous_measurement(tmp_path, ambiguous):
    payload, source, reader = drift_input()
    path = tmp_path / "invalid-query.sqlite"
    store = SqliteDriftStore(path)
    key = (source.record_iri, source.snapshot_iri)
    store.register(source, payload)
    graph = store.ingest(*key, reader)
    obs = only_obs(graph)
    if ambiguous:
        graph.add((obs, SOSA.hasSimpleResult, Literal(Decimal("0.99"))))
    else:
        graph.remove((obs, LOCAL.sourceSnapshot, None))
    # Simulate an invalid stored graph via privileged out-of-band modification.
    with sqlite3.connect(path) as db:
        db.execute("UPDATE sosa_drift_snapshot SET graph_nt=?",
                   (graph.serialize(format="nt"),))
    with pytest.raises(DriftGraphConflict, match="exactly one"):
        store.query_measurement(*key, reader)



def test_federated_measurements_preserve_provenance(tmp_path):
    from src.sosa_drift_store import DRIFT_QUERY_PROFILE, query_federated_measurements

    payload, source, reader = drift_input()
    left = SqliteDriftStore(tmp_path / "left.sqlite")
    right = SqliteDriftStore(tmp_path / "right.sqlite")
    second = replace(source, snapshot_iri=str(EX.snapshot2))
    left.register(source, payload)
    right.register(second, payload)
    first_graph = left.ingest(source.record_iri, source.snapshot_iri, reader)
    second_graph = right.ingest(second.record_iri, second.snapshot_iri, reader)
    assert first_graph.identifier != second_graph.identifier
    sources = {"a": (DRIFT_QUERY_PROFILE, left), "b": (DRIFT_QUERY_PROFILE, right)}
    requests = [("b", second.record_iri, second.snapshot_iri),
                ("a", source.record_iri, source.snapshot_iri)]
    def query(items, identity=reader):
        return query_federated_measurements(items, identity, profile=DRIFT_QUERY_PROFILE,
                                           sources=sources)
    results = query(requests)
    assert results == query(list(reversed(requests)))
    assert [(alias, iri) for alias, iri, _ in results] == [
        ("a", first_graph.identifier), ("b", second_graph.identifier)]
    assert [row.snapshot for _, _, row in results] == [EX.snapshot, EX.snapshot2]
    assert all(row.digest == Literal(source.sha256) and row.record == EX.record
               and row.value.toPython() == Decimal("0.42") for _, _, row in results)
    for denied in (replace(reader, tenant="other"), replace(reader, principal="mallory"),
                   replace(reader, clearance="Internal")):
        with pytest.raises(PermissionError):
            query(requests, denied)
    right.revoke(second.tenant, second.record_iri, second.snapshot_iri)
    with pytest.raises(PermissionError):
        query(requests)
    assert query([requests[1]]) == (results[0],)


def test_federated_measurements_preflight_before_reads(tmp_path, monkeypatch):
    from src.sosa_drift_store import DRIFT_QUERY_PROFILE, query_federated_measurements

    _, source, reader = drift_input()
    store = SqliteDriftStore(tmp_path / "preflight.sqlite")
    sources = {"a": (DRIFT_QUERY_PROFILE, store), "legacy": ("legacy", store)}
    valid = ("a", source.record_iri, source.snapshot_iri)
    def unexpected_read(*args):
        pytest.fail("invalid plan attempted to read a graph")
    monkeypatch.setattr(store, "query_measurement", unexpected_read)
    def query(items, profile=DRIFT_QUERY_PROFILE, identity=reader):
        return query_federated_measurements(items, identity, profile=profile, sources=sources)
    for items in ([], iter([valid]), [valid] * 33, [valid, valid],
                  [valid, ("unknown", *valid[1:])], [valid, ("legacy", *valid[1:])],
                  [valid, ("a", "not an IRI", valid[2])]):
        with pytest.raises(ValueError):
            query(items)
    with pytest.raises(ValueError):
        query([valid], "legacy")
    for invalid in (replace(reader, tenant=""), replace(reader, principal=""),
                    replace(reader, clearance="invalid")):
        with pytest.raises(PermissionError):
            query([valid], identity=invalid)


def test_federated_measurements_reject_duplicate_graph(tmp_path):
    from src.sosa_drift_store import DRIFT_QUERY_PROFILE, query_federated_measurements

    payload, source, reader = drift_input()
    store = SqliteDriftStore(tmp_path / "duplicate.sqlite")
    store.register(source, payload)
    store.ingest(source.record_iri, source.snapshot_iri, reader)
    with pytest.raises(DriftGraphConflict, match="duplicate federated graph"):
        query_federated_measurements(
            [(alias, source.record_iri, source.snapshot_iri) for alias in ("a", "b")],
            reader, profile=DRIFT_QUERY_PROFILE,
            sources={alias: (DRIFT_QUERY_PROFILE, store) for alias in ("a", "b")})


# Independently gate violation-query semantics on nonempty synthetic ABoxes.
# The historical CQ ratchet uses a two-state expectation parser, so its
# PASS/FAIL status alone is not evidence that these security CQs work.
@pytest.mark.parametrize("filename,safe,violation,expected", [
    (
        "CQ-FED-02-no-restricted-at-boundary.sparql",
        """
        ex:ok a fed:FederationQueryLog ;
            fed:partnerId "p1" ; fed:status "OK" ; fed:acceptedTier "Internal" .
        ex:denied a fed:FederationQueryLog ;
            fed:partnerId "p1" ; fed:status "DENIED" ; fed:acceptedTier "Restricted" .
        """,
        """
        ex:leak a fed:FederationQueryLog ;
            fed:partnerId "p1" ; fed:status "OK" ; fed:acceptedTier "Restricted" .
        """,
        {"queryLog": "urn:cq:leak", "partnerId": "p1", "tier": "Restricted"},
    ),
    (
        "CQ-CMP-05-restricted-not-federated.sparql",
        """
        ex:local a tmf:ObservationRecord ; tmf:sensitivityTier "Restricted" .
        ex:public a tmf:ObservationRecord ; tmf:sensitivityTier "Public" .
        ex:query a fed:FederationQuery ; fed:queryId "q1" ;
            fed:exportedResult ex:public .
        """,
        "ex:query fed:exportedResult ex:local .",
        {"obs": "urn:cq:local", "tier": "Restricted", "queryId": "q1"},
    ),
    (
        "CQ-FED-03-prov-attribution-complete.sparql",
        """
        ex:good a fed:FederatedResult ; fed:sourcePartner "p1" ;
            fed:acceptedAt "2026-12-01T00:00:00Z"^^xsd:dateTime ;
            prov:wasAttributedTo ex:agent .
        """,
        """
        ex:unattributed a fed:FederatedResult ; fed:sourcePartner "p2" ;
            fed:acceptedAt "2026-12-01T00:00:00Z"^^xsd:dateTime .
        """,
        {"row": "urn:cq:unattributed", "partnerId": "p2"},
    ),
])
def test_historical_federation_violation_cq_semantics(
    tmp_path, filename, safe, violation, expected
):
    from pathlib import Path
    from src.sparql_tester import _run_rdflib

    prefixes = """
        @prefix ex: <urn:cq:> .
        @prefix fed: <https://ontology.example.com/federation/> .
        @prefix tmf: <https://ontology.example.com/tmf/> .
        @prefix prov: <http://www.w3.org/ns/prov#> .
        @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
    """
    query = (Path(__file__).resolve().parent / "sparql" / filename).read_text(
        encoding="utf-8"
    )
    fixture = tmp_path / "synthetic-cq.ttl"
    fixture.write_text(prefixes + safe, encoding="utf-8")
    result = _run_rdflib(query, [str(fixture)])
    assert result["available"] and result["error"] is None
    assert result["rows"] == []

    fixture.write_text(prefixes + safe + violation, encoding="utf-8")
    result = _run_rdflib(query, [str(fixture)])
    assert result["available"] and result["error"] is None
    assert result["rows"] == [
        {name: {"value": value} for name, value in expected.items()}
    ]


def test_historical_low_confidence_cq_returns_only_below_threshold(tmp_path):
    from pathlib import Path
    from src.sparql_tester import _run_rdflib

    query = (Path(__file__).resolve().parent / "sparql" /
             "CQ-008-low-confidence-observations.sparql").read_text(encoding="utf-8")
    fixture = tmp_path / "synthetic-confidence.ttl"
    fixture.write_text("""
        @prefix ex: <urn:cq:> .
        @prefix ent: <https://ontology.example.com/enterprise/> .
        ex:low a ent:ObservationRecord ; ent:refersToAsset ex:asset ;
            ent:hasConfidenceScore 0.79 ; ent:hasDerivationMethod "test" .
        ex:boundary a ent:ObservationRecord ; ent:refersToAsset ex:asset ;
            ent:hasConfidenceScore 0.80 ; ent:hasDerivationMethod "test" .
        ex:high a ent:ObservationRecord ; ent:refersToAsset ex:asset ;
            ent:hasConfidenceScore 0.81 ; ent:hasDerivationMethod "test" .
    """, encoding="utf-8")
    result = _run_rdflib(query, [str(fixture)])
    assert result["available"] and result["error"] is None
    assert len(result["rows"]) == 1
    row = result["rows"][0]
    assert row["obs"]["value"] == "urn:cq:low"
    assert row["asset"]["value"] == "urn:cq:asset"
    assert row["confidence"]["value"] == "0.79"
