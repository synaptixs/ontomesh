"""Opt-in transactional SQLite catalogue and drift graph store.

Only trusted server code may register or revoke sources. Read operations
require a server-resolved DriftReader. No network, legacy-store changes,
or arbitrary SPARQL execution is performed by this component.
"""
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime
import hashlib
import json
import sqlite3

from rdflib import Graph

from .sosa_drift_adapter import (
    DriftSource, DriftReader, _authorize, _MAX_BYTES, _TIERS, project_drift_psi,
)
from .sosa_projection import _iri


def _metadata(source: DriftSource) -> str:
    data = asdict(source)
    data["readers"] = sorted(source.readers)
    data["completed_at"] = source.completed_at.isoformat()
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _source(metadata: str) -> DriftSource:
    data = json.loads(metadata)
    data["readers"] = frozenset(data["readers"])
    data["completed_at"] = datetime.fromisoformat(data["completed_at"])
    return DriftSource(**data)


class DriftGraphConflict(ValueError):
    """An immutable source or graph would be changed."""


class _DriftStore:
    """Shared policy and publication logic for trusted transactional backends."""

    @staticmethod
    def _key(tenant, record_iri, snapshot_iri):
        return (tenant, str(_iri(record_iri)), str(_iri(snapshot_iri)))

    def register(self, source: DriftSource, payload: bytes) -> bool:
        """Trusted registration; exact replay is a no-op, never reactivates."""
        if not isinstance(payload, bytes) or not 0 < len(payload) <= _MAX_BYTES:
            raise ValueError("bounded JSONL record bytes required")
        if hashlib.sha256(payload).hexdigest() != source.sha256:
            raise ValueError("source digest mismatch")
        key = self._key(source.tenant, source.record_iri, source.snapshot_iri)
        metadata = _metadata(source)
        with self._transaction(key) as db:
            existing = db.execute(
                "SELECT metadata, payload FROM sosa_drift_snapshot "
                "WHERE tenant=? AND record_iri=? AND snapshot_iri=?", key
            ).fetchone()
            if existing is not None:
                if existing != (metadata, payload):
                    raise DriftGraphConflict("immutable source conflict")
                return False
            db.execute(
                "INSERT INTO sosa_drift_snapshot "
                "(tenant, record_iri, snapshot_iri, metadata, payload) VALUES (?,?,?,?,?)",
                (*key, metadata, payload),
            )
            return True

    def _authorized_source(self, db, key, reader):
        row = db.execute(
            "SELECT metadata, revoked FROM sosa_drift_snapshot "
            "WHERE tenant=? AND record_iri=? AND snapshot_iri=?", key
        ).fetchone()
        if row is None or row[1]:
            raise PermissionError("drift source access denied")
        source = _source(row[0])
        _authorize(source, reader)
        return source

    @staticmethod
    def _reader_key(record_iri, snapshot_iri, reader):
        if not reader.tenant or not reader.principal or reader.clearance not in _TIERS:
            raise PermissionError("drift source access denied")
        return _DriftStore._key(reader.tenant, record_iri, snapshot_iri)

    def ingest(self, record_iri: str, snapshot_iri: str, reader: DriftReader) -> Graph:
        """Authorize, project and persist atomically; no partial publication."""
        key = self._reader_key(record_iri, snapshot_iri, reader)
        with self._transaction(key) as db:
            source = self._authorized_source(db, key, reader)
            payload, old_iri, old_nt = db.execute(
                "SELECT payload, graph_iri, graph_nt FROM sosa_drift_snapshot "
                "WHERE tenant=? AND record_iri=? AND snapshot_iri=?", key
            ).fetchone()
            graph = project_drift_psi(payload, source, reader)
            iri = str(graph.identifier)
            # The qualified PSI projection contains no blank nodes.
            nt = "\n".join(sorted(graph.serialize(format="nt").splitlines())) + "\n"
            if old_iri is not None:
                if (old_iri, old_nt) != (iri, nt):
                    raise DriftGraphConflict("immutable graph conflict")
            else:
                db.execute(
                    "UPDATE sosa_drift_snapshot SET graph_iri=?, graph_nt=? "
                    "WHERE tenant=? AND record_iri=? AND snapshot_iri=?",
                    (iri, nt, *key),
                )
            return graph

    def read_graph(self, record_iri: str, snapshot_iri: str, reader: DriftReader) -> Graph:
        """Check current source policy before reading any graph content."""
        key = self._reader_key(record_iri, snapshot_iri, reader)
        with self._transaction(key) as db:
            self._authorized_source(db, key, reader)
            iri, nt = db.execute(
                "SELECT graph_iri, graph_nt FROM sosa_drift_snapshot "
                "WHERE tenant=? AND record_iri=? AND snapshot_iri=?", key
            ).fetchone()
            if iri is None:
                raise PermissionError("drift source access denied")
            return Graph(identifier=_iri(iri)).parse(data=nt, format="nt")

    def query_measurement(self, record_iri: str, snapshot_iri: str, reader: DriftReader):
        """Return (graph IRI, RDFLib ResultRow) for one authorized PSI snapshot.

        The fixed SELECT runs only on a detached, authorized graph. No raw
        query, dataset clauses, remote SERVICE, updates or caller-controlled
        predicates are accepted. Revocation is checked at snapshot acquisition;
        it cannot recall a snapshot already released by read_graph.
        """
        graph = self.read_graph(record_iri, snapshot_iri, reader)
        rows = list(graph.query("""
            PREFIX sosa: <http://www.w3.org/ns/sosa/>
            PREFIX prov: <http://www.w3.org/ns/prov#>
            PREFIX local: <https://ontology.example.com/enterprise/sosa-projection/>
            SELECT ?observation ?feature ?property ?value ?unit ?time
                   ?sensor ?procedure ?record ?snapshot ?run ?baseline ?digest
            WHERE {
                ?observation a sosa:Observation ;
                    sosa:hasFeatureOfInterest ?feature ;
                    sosa:observedProperty ?property ;
                    sosa:hasSimpleResult ?value ;
                    local:resultUnit ?unit ;
                    sosa:resultTime ?time ;
                    sosa:madeBySensor ?sensor ;
                    sosa:usedProcedure ?procedure ;
                    local:sourceRecord ?record ;
                    local:sourceSnapshot ?snapshot ;
                    prov:wasDerivedFrom ?record ;
                    prov:wasGeneratedBy ?run .
                ?run prov:used ?baseline .
                ?record local:sourceSha256 ?digest .
            }
            LIMIT 2
        """, initBindings={"record": _iri(record_iri), "snapshot": _iri(snapshot_iri)}))
        if len(rows) != 1:
            raise DriftGraphConflict("expected exactly one qualified measurement")
        return graph.identifier, rows[0]

    def revoke(self, tenant: str, record_iri: str, snapshot_iri: str) -> bool:
        """Trusted, permanent snapshot revocation; no physical deletion."""
        key = self._key(tenant, record_iri, snapshot_iri)
        with self._transaction(key) as db:
            return db.execute(
                "UPDATE sosa_drift_snapshot SET revoked=1 "
                "WHERE tenant=? AND record_iri=? AND snapshot_iri=? AND revoked=0", key
            ).rowcount == 1


