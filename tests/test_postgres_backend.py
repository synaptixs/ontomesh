"""P2.3 — Backend-agnostic ontologies_store tests.

Two flavours:

1. SQLite tests run unconditionally — they exercise the same code
   paths the wizard has always used.
2. Postgres tests run only when ``ONTOMESH_TEST_PG_URL`` is set in
   the environment (e.g. ``postgresql://test:test@localhost:5433/test``).
   CI sets this; locally we skip with a clear reason.

Every assertion runs identically against both backends so a SQL or
schema regression in one is caught immediately.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "wizard"))
sys.path.insert(0, str(ROOT / "src"))

from wizard import ontologies_store as store              # noqa: E402


PG_URL = os.environ.get("ONTOMESH_TEST_PG_URL")


# ── Backends parameterised ────────────────────────────────────────────


@pytest.fixture(params=["sqlite", "postgres"])
def backend_url(request, tmp_path):
    """Yield a clean DB URL for whichever backend the test wants."""
    if request.param == "sqlite":
        return str(tmp_path / "test_store.db")

    if not PG_URL:
        pytest.skip("ONTOMESH_TEST_PG_URL not set — Postgres backend "
                    "test skipped (run a local pg container and "
                    "export ONTOMESH_TEST_PG_URL=postgresql://...)")
    # Reset the live Postgres tables before every parameterised run.
    import psycopg
    with psycopg.connect(PG_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS ontology")
            cur.execute("DROP TABLE IF EXISTS preference")
        conn.commit()
    return PG_URL


# ── URL parsing ───────────────────────────────────────────────────────


def test_bare_path_is_treated_as_sqlite(tmp_path):
    """Back-compat: every existing call site passes a filesystem path."""
    url = store._normalize_url(str(tmp_path / "x.db"))
    assert url.startswith("sqlite:///")


def test_postgres_url_passes_through():
    u = "postgresql://u:p@h:5432/db"
    assert store._normalize_url(u) == u
    assert store._backend_kind(u) == "postgres"


def test_sqlite_url_passes_through(tmp_path):
    u = "sqlite:///" + str(tmp_path / "x.db")
    assert store._normalize_url(u) == u
    assert store._backend_kind(u) == "sqlite"


def test_unsupported_scheme_raises():
    with pytest.raises(ValueError):
        store._backend_kind("mongodb://h/d")


def test_qmarks_to_pyformat_conversion():
    assert store._qmarks_to_pyformat("SELECT * FROM x WHERE id=?") \
        == "SELECT * FROM x WHERE id=%s"
    assert store._qmarks_to_pyformat("INSERT INTO x VALUES (?, ?, ?)") \
        == "INSERT INTO x VALUES (%s, %s, %s)"


# ── Full lifecycle, parameterised over backend ────────────────────────


def test_init_db_idempotent(backend_url):
    """Calling init_db twice must not raise — common during reboots."""
    store.init_db(backend_url)
    store.init_db(backend_url)


def test_save_then_get_round_trips_session(backend_url):
    store.init_db(backend_url)
    payload = {"domain": {"name": "Demo"}, "entities": [{"name": "X"}]}
    res = store.save_ontology(
        backend_url,
        domain="telecom", product="my-product", label="my-label",
        session=payload, generated={"ttl": "@prefix : <#> ."},
    )
    assert res["created"] is True
    fetched = store.get_ontology(backend_url, res["slug"])
    assert fetched["session"]   == payload
    assert fetched["generated"] == {"ttl": "@prefix : <#> ."}
    assert fetched["domain"]  == "telecom"
    assert fetched["product"] == "my-product"
    assert fetched["label"]   == "my-label"


def test_list_orders_by_updated_desc(backend_url):
    store.init_db(backend_url)
    for label in ("first", "second", "third"):
        store.save_ontology(
            backend_url, domain="d", product="p", label=label,
            session={}, generated={},
        )
    rows = store.list_ontologies(backend_url)
    assert len(rows) == 3
    # Most-recent first.
    labels = [r["label"] for r in rows]
    assert labels[0] == "third"


def test_save_without_overwrite_raises_on_duplicate(backend_url):
    store.init_db(backend_url)
    store.save_ontology(
        backend_url, domain="d", product="p", label="l",
        session={}, generated={},
    )
    with pytest.raises(FileExistsError):
        store.save_ontology(
            backend_url, domain="d", product="p", label="l",
            session={}, generated={},
        )


def test_save_with_overwrite_succeeds(backend_url):
    store.init_db(backend_url)
    store.save_ontology(
        backend_url, domain="d", product="p", label="l",
        session={"v": 1}, generated={}, overwrite=False,
    )
    res = store.save_ontology(
        backend_url, domain="d", product="p", label="l",
        session={"v": 2}, generated={}, overwrite=True,
    )
    assert res["created"] is False
    got = store.get_ontology(backend_url, res["slug"])
    assert got["session"]["v"] == 2


def test_delete_removes_the_row(backend_url):
    store.init_db(backend_url)
    res = store.save_ontology(
        backend_url, domain="d", product="p", label="l",
        session={}, generated={},
    )
    assert store.delete_ontology(backend_url, res["slug"]) is True
    assert store.get_ontology(backend_url, res["slug"]) is None
    # Second delete is a no-op.
    assert store.delete_ontology(backend_url, res["slug"]) is False


def test_preferences_round_trip(backend_url):
    store.init_db(backend_url)
    store.set_preferences(backend_url,
                          {"landing.visible_domains": ["telecom","healthcare"]})
    got = store.get_preferences(backend_url)
    assert got["landing.visible_domains"] == ["telecom", "healthcare"]


def test_preferences_upsert(backend_url):
    """Writing the same key twice must replace, not append.  The
    INSERT … ON CONFLICT clause works in both backends — this proves
    it."""
    store.init_db(backend_url)
    store.set_preferences(backend_url, {"k": "v1"})
    store.set_preferences(backend_url, {"k": "v2"})
    assert store.get_preferences(backend_url) == {"k": "v2"}


# ── Pyproject integrity ───────────────────────────────────────────────


def test_postgres_extra_pulls_in_both_drivers():
    """The single `[postgres]` extra must pull in both psycopg2
    (used by src/db_connector.py for --phase 1 introspection) and
    psycopg3 (used by ontologies_store.py for the wizard store)."""
    py = (ROOT / "pyproject.toml").read_text()
    # Find the postgres extra line.  The list literal contains a
    # bracketed marker (psycopg[binary]) so we look up by scanning
    # forward from the key until the close of the outermost ].
    import re
    m = re.search(r"^postgres\s*=\s*\[", py, re.MULTILINE)
    assert m, "no postgres extra"
    # Walk to the matching close-bracket.
    depth, end = 1, m.end()
    while depth and end < len(py):
        c = py[end]
        if c == "[": depth += 1
        elif c == "]": depth -= 1
        end += 1
    body = py[m.end():end - 1]
    assert "psycopg2-binary" in body, body
    assert "psycopg[binary]" in body, body


# ── Env-var wiring ────────────────────────────────────────────────────


def test_app_reads_ontomesh_db_url(monkeypatch):
    """wizard/app.py picks up ONTOMESH_DB_URL at import time so
    operators can switch backends without code changes."""
    src = (ROOT / "wizard" / "app.py").read_text()
    assert "ONTOMESH_DB_URL" in src
    # Default falls back to the legacy SQLite path.
    assert 'os.environ.get(\n    "ONTOMESH_DB_URL"' in src \
        or "os.environ.get('ONTOMESH_DB_URL'" in src \
        or 'os.environ.get("ONTOMESH_DB_URL"' in src


# SOSA/SSN drift storage uses an isolated disposable schema on the real
# PostgreSQL service. This suite is mandatory in the service-backed CI gate.
@pytest.fixture
def sosa_drift_pg():
    if not PG_URL:
        pytest.skip("ONTOMESH_TEST_PG_URL required for live drift storage tests")
    import uuid
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    from src.sosa_drift_postgres import PostgresDriftStore

    schema = "sosa_test_" + uuid.uuid4().hex
    with psycopg.connect(PG_URL) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    try:
        dsn = make_conninfo(PG_URL, options="-csearch_path=" + schema)
        yield dsn, PostgresDriftStore(dsn)
    finally:
        with psycopg.connect(PG_URL) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def _sosa_drift_input():
    import hashlib
    import json
    from datetime import datetime, timezone
    from src.sosa_drift_adapter import DriftSource, DriftReader

    base = "https://example.invalid/drift/"
    payload = json.dumps({"@id": base + "feature",
                          "prov:wasGeneratedBy": base + "run",
                          "prov:hadPrimarySource": base + "baseline",
                          "drift:psiScore": 0.42}).encode()
    source = DriftSource("tenant-a", frozenset({"alice", "bob"}), "Confidential",
                         base + "record", base + "snapshot", hashlib.sha256(payload).hexdigest(),
                         base + "feature", base + "run", base + "baseline",
                         base + "sensor", base + "procedure", base + "unit",
                         datetime(2026, 12, 13, tzinfo=timezone.utc))
    return payload, source, DriftReader("tenant-a", "alice", "Restricted")


def test_sosa_drift_postgres_lifecycle(sosa_drift_pg):
    from dataclasses import replace
    from src.sosa_drift_postgres import PostgresDriftStore
    from src.sosa_drift_store import DriftGraphConflict
    from src.sosa_drift_adapter import project_drift_psi

    dsn, backend = sosa_drift_pg
    payload, source, reader = _sosa_drift_input()
    key = (source.record_iri, source.snapshot_iri)
    assert backend.register(source, payload)
    assert not backend.register(source, payload)
    with pytest.raises(PermissionError):
        backend.read_graph(*key, reader)
    with pytest.raises(DriftGraphConflict):
        backend.register(replace(source, readers=frozenset({"mallory"})), payload)
    graph = backend.ingest(*key, reader)
    expected = project_drift_psi(payload, source, reader)
    reopened = PostgresDriftStore(dsn)
    replay = reopened.ingest(*key, reader)
    detached = reopened.read_graph(*key, replace(reader, principal="bob"))
    assert graph.identifier == expected.identifier == replay.identifier == detached.identifier
    assert set(graph) == set(expected) == set(replay) == set(detached)
    detached.remove((None, None, None))
    assert set(reopened.read_graph(*key, reader)) == set(expected)
    assert reopened.revoke(source.tenant, *key)
    assert not reopened.revoke(source.tenant, *key)
    assert not reopened.register(source, payload)
    for op in (reopened.read_graph, reopened.ingest):
        with pytest.raises(PermissionError):
            op(*key, reader)


def test_sosa_drift_postgres_acl_and_tenant(sosa_drift_pg):
    from dataclasses import replace

    _, backend = sosa_drift_pg
    payload, source, reader = _sosa_drift_input()
    key = (source.record_iri, source.snapshot_iri)
    backend.register(source, payload)
    other = replace(source, tenant="tenant-b", readers=frozenset({"carol"}))
    other_reader = replace(reader, tenant="tenant-b", principal="carol")
    backend.register(other, payload)
    first = backend.ingest(*key, reader)
    second = backend.ingest(*key, other_reader)
    assert first.identifier != second.identifier
    for denied in (replace(reader, tenant="unknown"), replace(reader, tenant="tenant-b"),
                   replace(reader, principal="mallory"), replace(reader, clearance="Internal"),
                   replace(reader, principal=""), replace(reader, clearance="unknown")):
        for op in (backend.ingest, backend.read_graph):
            with pytest.raises(PermissionError, match="^drift source access denied$"):
                op(*key, denied)
    assert backend.revoke(source.tenant, *key)
    assert set(backend.read_graph(*key, other_reader)) == set(second)


def test_sosa_drift_postgres_rollback(sosa_drift_pg):
    import psycopg
    from src.sosa_drift_adapter import project_drift_psi

    dsn, backend = sosa_drift_pg
    payload, source, reader = _sosa_drift_input()
    key = (source.record_iri, source.snapshot_iri)
    backend.register(source, payload)
    with psycopg.connect(dsn) as conn:
        conn.execute("ALTER TABLE sosa_drift_snapshot ADD CONSTRAINT fail_publish CHECK (graph_nt IS NULL)")
    with pytest.raises(psycopg.errors.CheckViolation):
        backend.ingest(*key, reader)
    with pytest.raises(PermissionError):
        backend.read_graph(*key, reader)
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT graph_iri, graph_nt FROM sosa_drift_snapshot").fetchone() == (None, None)
        conn.execute("ALTER TABLE sosa_drift_snapshot DROP CONSTRAINT fail_publish")
    assert set(backend.ingest(*key, reader)) == set(project_drift_psi(payload, source, reader))


def test_sosa_drift_postgres_concurrent_registration(sosa_drift_pg):
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace
    from threading import Barrier
    from src.sosa_drift_postgres import PostgresDriftStore
    from src.sosa_drift_store import DriftGraphConflict

    dsn, first = sosa_drift_pg
    second = PostgresDriftStore(dsn)
    payload, source, reader = _sosa_drift_input()
    key = (source.record_iri, source.snapshot_iri)
    rival = replace(source, readers=frozenset({"mallory"}))
    ready = Barrier(2)

    def register(store, candidate):
        ready.wait(timeout=10)
        try:
            return store.register(candidate, payload)
        except DriftGraphConflict:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(register, first, source)
        b = pool.submit(register, second, rival)
        assert sorted([a.result(timeout=20), b.result(timeout=20)]) == [False, True]
    allowed, denied = (reader, replace(reader, principal="mallory"))
    if not a.result():
        allowed, denied = denied, allowed
    graph = first.ingest(*key, allowed)
    assert set(second.read_graph(*key, allowed)) == set(graph)
    with pytest.raises(PermissionError):
        second.read_graph(*key, denied)


def test_sosa_drift_postgres_revocation_serializes(sosa_drift_pg, monkeypatch):
    import psycopg
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from src.sosa_drift_postgres import PostgresDriftStore, _lock_key
    import src.sosa_drift_store as shared

    dsn, writer = sosa_drift_pg
    revoker = PostgresDriftStore(dsn)
    payload, source, reader = _sosa_drift_input()
    key = (source.record_iri, source.snapshot_iri)
    writer.register(source, payload)
    projecting, release, started = Event(), Event(), Event()
    original = shared.project_drift_psi

    def pause(*args):
        projecting.set()
        if not release.wait(timeout=8):
            raise AssertionError("projection not released")
        return original(*args)

    def revoke():
        started.set()
        return revoker.revoke(source.tenant, *key)

    monkeypatch.setattr(shared, "project_drift_psi", pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        ingestion = pool.submit(writer.ingest, *key, reader)
        try:
            assert projecting.wait(timeout=5)
            with psycopg.connect(dsn) as probe:
                locked = _lock_key((source.tenant, *key))
                independent = _lock_key(("other-tenant", *key))
                assert probe.execute("SELECT pg_try_advisory_xact_lock(%s)", (locked,)).fetchone() == (False,)
                assert probe.execute("SELECT pg_try_advisory_xact_lock(%s)", (independent,)).fetchone() == (True,)
            revocation = pool.submit(revoke)
            assert started.wait(timeout=5)
        finally:
            release.set()
        assert set(ingestion.result(timeout=20)) == set(original(payload, source, reader))
        assert revocation.result(timeout=20)
    for op in (writer.ingest, writer.read_graph):
        with pytest.raises(PermissionError):
            op(*key, reader)
    assert not writer.register(source, payload)


def test_sosa_drift_postgres_query_measurement(sosa_drift_pg):
    from dataclasses import replace
    from decimal import Decimal
    from rdflib import Literal, URIRef

    _, backend = sosa_drift_pg
    payload, source, reader = _sosa_drift_input()
    key = (source.record_iri, source.snapshot_iri)
    backend.register(source, payload)
    with pytest.raises(PermissionError):
        backend.query_measurement(*key, reader)
    graph = backend.ingest(*key, reader)
    other = replace(source, tenant="tenant-b", readers=frozenset({"carol"}))
    other_reader = replace(reader, tenant="tenant-b", principal="carol")
    backend.register(other, payload)
    other_graph = backend.ingest(*key, other_reader)
    iri, row = backend.query_measurement(*key, reader)
    assert iri == graph.identifier != other_graph.identifier
    assert row.value.toPython() == Decimal("0.42")
    assert row.record == URIRef(source.record_iri)
    assert row.snapshot == URIRef(source.snapshot_iri)
    assert row.digest == Literal(source.sha256)
    assert row.run == URIRef(source.run_iri)
    assert row.baseline == URIRef(source.baseline_iri)
    assert backend.query_measurement(*key, other_reader)[0] == other_graph.identifier
    for denied in (replace(reader, tenant="tenant-b"), replace(reader, principal="mallory"),
                   replace(reader, clearance="Internal")):
        with pytest.raises(PermissionError):
            backend.query_measurement(*key, denied)
    assert backend.revoke(source.tenant, *key)
    with pytest.raises(PermissionError):
        backend.query_measurement(*key, reader)
    assert backend.query_measurement(*key, other_reader)[0] == other_graph.identifier



def test_sosa_drift_postgres_federated_measurements(sosa_drift_pg, tmp_path):
    from dataclasses import replace
    from rdflib import URIRef, Literal
    from src.sosa_drift_store import (
        DRIFT_QUERY_PROFILE, SqliteDriftStore, query_federated_measurements,
    )

    _, pg = sosa_drift_pg
    sqlite = SqliteDriftStore(tmp_path / "federation.sqlite")
    payload, source, reader = _sosa_drift_input()
    second = replace(source, snapshot_iri=source.snapshot_iri + "-sqlite")
    pg.register(source, payload)
    sqlite.register(second, payload)
    pg_graph = pg.ingest(source.record_iri, source.snapshot_iri, reader)
    sqlite_graph = sqlite.ingest(second.record_iri, second.snapshot_iri, reader)
    sources = {"postgres": (DRIFT_QUERY_PROFILE, pg), "sqlite": (DRIFT_QUERY_PROFILE, sqlite)}
    requests = [("sqlite", second.record_iri, second.snapshot_iri),
                ("postgres", source.record_iri, source.snapshot_iri)]
    def query():
        return query_federated_measurements(requests, reader, profile=DRIFT_QUERY_PROFILE,
                                           sources=sources)
    result = query()
    assert [(alias, iri) for alias, iri, _ in result] == [
        ("postgres", pg_graph.identifier), ("sqlite", sqlite_graph.identifier)]
    assert [row.snapshot for _, _, row in result] == [
        URIRef(source.snapshot_iri), URIRef(second.snapshot_iri)]
    assert all(row.digest == Literal(source.sha256) for _, _, row in result)
    assert pg.revoke(source.tenant, source.record_iri, source.snapshot_iri)
    with pytest.raises(PermissionError):
        query()
