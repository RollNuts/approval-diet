"""Single-writer SQLite transactions for local authorization state."""
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from . import scopes
from .paths import local_path

SCHEMA = scopes.SCHEMA + """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY, status TEXT NOT NULL, level TEXT NOT NULL,
    risk TEXT NOT NULL, reversible INTEGER NOT NULL, scope TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
    request_id TEXT PRIMARY KEY,
    action_id TEXT NOT NULL UNIQUE,
    task_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL UNIQUE,
    proposal TEXT,
    resource_stamp TEXT,
    policy_hash TEXT NOT NULL,
    evaluation TEXT NOT NULL,
    level TEXT NOT NULL CHECK(level IN ('auto','batch','ask','deny')),
    status TEXT NOT NULL CHECK(status IN
        ('pending','deferred','authorized','rejected','denied','consumed')),
    created_at TEXT NOT NULL,
    expires_at TEXT
);
CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    members TEXT NOT NULL,
    created_at TEXT NOT NULL,
    applied_at TEXT
);
CREATE TABLE IF NOT EXISTS digests (
    snapshot_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    report TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
    request_id TEXT PRIMARY KEY REFERENCES requests,
    outcome TEXT NOT NULL CHECK(outcome IN ('approved','rejected')),
    batch_id TEXT REFERENCES batches,
    decided_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY,
    timestamp TEXT NOT NULL, event_type TEXT NOT NULL,
    task_id TEXT, action_id TEXT, request_id TEXT,
    policy_version INTEGER NOT NULL, level TEXT, matched_rules TEXT NOT NULL,
    decision TEXT NOT NULL, reasons TEXT NOT NULL, scope_id TEXT
);
CREATE TRIGGER IF NOT EXISTS immutable_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'append-only audit'); END;
CREATE TRIGGER IF NOT EXISTS immutable_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'append-only audit'); END;
"""


@contextmanager
def transaction(root: Path, *, dry_run: bool = False,
                initialize: bool = False) -> Iterator[sqlite3.Connection]:
    db = local_path(root, ".approval-diet/state.sqlite3")
    if initialize:
        db.parent.mkdir(mode=0o700, exist_ok=True)
    elif not db.is_file():
        raise ValueError("no local database, run init first")
    conn = sqlite3.connect(db, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA recursive_triggers=ON")
        # executescript implicitly commits an open transaction. Start inside it.
        conn.executescript("BEGIN IMMEDIATE;\n" + (SCHEMA if initialize else ""))
        yield conn
        if not dry_run:
            conn.commit()
    finally:
        conn.close()  # rolls back on errors and dry runs
