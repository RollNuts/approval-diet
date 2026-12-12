"""Time-limited grants. Mutations share the caller's SQLite transaction."""

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from .common import ID, now as _now
from .paths import local_path, within
from .policy import reserved

SCHEMA = """
CREATE TABLE IF NOT EXISTS scopes (
    id TEXT PRIMARY KEY NOT NULL,
    actions TEXT NOT NULL,
    workspace TEXT NOT NULL,
    max_level TEXT NOT NULL CHECK (max_level IN ('auto', 'batch')),
    max_actions INTEGER CHECK (max_actions > 0),
    used INTEGER NOT NULL DEFAULT 0 CHECK (used >= 0 AND used <= max_actions),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL CHECK (expires_at > created_at),
    revoked_at TEXT
);
"""

_REQUIRED = {"id", "actions", "workspace", "max_level", "created_at", "expires_at"}
_ACTIONS = ("file.read", "file.write")


def _timestamp(value: str) -> str:
    pattern = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)"
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError("scope timestamps must use UTC, e.g. 2026-01-01T12:00:00Z")
    # Fixed precision makes text order match chronological order in SQLite.
    return datetime.fromisoformat(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _scope(row: sqlite3.Row, now: str) -> dict:
    data = dict(row)
    data["actions"] = json.loads(row["actions"])
    data["revoked"] = row["revoked_at"] is not None
    if data["revoked"]:
        status = "revoked"
    elif now >= row["expires_at"]:
        status = "expired"
    elif now < row["created_at"]:
        status = "inactive"
    elif row["used"] == row["max_actions"]:
        status = "exhausted"
    else:
        status = "active"
    return {**data, "status": status}


def list_scopes(conn: sqlite3.Connection) -> list[dict]:
    now = _now()
    return [_scope(row, now) for row in conn.execute("SELECT * FROM scopes ORDER BY id")]


def _lookup(conn: sqlite3.Connection, scope_id: str) -> dict:
    row = conn.execute("SELECT * FROM scopes WHERE id = ?", (scope_id,)).fetchone()
    if row is None:
        raise ValueError("scope not found, use scope list")
    return _scope(row, _now())


def grant(conn: sqlite3.Connection, spec: dict, policy: dict, root: Path) -> dict:
    if not isinstance(spec, dict) or not _REQUIRED <= spec.keys() <= _REQUIRED | {"max_actions"}:
        raise ValueError("invalid scope fields, see examples/scope.json")
    scope_id = spec["id"]
    if not isinstance(scope_id, str) or not ID.fullmatch(scope_id):
        raise ValueError("invalid scope id, use a short alphanumeric identifier")
    actions = spec["actions"]
    if (not isinstance(actions, list) or not actions or any(a not in _ACTIONS for a in actions)
            or len(actions) != len(set(actions))):
        raise ValueError("scope actions must be unique and limited to file.read and file.write")
    if spec["max_level"] not in ("auto", "batch"):
        raise ValueError("scope max_level must be auto or batch")
    limit = spec.get("max_actions")
    if "max_actions" in spec and (type(limit) is not int or not 1 <= limit < 2**63):
        raise ValueError("scope max_actions must be a positive SQLite integer")

    boundary = local_path(root, spec["workspace"])
    if not boundary.is_dir() or not any(
        boundary.is_relative_to(local_path(root, path)) for path in policy["workspaces"]
    ):
        raise ValueError("scope workspace must be an existing directory inside a policy workspace")
    if reserved(boundary, root) or any(
        within(boundary, local_path(root, path)) for path in policy.get("protected", [])
    ):
        raise ValueError("scope workspace is protected")
    created, expires = _timestamp(spec["created_at"]), _timestamp(spec["expires_at"])
    if not created <= _now() < expires:
        raise ValueError("scope must already be valid and expire in the future")

    try:
        conn.execute(
            """INSERT INTO scopes
               (id, actions, workspace, max_level, max_actions, created_at, expires_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (scope_id, json.dumps(sorted(actions)), spec["workspace"], spec["max_level"],
             limit, created, expires),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("scope ID already used, choose a new ID") from exc
    return _lookup(conn, scope_id)


def revoke(conn: sqlite3.Connection, scope_id: str) -> dict:
    conn.execute(
        "UPDATE scopes SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
        (_now(), scope_id),
    )
    return _lookup(conn, scope_id)


def applicable(conn: sqlite3.Connection, scope_id: str, action: dict, level: str, root: Path) -> bool:
    """Check a named grant after policy evaluation, including at consumption."""
    if not isinstance(action, dict) or not isinstance(scope_id, str) or level not in ("auto", "batch"):
        return False
    try:
        scope = _lookup(conn, scope_id)
    except ValueError:
        return False
    if scope["status"] != "active" or (level == "batch" and scope["max_level"] != "batch"):
        return False
    resources = action.get("resources")
    if (action.get("action") not in scope["actions"]
            or not isinstance(resources, list) or not resources):
        return False
    try:
        boundary = local_path(root, scope["workspace"])
        return boundary.is_dir() and all(
            boundary in local_path(root, path).parents for path in resources
        )
    except (OSError, ValueError):
        return False


def spend(conn: sqlite3.Connection, scope_id: str) -> None:
    """Charge one use atomically, after checking applicable() in this transaction."""
    now = _now()
    result = conn.execute(
        """UPDATE scopes SET used = used + 1 WHERE id = ? AND revoked_at IS NULL
           AND created_at <= ? AND expires_at > ?
           AND (max_actions IS NULL OR used < max_actions)""",
        (scope_id, now, now),
    )
    if result.rowcount != 1:
        raise ValueError("scope unavailable, check scope list")
