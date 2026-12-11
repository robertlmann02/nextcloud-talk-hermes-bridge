"""Small SQLite owner with serialized transactions and fail-closed migrations.

Only this bridge's job database is accepted. Never pass a Hermes/context/memory
DB here. Existing bridge schemas are backed up before migrations. Connections
are thread safe through a Python lock and process safe through SQLite locks.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid

from .migrations import APPLICATION_ID, MIGRATIONS, SCHEMA_VERSION


class DatabaseOwnershipError(ValueError):
    """The supplied file is not a bridge job database."""


class BridgeDatabase:
    def __init__(self, path, *, busy_timeout_ms=5000):
        if not 1 <= busy_timeout_ms <= 60000:
            raise ValueError("busy_timeout_ms must be between 1 and 60000")
        if str(path) == ':memory:' or str(path).startswith('file:'):
            raise ValueError("A dedicated filesystem database is required")
        self.path = Path(path).absolute()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.is_symlink():
            raise DatabaseOwnershipError("Database symlinks are not accepted")
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        self._lock = threading.RLock()
        self._closed = False
        self.last_migration_backup = None
        self.connection = sqlite3.connect(
            self.path, timeout=busy_timeout_ms / 1000, isolation_level=None,
            check_same_thread=False,
        )
        self.connection.row_factory = sqlite3.Row
        try:
            self.connection.execute(f'PRAGMA busy_timeout={int(busy_timeout_ms)}')
            with self.transaction() as conn:
                application_id = conn.execute('PRAGMA application_id').fetchone()[0]
                version = conn.execute('PRAGMA user_version').fetchone()[0]
                tables = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
                if application_id not in (0, APPLICATION_ID) or (application_id == 0 and (tables or version)):
                    raise DatabaseOwnershipError("Refusing a database not owned by the bridge queue")
                if version > SCHEMA_VERSION:
                    raise DatabaseOwnershipError("Database schema is newer than this bridge")
                if application_id == APPLICATION_ID and version < SCHEMA_VERSION:
                    self.last_migration_backup = self._backup_before_migration()
                for number in range(version + 1, SCHEMA_VERSION + 1):
                    for statement in MIGRATIONS[number]:
                        conn.execute(statement)
                    conn.execute(f'PRAGMA user_version={number}')
                conn.execute(f'PRAGMA application_id={APPLICATION_ID}')
            # Only touch journaling after ownership and schema validation.
            self._enable_wal(busy_timeout_ms / 1000)
            self.connection.execute('PRAGMA synchronous=FULL')
            self.connection.execute('PRAGMA foreign_keys=ON')
            os.chmod(self.path, 0o600)
        except BaseException:
            self.connection.close()
            self._closed = True
            raise

    def _enable_wal(self, timeout):
        # journal_mode can return SQLITE_BUSY immediately during simultaneous
        # first opens, bypassing SQLite's normal busy handler. Retry ONLY that
        # startup PRAGMA, outside any transaction, with a finite wait budget.
        deadline = time.monotonic() + timeout
        while True:
            try:
                mode = self.connection.execute('PRAGMA journal_mode=WAL').fetchone()[0]
                if mode != 'wal':
                    raise sqlite3.DatabaseError('Database cannot enable WAL')
                return
            except sqlite3.OperationalError as error:
                code = getattr(error, 'sqlite_errorcode', 0) & 0xff
                remaining = deadline - time.monotonic()
                if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or remaining <= 0:
                    raise
                time.sleep(min(0.05, remaining))

    def _backup_before_migration(self):
        backup = self.path.with_name(self.path.name + '.pre-migration-' + uuid.uuid4().hex + '.sqlite3')
        fd = os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        # A separate reader sees the committed pre-migration snapshot, even
        # while this connection holds the reserved writer lock.
        source = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)
        target = sqlite3.connect(backup)
        try:
            source.backup(target)
            if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise sqlite3.DatabaseError('Migration backup failed integrity check')
        finally:
            target.close()
            source.close()
        return backup

    @contextmanager
    def transaction(self):
        with self._lock:
            if self._closed:
                raise RuntimeError('Database is closed')
            self.connection.execute('BEGIN IMMEDIATE')
            try:
                yield self.connection
                self.connection.execute('COMMIT')
            except BaseException:
                self.connection.execute('ROLLBACK')
                raise

    def close(self):
        with self._lock:
            if not self._closed:
                self.connection.close()
                self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
