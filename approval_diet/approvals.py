"""State transitions inside one storage.transaction per command."""
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from . import audit, scopes
from .classifier import classify, validate_action
from .common import canonical, fingerprint, now
from .digest import build_digest
from .paths import local_path
from .policy import LOCAL


class Conflict(ValueError):
    """An operation is incompatible with the current authorization state."""


def _expiry(timestamp: str) -> str:
    end = datetime.fromisoformat(timestamp) + timedelta(hours=24)
    return end.isoformat(timespec="microseconds").replace("+00:00", "Z")


class Approvals:
    def __init__(self, conn: sqlite3.Connection, policy: dict, root: Path):
        self.conn = conn
        self.policy = policy
        self.root = root
        self.policy_hash = fingerprint([str(root.resolve()), policy])

    def _resource_stamp(self, action: dict) -> str | None:
        if action["action"] not in LOCAL:
            return None
        stamps = []
        for resource in action["resources"]:
            path = local_path(self.root, resource)
            try:
                info = path.lstat()
            except FileNotFoundError:
                stamps.append(None)
            else:
                stamps.append([info.st_dev, info.st_ino, info.st_mode, info.st_size,
                               info.st_mtime_ns, info.st_ctime_ns])
        return fingerprint(stamps)

    def evaluate(self, action: dict, scope_id: str | None = None) -> dict:
        validate_action(action)
        task = self.conn.execute("SELECT * FROM tasks WHERE task_id=?",
                                 (action["task_id"],)).fetchone()
        result = classify(action, self.policy, self.root, dict(task) if task else None)
        if scope_id is not None and result["scope_eligible"]:
            if scopes.applicable(self.conn, scope_id, action, result["level"], self.root):
                result.update(base_level=result["level"], level="auto", scope_id=scope_id,
                              required_authorization="scope")
                result["reasons"].append("active_grant")
        return result

    def _get(self, request_id: str) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM requests WHERE request_id=?", (request_id,)).fetchone()
        if row is None:
            raise Conflict("unknown request ID, check request or digest output")
        return row

    def _event(self, row: sqlite3.Row, event: str, decision: str) -> None:
        audit.record(self.conn, event, decision, evaluation=json.loads(row["evaluation"]),
                     task_id=row["task_id"], action_id=row["action_id"], request_id=row["request_id"])

    def _check(self, row: sqlite3.Row) -> None:
        action = json.loads(row["proposal"])
        if row["expires_at"] and now() >= row["expires_at"]:
            raise Conflict("authorization expired, submit a fresh action ID")
        if row["policy_hash"] != self.policy_hash or row["fingerprint"] != fingerprint(action):
            raise Conflict("stale policy or action, review and submit a fresh action ID")
        original = json.loads(row["evaluation"])
        if self.evaluate(action, original["scope_id"]) != original:
            raise Conflict("policy, task, path or scope no longer matches, submit a fresh action ID")
        if self._resource_stamp(action) != row["resource_stamp"]:
            raise Conflict("target changed since submission, review and submit a fresh action ID")

    def status(self, request_id: str) -> dict:
        row = self._get(request_id)
        result = {k: row[k] for k in ("request_id", "fingerprint", "status", "created_at", "expires_at")}
        result.update(json.loads(row["evaluation"]))
        if row["status"] in ("pending", "deferred", "authorized"):
            try:
                self._check(row)
            except Conflict as exc:
                result.update(status="stale", error=str(exc))
        return result

    def show(self, request_id: str) -> dict:
        proposal = self._get(request_id)["proposal"]
        return {**self.status(request_id), "proposal": json.loads(proposal) if proposal else None}

    def request(self, action: dict, scope_id: str | None = None) -> dict:
        validate_action(action)
        digest = fingerprint(action)
        old = self.conn.execute("SELECT * FROM requests WHERE action_id=?",
                                (action["action_id"],)).fetchone()
        if old:
            if old["fingerprint"] != digest:
                raise Conflict("action_id already bound to different content")
            return self.status(old["request_id"])
        result = self.evaluate(action, scope_id)
        level = result["level"]
        state = {"auto": "authorized", "deny": "denied"}.get(level, "pending")
        created = now()
        expires = _expiry(created) if state == "authorized" else None
        stamp = self._resource_stamp(action) if level != "deny" else None
        rid = "req_" + fingerprint([self.policy_hash, digest, stamp])[:32]
        self.conn.execute(
            """INSERT INTO requests (request_id,action_id,task_id,fingerprint,proposal,
               policy_hash,evaluation,level,status,created_at,expires_at,resource_stamp)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (rid, action["action_id"], action["task_id"], digest,
             None if level == "deny" else canonical(action), self.policy_hash,
             canonical(result), level, state, created, expires, stamp),
        )
        self._event(self._get(rid), "requested", state)
        return self.status(rid)

    def digest(self, snapshot_id: str | None = None) -> dict:
        if snapshot_id is not None:
            row = self.conn.execute("SELECT report FROM digests WHERE snapshot_id=?",
                                    (snapshot_id,)).fetchone()
            if row is None:
                raise Conflict("unknown snapshot ID, use the ID from a saved digest")
            return json.loads(row["report"])
        items, members, stale = [], [], []
        for row in self.conn.execute(
            "SELECT * FROM requests WHERE status IN ('pending','deferred') ORDER BY request_id"
        ):
            try:
                self._check(row)
            except Conflict:
                stale.append(row["request_id"])
                continue
            action = json.loads(row["proposal"])
            evaluation = json.loads(row["evaluation"])
            item = {k: row[k] for k in ("request_id", "task_id", "fingerprint",
                                       "level", "status", "created_at")}
            item.update({k: action[k] for k in ("description", "action", "resources")})
            item.update({k: evaluation[k] for k in ("blast_radius", "reversible", "reasons", "risk")})
            item["rollback"] = action.get("rollback", "")
            items.append(item)
            if row["level"] == "batch" and row["status"] == "pending":
                members.append([row["request_id"], row["fingerprint"]])
        batch_id = None
        if members:
            batch_id = "bat_" + fingerprint(members)[:32]
            self.conn.execute(
                "INSERT OR IGNORE INTO batches(batch_id,members,created_at) VALUES (?,?,?)",
                (batch_id, canonical(members), now()),
            )
        report = {**build_digest(items, batch_id), "stale": stale}
        report["snapshot_id"] = "dig_" + fingerprint(report)[:32]
        self.conn.execute(
            "INSERT OR IGNORE INTO digests VALUES (?,?,?)",
            (report["snapshot_id"], now(), canonical(report)),
        )
        return report

    def decide(self, request_id: str, outcome: str, batch_id: str | None = None) -> dict:
        row = self._get(request_id)
        if outcome not in ("approved", "rejected", "deferred"):
            raise ValueError("unknown decision")
        state = row["status"]
        previous = self.conn.execute("SELECT * FROM decisions WHERE request_id=?",
                                     (request_id,)).fetchone()
        if (previous and previous["outcome"] == outcome) or state == outcome == "deferred":
            return self.status(request_id)
        if state not in ("pending", "deferred"):
            raise Conflict("request already finalized, use status")
        timestamp = now()
        if outcome == "approved":
            self._check(row)
        if outcome != "deferred":
            self.conn.execute("INSERT INTO decisions VALUES (?,?,?,?)",
                              (request_id, outcome, batch_id, timestamp))
        new_state = "authorized" if outcome == "approved" else outcome
        self.conn.execute("UPDATE requests SET status=?, expires_at=? WHERE request_id=?",
                          (new_state, _expiry(timestamp) if outcome == "approved" else None, request_id))
        self._event(row, "batch_review" if batch_id else "individual_review", outcome)
        return self.status(request_id)

    def approve_batch(self, batch_id: str) -> dict:
        batch = self.conn.execute("SELECT * FROM batches WHERE batch_id=?", (batch_id,)).fetchone()
        if batch is None:
            raise Conflict("batch not found, run digest first")
        members = json.loads(batch["members"])
        if not batch["applied_at"]:
            for rid, digest in members:
                row = self._get(rid)
                if (row["status"] != "pending" or row["level"] != "batch"
                        or row["fingerprint"] != digest):
                    raise Conflict("batch membership changed, regenerate the digest")
                self.decide(rid, "approved", batch_id)
            self.conn.execute("UPDATE batches SET applied_at=? WHERE batch_id=?", (now(), batch_id))
        return {"batch_id": batch_id, "requests": [self.status(rid) for rid, _ in members]}

    def consume(self, request_id: str, action: dict) -> dict:
        row = self._get(request_id)
        if row["status"] != "authorized":
            raise Conflict("no unused authorization, check status")
        validate_action(action)
        if fingerprint(action) != row["fingerprint"] or canonical(action) != row["proposal"]:
            raise Conflict("action differs from reviewed proposal")
        self._check(row)
        scope_id = json.loads(row["evaluation"])["scope_id"]
        if scope_id:
            scopes.spend(self.conn, scope_id)
        changed = self.conn.execute(
            "UPDATE requests SET status='consumed' WHERE request_id=? AND status='authorized'",
            (request_id,),
        )
        if changed.rowcount != 1:
            raise Conflict("authorization already used")
        self._event(row, "consumed", "consumed")
        return {"request_id": request_id, "fingerprint": row["fingerprint"], "consumed": True}
