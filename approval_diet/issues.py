"""Restricted issue hints and an offline task queue. Labels never authorize work."""

import sqlite3
from collections.abc import Iterable

from .common import ID, LEVELS

RISKS = ("low", "medium", "high")
STATUSES = ("ready", "in-progress", "waiting-approval", "blocked", "done")
FIELDS = {"approval-level", "risk", "scope", "reversible"}


def metadata_floor(metadata: dict) -> str:
    """Validate all hints, returning only the minimum required review level."""
    if not isinstance(metadata, dict) or metadata.keys() != FIELDS:
        raise ValueError("issue metadata requires approval-level, risk, scope and reversible")
    if metadata["approval-level"] not in LEVELS or metadata["risk"] not in RISKS:
        raise ValueError("invalid issue approval-level or risk")
    if not isinstance(metadata["scope"], str) or not ID.fullmatch(metadata["scope"]):
        raise ValueError("issue scope must be a simple identifier")
    if type(metadata["reversible"]) is not bool:
        raise ValueError("issue reversible must be true or false")
    risk_floor = {"low": "auto", "medium": "batch", "high": "ask"}[metadata["risk"]]
    rollback_floor = "auto" if metadata["reversible"] else "ask"
    return max(metadata["approval-level"], risk_floor, rollback_floor, key=LEVELS.index)


def parse_frontmatter(body: str) -> dict[str, str | bool]:
    """Accept exactly four flat fields between delimiters. Ignore all prose."""
    if not isinstance(body, str):
        raise ValueError("issue body must be text")
    lines = body.replace("\r\n", "\n").split("\n", 6)
    if len(lines) < 6 or lines[0] != "---" or lines[5] != "---":
        raise ValueError("start the issue with four metadata lines between --- lines")
    fields: dict[str, str | bool] = {}
    for line in lines[1:5]:
        key, sep, value = line.partition(": ")
        if not sep or key not in FIELDS or key in fields:
            raise ValueError("use unique supported issue fields in 'key: value' form")
        if key == "reversible":
            if value not in ("true", "false"):
                raise ValueError("issue reversible must be true or false")
            fields[key] = value == "true"
        else:
            fields[key] = value
    metadata_floor(fields)
    return fields


def assess(metadata: dict, status: str, active_others: int, wip_limit: int,
           labels: Iterable[str] = ()) -> dict:
    """Keep stricter labels when an issue is edited. Never resolve a scope hint."""
    if status not in STATUSES:
        raise ValueError(f"issue status must be one of {', '.join(STATUSES)}")
    if type(wip_limit) is not int or wip_limit < 1:
        raise ValueError("wip_limit must be a positive integer")
    metadata_floor(metadata)
    hints = dict(metadata)
    labels = set(labels)
    for key, prefix, order in (("approval-level", "approval", LEVELS), ("risk", "risk", RISKS)):
        for value in order:
            if f"{prefix}:{value}" in labels and order.index(value) > order.index(hints[key]):
                hints[key] = value
    level = metadata_floor(hints)
    violation = status == "in-progress" and active_others >= wip_limit
    if violation or (level == "deny" and status != "done"):
        status = "blocked"
    return {
        "level": level, "risk": hints["risk"], "status": status,
        "wip_violation": violation,
        "labels": [f"approval:{level}", f"risk:{hints['risk']}", f"status:{status}"],
    }


def triage(conn: sqlite3.Connection, fixture: dict, wip_limit: int) -> dict:
    """Import one fixture. The caller holds BEGIN IMMEDIATE across count and write."""
    if not isinstance(fixture, dict) or fixture.keys() != {"task_id", "status", "body"}:
        raise ValueError("issue fixture requires exactly task_id, status and body")
    task_id = fixture["task_id"]
    if not isinstance(task_id, str) or not ID.fullmatch(task_id):
        raise ValueError("issue task_id must be a simple identifier")
    hints = parse_frontmatter(fixture["body"])
    previous = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    labels = []
    if previous:
        labels = [f"approval:{previous['level']}", f"risk:{previous['risk']}"]
        hints["reversible"] = hints["reversible"] and bool(previous["reversible"])
    active = conn.execute(
        "SELECT count(*) FROM tasks WHERE status = 'in-progress' AND task_id != ?", (task_id,)
    ).fetchone()[0]
    result = assess(hints, fixture["status"], active, wip_limit, labels)
    result.update(task_id=task_id, scope=hints["scope"], reversible=hints["reversible"])
    conn.execute(
        """INSERT INTO tasks (task_id, status, level, risk, scope, reversible)
           VALUES (:task_id, :status, :level, :risk, :scope, :reversible)
           ON CONFLICT(task_id) DO UPDATE SET
             status=excluded.status, level=excluded.level, risk=excluded.risk,
             scope=excluded.scope, reversible=excluded.reversible""",
        result,
    )
    return result


def queue(conn: sqlite3.Connection) -> list[dict]:
    return [dict(row, reversible=bool(row["reversible"]))
            for row in conn.execute("SELECT * FROM tasks ORDER BY task_id")]
