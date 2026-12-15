"""Opt-in PostgreSQL drift catalogue using the shared authorization contract.

Requires the postgres extra and a trusted server-owned DSN/schema. Every
operation on a snapshot takes the same transaction-scoped advisory lock,
including registration of a not-yet-existing row. Direct writers must not
bypass this protocol. No legacy tables or configuration are changed.
"""
from contextlib import contextmanager
import hashlib
import json

from .sosa_drift_store import _DriftStore


def _lock_key(key):
    # Stable signed bigint across processes; collisions only serialize work.
    canonical = json.dumps(key, ensure_ascii=True, separators=(",", ":")).encode()
    return int.from_bytes(hashlib.sha256(b"ontomesh:sosa-drift:v1:" + canonical).digest()[:8],
                          "big", signed=True)


class _Connection:
    """Adapt only internal static qmark SQL; data always uses bound parameters."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, statement, params=()):
        return self._conn.execute(statement.replace("?", "%s"), params)


class PostgresDriftStore(_DriftStore):
    """One READ COMMITTED transaction per operation; per-snapshot locking."""

    def __init__(self, dsn):
        self._dsn = dsn
        with self._transaction() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS sosa_drift_snapshot (
                    tenant TEXT NOT NULL,
                    record_iri TEXT NOT NULL,
                    snapshot_iri TEXT NOT NULL,
                    metadata TEXT NOT NULL,
                    payload BYTEA NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    graph_iri TEXT,
                    graph_nt TEXT,
                    PRIMARY KEY (tenant, record_iri, snapshot_iri)
                )
            """)

    @contextmanager
    def _transaction(self, key=None):
        import psycopg

        with psycopg.connect(self._dsn, connect_timeout=10) as conn:
            # A fresh statement snapshot after acquiring the lock is essential:
            # REPEATABLE READ may otherwise see policy from before revocation.
            conn.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
            conn.execute("SET LOCAL lock_timeout = '10s'")
            conn.execute("SET LOCAL statement_timeout = '30s'")
            if key is None:
                # Separate two-int lock namespace for concurrent schema setup.
                conn.execute("SELECT pg_advisory_xact_lock(%s, %s)", (1381192527, 1))
            else:
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (_lock_key(key),))
            yield _Connection(conn)
