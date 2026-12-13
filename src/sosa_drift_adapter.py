"""Opt-in adapter for a qualified PSI measurement from DriftEnricher JSONL.

Trusted metadata must come from the authorized source store, not from the
report or an HTTP request. This adapter enforces read access before parsing,
binds exact record bytes, and returns an isolated, ACL-labelled named graph.
It does not enforce downstream storage/query authorization or publish data.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
from typing import Callable

from rdflib import Graph, Literal
from rdflib.namespace import RDF, PROV

from .sosa_profile import SOSA
from .sosa_projection import LOCAL, ObservationEvidence, project_observation, _iri, _mint

_TIERS = {"Public": 0, "Internal": 1, "Confidential": 2, "Restricted": 3}
_PSI = "https://ontology.example.com/drift#psiScore"
_MAX_BYTES = 1024 * 1024
_MAX_DECIMAL_DIGITS = 128
_MAX_DECIMAL_EXPONENT = 128


@dataclass(frozen=True)
class DriftSource:
    """Trusted catalogue entry, including actual measurement completion time."""

    tenant: str
    readers: frozenset[str]
    sensitivity_tier: str
    record_iri: str
    snapshot_iri: str
    sha256: str
    feature_iri: str
    run_iri: str
    baseline_iri: str
    sensor_iri: str
    procedure_iri: str
    result_unit_iri: str
    completed_at: datetime


@dataclass(frozen=True)
class DriftReader:
    """Server-resolved identity and clearance, never report-supplied."""

    tenant: str
    principal: str
    clearance: str


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def _authorize(source: DriftSource, reader: DriftReader) -> None:
    if (not source.tenant or reader.tenant != source.tenant
            or not reader.principal or reader.principal not in source.readers
            or source.sensitivity_tier not in _TIERS or reader.clearance not in _TIERS
            or _TIERS[reader.clearance] < _TIERS[source.sensitivity_tier]):
        raise PermissionError("drift source access denied")


def ingest_drift_psi(
    record_iri: str,
    snapshot_iri: str,
    reader: DriftReader,
    *,
    resolve_source: Callable[[str, str, str], DriftSource | None],
    read_record: Callable[[DriftSource], bytes],
) -> Graph:
    """Resolve trusted catalogue metadata before fetching any record bytes.

    The resolver takes (tenant, record IRI, snapshot IRI); both callbacks
    are server-owned, not supplied by the caller of an HTTP endpoint.
    Missing and inaccessible entries share the same denial response.
    The catalogue must return an immutable, request-consistent metadata
    snapshot. A backend must bound reads and implement revocation at its
    own access boundary. This function does not persist or publish graphs.
    """
    if not reader.tenant or not reader.principal or reader.clearance not in _TIERS:
        raise PermissionError("drift source access denied")
    _iri(record_iri)
    _iri(snapshot_iri)
    source = resolve_source(reader.tenant, record_iri, snapshot_iri)
    if (source is None or source.record_iri != record_iri
            or source.snapshot_iri != snapshot_iri):
        raise PermissionError("drift source access denied")
    _authorize(source, reader)
    return project_drift_psi(read_record(source), source, reader)


def project_drift_psi(payload: bytes, source: DriftSource, reader: DriftReader) -> Graph:
    """Project only measured PSI; do not infer missing sensor, time or unit.

    Source record IRI identifies the immutable JSONL record, not the report's
    @id (which DriftEnricher uses for the monitored entity). prov:atTime in the
    report is enrichment time, not necessarily measurement completion.
    """
    _authorize(source, reader)
    if not isinstance(payload, bytes) or not 0 < len(payload) <= _MAX_BYTES:
        raise ValueError("bounded JSONL record bytes required")
    if hashlib.sha256(payload).hexdigest() != source.sha256:
        raise ValueError("source digest mismatch")
    # Do not parse as JSON-LD: embedded contexts may dereference remote URLs.
    try:
        report = json.loads(payload, parse_float=Decimal, parse_int=Decimal,
                            parse_constant=Decimal, object_pairs_hook=_unique_object)
    except (RecursionError, InvalidOperation) as exc:
        raise ValueError("JSON numeric or nesting limit exceeded") from exc
    if not isinstance(report, dict):
        raise ValueError("JSON object required")
    for key, expected in (("@id", source.feature_iri),
                          ("prov:wasGeneratedBy", source.run_iri),
                          ("prov:hadPrimarySource", source.baseline_iri)):
        _iri(expected)
        if report.get(key) != expected:
            raise ValueError("report identity or provenance mismatch")
    value = report.get("drift:psiScore")
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError("measured nonnegative finite PSI required")
    # xsd:decimal cannot use scientific notation. Bound lexical expansion
    # before RDFLib serializes a compact exponent into a huge literal.
    parts = value.as_tuple()
    if len(parts.digits) > _MAX_DECIMAL_DIGITS or abs(parts.exponent) > _MAX_DECIMAL_EXPONENT:
        raise ValueError("PSI decimal representation exceeds adapter limits")
    record, snapshot, run, baseline = map(
        _iri, (source.record_iri, source.snapshot_iri, source.run_iri, source.baseline_iri))
    if len({record, snapshot, run, baseline, _iri(source.feature_iri)}) != 5:
        raise ValueError("source record, snapshot, run, baseline and entity must be distinct")
    # Distinct metrics/runs/tenants cannot accidentally share observation IDs.
    execution = str(_mint("drift-execution", source.tenant, source.run_iri, _PSI))
    projected = project_observation(ObservationEvidence(
        source.record_iri, execution, source.snapshot_iri, source.feature_iri,
        _PSI, source.sensor_iri, source.procedure_iri, value,
        source.result_unit_iri, source.completed_at))
    graph_id = _mint("drift-graph", source.tenant, source.record_iri,
                     source.snapshot_iri, source.sha256, execution)
    result = Graph(identifier=graph_id)
    result += projected
    obs, = result.subjects(RDF.type, SOSA.Observation)
    result.add((obs, PROV.wasDerivedFrom, record))
    result.add((obs, PROV.wasGeneratedBy, run))
    result.add((run, RDF.type, PROV.Activity))
    result.add((run, PROV.used, baseline))
    result.add((baseline, RDF.type, PROV.Entity))
    result.add((record, LOCAL.sourceSha256, Literal(source.sha256)))
    # Scope policy to the named graph, not shared domain individuals.
    result.add((graph_id, LOCAL.tenant, Literal(source.tenant)))
    result.add((graph_id, LOCAL.sensitivityTier, Literal(source.sensitivity_tier)))
    for principal in sorted(source.readers):
        result.add((graph_id, LOCAL.allowedReader, Literal(principal)))
    return result
