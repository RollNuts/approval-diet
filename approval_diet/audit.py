"""Append only allowlisted audit fields. Never serialize proposal text here."""
import json
import sqlite3
from datetime import UTC, datetime

from .common import canonical, fingerprint, now


def record(conn: sqlite3.Connection, event: str, decision: str, *,
           evaluation: dict | None = None, task_id: str | None = None,
           action_id: str | None = None, request_id: str | None = None,
           scope_id: str | None = None) -> None:
    meta = evaluation or {}
    conn.execute(
        """INSERT INTO audit (timestamp,event_type,task_id,action_id,request_id,
           policy_version,level,matched_rules,decision,reasons,scope_id)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (now(), event, fingerprint(task_id) if task_id else None,
         fingerprint(action_id) if action_id else None, request_id, meta.get("policy_version", 1),
         meta.get("level"), canonical(meta.get("matched_rules", [])), decision,
         canonical(meta.get("reasons", [event])), scope_id or meta.get("scope_id")),
    )


def events(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r, matched_rules=json.loads(r["matched_rules"]), reasons=json.loads(r["reasons"]))
            for r in conn.execute("SELECT * FROM audit ORDER BY seq")]


def stats(conn: sqlite3.Connection) -> dict:
    total, auto, denied, oldest = conn.execute(
        """SELECT count(*), count(CASE WHEN level='auto' THEN 1 END),
           count(CASE WHEN level='deny' THEN 1 END),
           min(CASE WHEN status IN ('pending','deferred') THEN created_at END)
           FROM requests"""
    ).fetchone()
    approved, grouped, batches = conn.execute(
        """SELECT count(*), count(batch_id), count(DISTINCT batch_id)
           FROM decisions WHERE outcome='approved'"""
    ).fetchone()
    age = (datetime.now(UTC) - datetime.fromisoformat(oldest)).total_seconds() if oldest else 0
    return {
        "requests": total, "automatic_approval_rate": round(auto / total, 6) if total else 0,
        "human_approval_count": approved, "batch_approval_count": batches,
        "batch_approved_actions": grouped, "denied_action_count": denied,
        "oldest_pending_seconds": max(0, int(age)),
        "estimated_interruptions_avoided": auto + grouped - batches,
    }
