"""SQLite database connection manager with WAL mode, foreign keys, and schema migrations."""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .exceptions import DatabaseError

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE IF NOT EXISTS endpoints (
            id TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            event_types_json TEXT NOT NULL,
            signing_secret TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
            custom_headers_json TEXT NOT NULL DEFAULT '{}',
            previous_secret TEXT,
            previous_secret_expires_at TEXT,
            circuit_state TEXT NOT NULL DEFAULT 'closed'
                CHECK (circuit_state IN ('closed', 'open', 'half_open')),
            consecutive_failures INTEGER NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
            circuit_opened_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_endpoints_status ON endpoints(status);

        CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY,
            event_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            idempotency_key TEXT UNIQUE,
            correlation_id TEXT,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_events_type_created ON events(event_type, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at DESC);

        CREATE TABLE IF NOT EXISTS deliveries (
            id TEXT PRIMARY KEY,
            event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
            endpoint_id TEXT NOT NULL REFERENCES endpoints(id) ON DELETE CASCADE,
            status TEXT NOT NULL CHECK (
                status IN ('pending', 'in_flight', 'succeeded', 'retrying', 'dead_letter')
            ),
            attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
            max_attempts INTEGER NOT NULL CHECK (max_attempts >= 1),
            next_attempt_at TEXT NOT NULL,
            lease_owner TEXT,
            lease_expires_at TEXT,
            last_http_status INTEGER,
            last_error TEXT,
            completed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (event_id, endpoint_id)
        );

        CREATE INDEX IF NOT EXISTS idx_deliveries_due
            ON deliveries(status, next_attempt_at);
        CREATE INDEX IF NOT EXISTS idx_deliveries_lease
            ON deliveries(status, lease_expires_at);
        CREATE INDEX IF NOT EXISTS idx_deliveries_endpoint_status
            ON deliveries(endpoint_id, status);
        CREATE INDEX IF NOT EXISTS idx_deliveries_event
            ON deliveries(event_id);

        CREATE TABLE IF NOT EXISTS delivery_attempts (
            id TEXT PRIMARY KEY,
            delivery_id TEXT NOT NULL REFERENCES deliveries(id) ON DELETE CASCADE,
            attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
            http_status INTEGER,
            response_body TEXT,
            error_message TEXT,
            latency_ms INTEGER NOT NULL CHECK (latency_ms >= 0),
            succeeded INTEGER NOT NULL CHECK (succeeded IN (0, 1)),
            attempted_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_attempts_delivery
            ON delivery_attempts(delivery_id, attempt_number);
        """,
    ),
]


class Database:
    """Thread-safe SQLite database wrapper with per-thread connections."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._is_memory = db_path == ":memory:" or db_path.startswith("file::memory:")
        self._local = threading.local()
        self._lock = threading.RLock()
        self._connections: list[sqlite3.Connection] = []
        self._shared_memory_conn: sqlite3.Connection | None = None

        if not self._is_memory:
            parent = Path(db_path).parent
            if str(parent) not in ("", "."):
                parent.mkdir(parents=True, exist_ok=True)

    def _create_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.db_path,
            timeout=10.0,
            isolation_level=None,  # Explicit transaction control
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        if not self._is_memory:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass
        return conn

    def get_connection(self) -> sqlite3.Connection:
        if self._is_memory:
            with self._lock:
                if self._shared_memory_conn is None:
                    self._shared_memory_conn = self._create_connection()
                return self._shared_memory_conn

        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._create_connection()
            self._local.conn = conn
            with self._lock:
                self._connections.append(conn)
        return conn

    @contextmanager
    def transaction(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        """Run a block inside an explicit SQLite transaction."""
        conn = self.get_connection()
        if self._is_memory:
            self._lock.acquire()
        begin_stmt = "BEGIN IMMEDIATE" if immediate else "BEGIN"
        try:
            conn.execute(begin_stmt)
            yield conn
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise DatabaseError(f"Database operation failed: {exc}") from exc
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            if self._is_memory:
                self._lock.release()

    def migrate(self) -> int:
        """Apply all pending schema migrations and return the current schema version."""
        with self.transaction(immediate=True) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                )
                """
            )
            row = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations").fetchone()
            current_version = int(row["v"]) if row else 0

            from .models import to_iso, utc_now

            for version, script in MIGRATIONS:
                if version > current_version:
                    # executescript implicitly commits in sqlite3, so execute statements individually
                    for statement in script.split(";"):
                        stmt = statement.strip()
                        if stmt:
                            conn.execute(stmt)
                    conn.execute(
                        "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                        (version, to_iso(utc_now())),
                    )
                    current_version = version
                    logger.info("Applied database migration", extra={"schema_version": version})
            return current_version

    def ping(self) -> bool:
        """Verify database connectivity."""
        try:
            conn = self.get_connection()
            row = conn.execute("SELECT 1 AS ok").fetchone()
            return bool(row and row["ok"] == 1)
        except sqlite3.Error:
            return False

    def close(self) -> None:
        """Close all open database connections."""
        with self._lock:
            if self._shared_memory_conn is not None:
                self._shared_memory_conn.close()
                self._shared_memory_conn = None
            for conn in self._connections:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            self._connections.clear()
            if hasattr(self._local, "conn"):
                delattr(self._local, "conn")