class SqliteDriftStore(_DriftStore):
    """File-backed reference backend, with one transaction per operation.

    Use a server-owned local database path. BEGIN IMMEDIATE serializes
    registration, publication, read authorization and revocation across
    connections. A returned graph is a detached, authorized snapshot;
    revocation cannot recall data already released to a caller.
    """

    def __init__(self, path):
        self._path = path
        with self._transaction() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS sosa_drift_snapshot (
                    tenant TEXT NOT NULL,
                    record_iri TEXT NOT NULL,
                    snapshot_iri TEXT NOT NULL,
                    metadata TEXT NOT NULL,
                    payload BLOB NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    graph_iri TEXT,
                    graph_nt TEXT,
                    PRIMARY KEY (tenant, record_iri, snapshot_iri)
                )
            """)

    @contextmanager
    def _transaction(self, key=None):
        with closing(sqlite3.connect(self._path, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db



DRIFT_QUERY_PROFILE = "sosa2023-experimental"
_MAX_FEDERATED_SNAPSHOTS = 32


def query_federated_measurements(requests, reader: DriftReader, *, profile, sources):
    """Collect fixed PSI results from a bounded, server-owned store registry.

    requests is a list/tuple of (source alias, record IRI, snapshot IRI).
    sources maps trusted aliases to (profile identifier, drift store).
    Never resolve an alias to a URL or accept request-supplied stores.
    Results are an immutable tuple of (alias, graph IRI, ResultRow) in
    deterministic key order. No union, cross-graph inference or remote
    SERVICE occurs. Every source independently reauthorizes the same
    server-resolved reader. Any failure prevents returning a partial result.
    Snapshot acquisition is per store, not a distributed transaction.
    """
    if profile != DRIFT_QUERY_PROFILE:
        raise ValueError("unsupported measurement query profile")
    if not isinstance(requests, (list, tuple)) or not 1 <= len(requests) <= _MAX_FEDERATED_SNAPSHOTS:
        raise ValueError("bounded nonempty snapshot request required")
    if not reader.tenant or not reader.principal or reader.clearance not in _TIERS:
        raise PermissionError("drift source access denied")
    planned = {}
    for alias, record, snapshot in requests:
        # Validate the entire plan before reading any graph.
        key = (alias, str(_iri(record)), str(_iri(snapshot)))
        if key in planned:
            raise ValueError("duplicate measurement request")
        if alias not in sources or sources[alias][0] != profile:
            raise ValueError("unavailable compatible measurement source")
        planned[key] = sources[alias][1]
    results, graph_ids = [], set()
    for alias, record, snapshot in sorted(planned):
        store = planned[(alias, record, snapshot)]
        graph_iri, row = store.query_measurement(record, snapshot, reader)
        if graph_iri in graph_ids:
            raise DriftGraphConflict("duplicate federated graph identity")
        graph_ids.add(graph_iri)
        results.append((alias, graph_iri, row))
    return tuple(results)
