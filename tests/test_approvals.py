"""Transactional authorization tests using a fresh on-disk database per test."""
import copy
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from approval_diet import audit, issues, scopes
from approval_diet.approvals import Approvals, Conflict
from approval_diet.policy import DEFAULT_POLICY, validate_policy
from approval_diet.storage import transaction


def proposal(action_id: str, kind: str = "file.write", **overrides: object) -> dict:
    return {
        "action_id": action_id, "task_id": "task-01", "action": kind,
        "resources": ["workspace/draft.md"], "description": "Update draft",
        "reversible": True, "rollback": "Restore saved revision", "payload_sha256": "a" * 64,
        **overrides,
    }


class ApprovalTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "workspace").mkdir()
        (self.root / "workspace" / "draft.md").write_text("Draft", encoding="utf-8")
        self.set_policy(copy.deepcopy(DEFAULT_POLICY))
        with transaction(self.root, initialize=True):
            pass

    def set_policy(self, policy: dict) -> None:
        self.policy = validate_policy(policy, self.root)
        (self.root / "approval-diet.json").write_text(json.dumps(policy), encoding="utf-8")

    @contextmanager
    def service(self, *, preview: bool = False):
        with transaction(self.root, dry_run=preview) as conn:
            yield Approvals(conn, self.policy, self.root)

    def grant(self, limit: int = 1) -> dict:
        clock = datetime.now(UTC)
        spec = {
            "id": "grant-one", "actions": ["file.write", "file.read"], "workspace": "workspace",
            "max_level": "batch", "max_actions": limit,
            "created_at": (clock - timedelta(minutes=1)).isoformat(),
            "expires_at": (clock + timedelta(minutes=3)).isoformat(),
        }
        with transaction(self.root) as conn:
            return scopes.grant(conn, spec, self.policy, self.root)

    def test_duplicate_identity_and_modified_request(self) -> None:
        original = proposal("op-01")
        with self.service() as service:
            first = service.request(original)
            retry = service.request(dict(reversed(original.items())))
            self.assertEqual(first, retry)
            self.assertEqual(first["status"], "pending")
        with self.assertRaises(Conflict), self.service() as service:
            service.request({**original, "payload_sha256": "b" * 64})
        with transaction(self.root) as conn:
            self.assertEqual(audit.stats(conn)["requests"], 1)
            self.assertEqual(len(audit.events(conn)), 1)

    def test_changed_contents_and_multiple_consumption(self) -> None:
        original = proposal("op-01")
        with self.service() as service:
            rid = service.request(original)["request_id"]
            self.assertEqual(service.decide(rid, "approved")["status"], "authorized")
        for changes in ({"description": "Changed"}, {"resources": ["workspace/other.md"]},
                        {"rollback": "Different backup"}, {"payload_sha256": "b" * 64}):
            with self.subTest(changes=changes), self.assertRaises(Conflict), self.service() as service:
                service.consume(rid, {**original, **changes})
        with self.service() as service:
            self.assertEqual(service.status(rid)["status"], "authorized")
            self.assertTrue(service.consume(rid, original)["consumed"])
            self.assertEqual(service.request(original)["status"], "consumed")
            self.assertEqual(service.decide(rid, "approved")["status"], "consumed")
        with self.assertRaises(Conflict), self.service() as service:
            service.consume(rid, original)

    def test_concurrent_requests_decisions_and_consumptions(self) -> None:
        action = proposal("op-1")

        def race(method, workers: int = 4) -> list:
            barrier = Barrier(workers)

            def attempt(_: int):
                barrier.wait(timeout=10)
                try:
                    with self.service() as service:
                        return method(service)
                except Conflict:
                    return None

            with ThreadPoolExecutor(max_workers=workers) as pool:
                return list(pool.map(attempt, range(workers)))

        receipts = race(lambda svc: svc.request(action))
        self.assertTrue(all(row is not None for row in receipts))
        ids = {row["request_id"] for row in receipts}
        self.assertEqual(len(ids), 1)
        rid = ids.pop()
        decisions = race(lambda svc: svc.decide(rid, "approved"))
        self.assertTrue(all(row and row["status"] == "authorized" for row in decisions))
        uses = race(lambda svc: svc.consume(rid, action))
        self.assertEqual(sum(bool(row and row["consumed"]) for row in uses), 1)
        with transaction(self.root) as conn:
            self.assertEqual(audit.stats(conn)["human_approval_count"], 1)
            self.assertEqual(len(audit.events(conn)), 3)

    def test_simultaneous_conflicting_decisions_have_one_winner(self) -> None:
        action = proposal("race")
        with self.service() as service:
            rid = service.request(action)["request_id"]
        barrier = Barrier(2)

        def decide(outcome: str) -> str:
            barrier.wait(timeout=10)
            try:
                with self.service() as service:
                    return service.decide(rid, outcome)["status"]
            except Conflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(decide, ["approved", "rejected"]))
        self.assertEqual(result.count("conflict"), 1)
        with self.service() as service:
            self.assertIn(service.status(rid)["status"], result)
        with transaction(self.root) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM decisions").fetchone()[0], 1)
            self.assertEqual(len(audit.events(conn)), 2)

    def test_matching_digest_snapshots_exclude_individual_and_future_requests(self) -> None:
        with self.service() as service:
            first = service.request(proposal("batch-1"))
            second = service.request(proposal("batch-2"))
            ask = service.request(proposal("ask-1", "publish.public", resources=["channel-01"]))
            digest = service.digest()
            self.assertEqual(digest["batch_id"], service.digest()["batch_id"])
            self.assertEqual([r["request_id"] for r in digest["ask"]], [ask["request_id"]])
            groups = digest["groups"]
            self.assertEqual(len(groups), 1)
            self.assertEqual({r["request_id"] for r in groups[0]["items"]},
                             {first["request_id"], second["request_id"]})
            late = service.request(proposal("batch-late"))
            service.approve_batch(digest["batch_id"])
            service.approve_batch(digest["batch_id"])
            self.assertEqual(service.status(late["request_id"])["status"], "pending")
            self.assertEqual(service.status(ask["request_id"])["status"], "pending")
            for row in (first, second):
                self.assertEqual(service.status(row["request_id"])["status"], "authorized")
        with transaction(self.root) as conn:
            self.assertEqual(audit.stats(conn)["batch_approval_count"], 1)

    def test_defer_reject_and_atomic_batch_conflict(self) -> None:
        with self.service() as service:
            ids = sorted(service.request(proposal(f"op-{i}"))["request_id"] for i in range(3))
            batch = service.digest()["batch_id"]
            service.decide(ids[-1], "deferred")
            service.decide(ids[-1], "deferred")
        with self.assertRaises(Conflict), self.service() as service:
            service.approve_batch(batch)
        with self.service() as service:
            self.assertEqual([service.status(r)["status"] for r in ids],
                             ["pending", "pending", "deferred"])
            next_digest = service.digest()
            self.assertNotEqual(next_digest["batch_id"], batch)
            self.assertEqual(next_digest["total_deferred"], 1)
            self.assertEqual(next_digest["total_pending"], 2)
            service.decide(ids[0], "approved")
            service.decide(ids[1], "rejected")
            self.assertEqual(service.decide(ids[1], "rejected")["status"], "rejected")
            self.assertEqual(service.decide(ids[2], "approved")["status"], "authorized")
        with self.assertRaises(Conflict), self.service() as service:
            service.decide(ids[1], "approved")

    def test_policy_change_invalidates_approved_and_pending(self) -> None:
        approved, pending = proposal("yes"), proposal("wait")
        with self.service() as service:
            rid = service.request(approved)["request_id"]
            service.decide(rid, "approved")
            pending_rid = service.request(pending)["request_id"]
            review = service.digest()["batch_id"]
        self.set_policy({**self.policy, "wip_limit": self.policy["wip_limit"] + 1})
        with self.assertRaises(Conflict), self.service() as service:
            service.consume(rid, approved)
        with self.assertRaises(Conflict), self.service() as service:
            service.approve_batch(review)
        with self.service() as service:
            self.assertEqual(service.status(rid)["status"], "stale")
            self.assertEqual(service.status(pending_rid)["status"], "stale")
            self.assertIsNone(service.digest()["batch_id"])

    def test_changed_task_state_invalidates_authorization(self) -> None:
        action = proposal("read", "file.read")
        with self.service() as service:
            rid = service.request(action)["request_id"]
        fixture = {"task_id": "task-01", "status": "blocked", "body":
                   "---\napproval-level: auto\nrisk: low\nscope: workspace\nreversible: true\n---"}
        with transaction(self.root) as conn:
            issues.triage(conn, fixture, self.policy["wip_limit"])
        with self.assertRaises(Conflict), self.service() as service:
            service.consume(rid, action)

    def test_show_bound_proposal_and_detect_workspace_change(self) -> None:
        action = proposal("write-revision")
        with self.service() as service:
            rid = service.request(action)["request_id"]
            disclosure = proposal("secret", "credential.disclose", resources=["object-1"])
            denied = service.request(disclosure)
            self.assertEqual(service.show(rid)["proposal"], action)
            self.assertIsNone(service.show(denied["request_id"])["proposal"])
            service.decide(rid, "approved")
        (self.root / "workspace" / "draft.md").write_text("Changed revision", encoding="utf-8")
        with self.assertRaises(Conflict), self.service() as service:
            service.consume(rid, action)
        with self.service() as service:
            self.assertEqual(service.status(rid)["status"], "stale")

    def test_symlink_substitution_between_review_and_consume(self) -> None:
        action = proposal("edit-symlink", resources=["workspace/new.md"])
        with self.service() as service:
            rid = service.request(action)["request_id"]
            service.decide(rid, "approved")
        try:
            (self.root / "workspace" / "new.md").symlink_to(self.root / "approval-diet.json")
        except (NotImplementedError, OSError):
            self.skipTest("symlinks unavailable")
        with self.assertRaises(Conflict), self.service() as service:
            service.consume(rid, action)

    def test_scope_cannot_override_mandatory_human_or_denial(self) -> None:
        self.grant()
        rules = [{**r, "human_required": True} if r["action"] == "file.write" else r
                 for r in self.policy["rules"]]
        self.set_policy({**self.policy, "rules": rules})
        with self.service() as service:
            for level, status, action in (
                ("batch", "pending", proposal("batch")),
                ("ask", "pending", proposal("ask", external=True)),
                ("deny", "denied", proposal("deny", credentials=True)),
            ):
                decision = service.request(action, "grant-one")
                self.assertEqual((decision["level"], decision["status"]), (level, status))
                self.assertIsNone(decision["scope_id"])

    def test_revocation_and_expiration_apply_at_consumption(self) -> None:
        grant = self.grant()
        action = proposal("op-01")
        with self.service() as service:
            result = service.request(action, grant["id"])
            self.assertEqual((result["level"], result["scope_id"]), ("auto", grant["id"]))
            rid = result["request_id"]
        with patch("approval_diet.scopes._now", return_value=grant["expires_at"]):
            with self.assertRaises(Conflict), self.service() as service:
                service.consume(rid, action)
        with transaction(self.root) as conn:
            scopes.revoke(conn, grant["id"])
        with self.assertRaises(Conflict), self.service() as service:
            service.consume(rid, action)
        with self.service() as service:
            self.assertEqual(service.status(rid)["status"], "stale")

    def test_scope_counter_allows_only_one_consumption(self) -> None:
        self.grant(limit=1)
        with self.service() as service:
            first, second = proposal("one"), proposal("two")
            first_rid = service.request(first, "grant-one")["request_id"]
            second_rid = service.request(second, "grant-one")["request_id"]
            self.assertTrue(service.consume(first_rid, first)["consumed"])
        with self.assertRaises(Conflict), self.service() as service:
            service.consume(second_rid, second)
        with transaction(self.root) as conn:
            grant = scopes.list_scopes(conn)[0]
            self.assertEqual((grant["used"], grant["status"]), (1, "exhausted"))

    def test_expiration_and_rollback_of_preview(self) -> None:
        action = proposal("preview", "file.read")
        with self.service(preview=True) as service:
            rid = service.request(action)["request_id"]
        with transaction(self.root) as conn:
            self.assertEqual(audit.stats(conn)["requests"], 0)
        with self.service() as service:
            issued = service.request(action)
            self.assertEqual(issued["request_id"], rid)
        with self.service(preview=True) as service:
            self.assertTrue(service.consume(rid, action)["consumed"])
        with self.service() as service:
            self.assertEqual(service.status(rid)["status"], "authorized")
        with patch("approval_diet.approvals.now", return_value=issued["expires_at"]):
            with self.assertRaises(Conflict), self.service() as service:
                service.consume(rid, action)

    def test_pending_age_counts_deferred_work(self) -> None:
        action = proposal("age")
        with self.service() as service:
            rid = service.request(action)["request_id"]
            service.decide(rid, "deferred")
        with transaction(self.root) as conn:
            old = datetime.now(UTC) - timedelta(minutes=5)
            conn.execute("UPDATE requests SET created_at=? WHERE request_id=?",
                         (old.isoformat(), rid))
            self.assertGreaterEqual(audit.stats(conn)["oldest_pending_seconds"], 300)
        with self.service() as service:
            service.decide(rid, "rejected")
        with transaction(self.root) as conn:
            self.assertEqual(audit.stats(conn)["oldest_pending_seconds"], 0)

    def test_redacted_append_only_audit_and_aggregate_stats(self) -> None:
        action = proposal("opaque-sensitive-ID", "file.read", task_id="opaque-task-marker",
                          resources=["workspace/private-name.md"], description="Private sample marker",
                          rollback="Private restore note")
        with self.service() as service:
            rid = service.request(action)["request_id"]
            service.consume(rid, action)
            for i in range(2):
                service.request(proposal(f"edit-{i}"))
            ask = service.request(proposal("send", "message.send", resources=["channel-1"]))
            denied = service.request(proposal("deny", "credential.disclose", resources=["object-1"]))
            self.assertEqual(denied["status"], "denied")
            service.approve_batch(service.digest()["batch_id"])
            service.decide(ask["request_id"], "approved")
        with transaction(self.root) as conn:
            self.assertEqual(audit.stats(conn), {
                "requests": 5, "automatic_approval_rate": 0.2, "human_approval_count": 3,
                "batch_approval_count": 1, "batch_approved_actions": 2, "denied_action_count": 1,
                "oldest_pending_seconds": 0, "estimated_interruptions_avoided": 2,
            })
            log = audit.events(conn)
            encoded = json.dumps(log)
            for field in ("task_id", "action_id", "description", "rollback", "payload_sha256"):
                self.assertNotIn(action[field], encoded)
            self.assertNotIn(action["resources"][0], encoded)
            self.assertEqual(log[0]["request_id"], rid)
            self.assertEqual(log[0]["level"], "auto")
            self.assertEqual(log[0]["matched_rules"], ["local-read"])
            self.assertEqual(log[0]["policy_version"], 1)
            for statement in ("UPDATE audit SET decision='changed'", "DELETE FROM audit"):
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(statement)
