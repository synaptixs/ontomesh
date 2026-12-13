"""Experimental, pure projection of explicitly qualified observation evidence.

No database, network, or publishing side effects. Callers must enforce source
authorization and supply reviewed evidence; this is not an ingestion adapter.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import hashlib
import json
from urllib.parse import urlsplit

from rdflib import Graph, URIRef, Literal, Namespace
from rdflib.namespace import RDF, XSD, PROV

from .sosa_profile import ENT, SOSA

DQV = Namespace("http://www.w3.org/ns/dqv#")
TIME = Namespace("http://www.w3.org/2006/time#")
LOCAL = Namespace(str(ENT) + "sosa-projection/")


def _iri(value: str) -> URIRef:
    if not isinstance(value, str) or not value or any(
            c.isspace() or c in '<>"{}|\\^`' or ord(c) < 32 for c in value):
        raise ValueError("invalid absolute IRI")
    parsed = urlsplit(value)
    if parsed.scheme not in ("https", "http", "urn") or (
            parsed.scheme != "urn" and not parsed.netloc) or (
            parsed.scheme == "urn" and not parsed.path):
        raise ValueError("absolute HTTP(S) or URN identifier required")
    return URIRef(value)


def _decimal(value: Decimal) -> Literal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("finite Decimal required")
    return Literal(value, datatype=XSD.decimal)


def _date(value: datetime) -> Literal:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("timezone-aware datetime required")
    return Literal(value, datatype=XSD.dateTime)


def _mint(kind: str, *keys: str) -> URIRef:
    digest = hashlib.sha256(json.dumps(keys, separators=(",", ":"),
                                       ensure_ascii=False).encode("utf-8")).hexdigest()
    return LOCAL[kind + "/" + digest]


@dataclass(frozen=True)
class ObservationEvidence:
    source_record: str
    execution_key: str
    source_snapshot: str
    feature: str
    observed_property: str
    sensor: str
    procedure: str
    result: Decimal
    result_unit: str
    result_time: datetime
    phenomenon_time: datetime | None = None
    recorder: str | None = None
    confidence: Decimal | None = None
    confidence_metric: str | None = None
    confidence_method: str | None = None


def project_observation(evidence: ObservationEvidence, *,
                        enable_quality: bool = False) -> Graph:
    """Return a standalone graph from known values only; reject incomplete input."""
    e = evidence
    if not isinstance(e.execution_key, str) or not e.execution_key.strip():
        raise ValueError("execution identity required")
    record, snapshot, feature, prop, sensor, procedure, unit = map(
        _iri, (e.source_record, e.source_snapshot, e.feature, e.observed_property,
               e.sensor, e.procedure, e.result_unit))
    obs = _mint("observation", e.source_record, e.execution_key)
    if len({record, feature, prop, sensor, procedure, obs}) != 6:
        raise ValueError("distinct observation, record, feature, property, sensor and procedure required by this profile")
    result, result_time = _decimal(e.result), _date(e.result_time)
    if e.phenomenon_time is not None:
        phenomenon_time = _date(e.phenomenon_time)
        if e.phenomenon_time > e.result_time:
            raise ValueError("phenomenon time after result time")
    if e.confidence is None and (e.confidence_metric is not None or e.confidence_method is not None):
        raise ValueError("confidence metadata without confidence")
    if e.confidence is not None:
        if not enable_quality:
            raise ValueError("experimental quality module not enabled")
        confidence = _decimal(e.confidence)
        if not Decimal(0) <= e.confidence <= Decimal(1):
            raise ValueError("confidence outside [0, 1]")
        metric = _iri(e.confidence_metric)
        if not isinstance(e.confidence_method, str) or not e.confidence_method.strip():
            raise ValueError("confidence assessment method required")
    g = Graph()
    for subject, klass in ((obs, SOSA.Observation), (record, PROV.Entity),
                           (snapshot, PROV.Entity), (feature, SOSA.FeatureOfInterest),
                           (prop, SOSA.Property), (sensor, SOSA.Sensor),
                           (procedure, SOSA.ObservingProcedure)):
        g.add((subject, RDF.type, klass))
    for predicate, obj in ((LOCAL.sourceRecord, record), (LOCAL.sourceSnapshot, snapshot),
                           (SOSA.hasFeatureOfInterest, feature), (SOSA.observedProperty, prop),
                           (SOSA.madeBySensor, sensor), (SOSA.usedProcedure, procedure),
                           (SOSA.hasSimpleResult, result), (LOCAL.resultUnit, unit),
                           (SOSA.resultTime, result_time)):
        g.add((obs, predicate, obj))
    if e.recorder is not None:
        recorder = _iri(e.recorder)
        g.add((record, ENT.recordedBy, recorder))
        g.add((recorder, RDF.type, PROV.Agent))
    if e.phenomenon_time is not None:
        instant = _mint("phenomenon", str(obs))
        g.add((obs, SOSA.phenomenonTime, instant))
        g.add((instant, RDF.type, TIME.Instant))
        g.add((instant, TIME.inXSDDateTime, phenomenon_time))
    if e.confidence is not None:
        quality = _mint("quality", str(obs), str(metric))
        g.add((obs, SOSA.resultQuality, quality))
        g.add((quality, SOSA.qualityOf, obs))
        g.add((quality, RDF.type, DQV.QualityMeasurement))
        g.add((quality, DQV.value, confidence))
        g.add((quality, DQV.isMeasurementOf, metric))
        g.add((metric, RDF.type, DQV.Metric))
        g.add((quality, LOCAL.confidenceMethod, Literal(e.confidence_method, datatype=XSD.string)))
    return g


def collect_observations(graph: Graph, collection_id: str, members: list[str]) -> Graph:
    """Return collection statements for known, explicitly typed observations."""
    collection = _iri(collection_id)
    if not members or len(set(members)) != len(members):
        raise ValueError("nonempty unique membership required")
    ids = [_iri(member) for member in members]
    if collection in ids or any((member, RDF.type, SOSA.Observation) not in graph for member in ids):
        raise ValueError("members must be distinct known observations")
    if any(graph.triples((collection, None, None))):
        raise ValueError("collection identity already in use")
    result = Graph()
    result.add((collection, RDF.type, SOSA.ObservationCollection))
    for member in ids:
        result.add((collection, SOSA.hasMember, member))
        result.add((member, SOSA.isMemberOf, collection))
    return result


def project_system_capability(graph: Graph, *, system_id: str, profile_id: str,
                              capability_id: str, conditions_id: str,
                              capability_members: list[str],
                              condition_members: list[str],
                              condition_kind: str,
                              enable_systems: bool = False) -> Graph:
    """Build an opt-in, measured capability/operating-context graph.

    The caller must establish the system identity and the validity context.
    This application profile accepts numeric observations, not SLA targets.
    The source graph is not modified; returned triples refer to existing evidence.
    """
    if not enable_systems:
        raise ValueError("experimental systems module not enabled")
    system, profile, capability, conditions = map(
        _iri, (system_id, profile_id, capability_id, conditions_id))
    if len({system, profile, capability, conditions}) != 4:
        raise ValueError("system, template and collections must be distinct")
    if condition_kind not in ("normal", "suboptimal"):
        raise ValueError("explicit normal or suboptimal conditions required")
    if (profile, RDF.type, ENT.NetworkSliceProfile) not in graph:
        raise ValueError("declared network slice template required")
    if (system, RDF.type, SOSA.System) not in graph:
        raise ValueError("explicit deployed system identity required")
    # The same observation may be usable in different contexts, but this
    # narrow application profile deliberately requires independent evidence.
    if set(capability_members) & set(condition_members):
        raise ValueError("capability and operating evidence must be distinct")
    cap = collect_observations(graph, capability_id, capability_members)
    ctx = collect_observations(graph, conditions_id, condition_members)
    for member in capability_members + condition_members:
        obs = _iri(member)
        values = list(graph.objects(obs, SOSA.hasSimpleResult))
        times = list(graph.objects(obs, SOSA.resultTime))
        properties = list(graph.objects(obs, SOSA.observedProperty))
        if (len(values) != 1 or not isinstance(values[0], Literal)
                or values[0].datatype != XSD.decimal):
            raise ValueError("measured numeric result required")
        _decimal(values[0].toPython())
        if len(times) != 1 or not isinstance(times[0], Literal):
            raise ValueError("measurement completion time required")
        _date(times[0].toPython())
        if len(properties) != 1 or (properties[0], RDF.type, SOSA.Property) not in graph:
            raise ValueError("explicit measured property required")
        if member in capability_members and set(
                graph.objects(obs, SOSA.hasFeatureOfInterest)) != {system}:
            raise ValueError("capability observations must concern the deployed system")
    result = cap + ctx
    result.add((profile, ENT.describesSystem, system))
    result.add((system, SOSA.hasSystemCapability, capability))
    result.add((system, SOSA.hasOperatingConditions, conditions))
    result.add((capability, SOSA.hasValidityContext, conditions))
    result.add((conditions, RDF.type, SOSA.OperatingConditions))
    result.add((conditions, RDF.type, SOSA.NormalOperatingConditions
                if condition_kind == "normal" else SOSA.SuboptimalOperatingConditions))
    return result
