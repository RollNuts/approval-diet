"""Exercise the public command-line interface with disposable local projects."""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]


class CLITests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / "project"
        self.inputs = Path(temp.name)
        self.call("init")

    def invoke(self, *args: str | Path) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "approval_diet", "--root", str(self.project),
                               *map(str, args)], cwd=REPO, capture_output=True, text=True,
                              check=False, timeout=15)

    def call(self, *args: str | Path, code: int = 0) -> Any:
        result = self.invoke(*args)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        if code:
            self.assertFalse(result.stdout)
            error = json.loads(result.stderr)
            self.assertEqual(error["exit_code"], code)
            self.assertTrue(error["error"])
            return error
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)

    def save(self, name: str, data: dict) -> Path:
        path = self.inputs / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def action(self, name: str, kind: str = "file.write") -> Path:
        return self.save(name + ".json", {
            "action": kind, "action_id": name, "task_id": "task-01", "reversible": True,
            "resources": ["workspace/draft.md" if kind.startswith("file.") else "target-01"],
            "description": "Edit draft", "rollback": "Restore snapshot", "payload_sha256": "a" * 64,
        })

    def test_init_preserves_policy_and_rejects_missing_policy_on_existing_db(self) -> None:
        path = self.project / "approval-diet.json"
        policy = json.loads(path.read_text(encoding="utf-8"))
        policy["wip_limit"] = 1
        path.write_text(json.dumps(policy), encoding="utf-8")
        self.assertTrue(self.call("init")["initialized"])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["wip_limit"], 1)
        self.assertTrue(self.call("policy", "validate")["valid"])
        self.assertEqual([e["event_type"] for e in self.call("audit")], ["initialized"])
        path.unlink()
        self.call("init", code=3)

    def test_exit_codes_and_json(self) -> None:
        self.call("classify", self.inputs / "missing", code=1)
        self.call("request", self.save("bad.json", {"action": "file.read"}), code=2)
        self.call("approve", code=2)
        self.call("approve", "r1", "--batch", "b1", code=2)
        self.call("approve", "unknown", code=3)
        self.call("no-such-command", code=2)
        forbidden = self.action("a-denied", "credential.disclose")
        self.assertEqual(self.call("classify", forbidden)["level"], "deny")
        self.assertEqual(self.call("request", forbidden)["status"], "denied")
        self.assertEqual(self.call("stats")["denied_action_count"], 1)

    def test_bundled_actions_and_archived_digest(self) -> None:
        samples = REPO / "examples" / "actions"
        decisions = {}
        for filename, level in (("auto-read", "auto"), ("batch-outline", "batch"),
                                ("batch-checklist", "batch"), ("ask-publish", "ask"),
                                ("deny-secret", "deny")):
            path = samples / (filename + ".json")
            result = self.call("request", path)
            self.assertEqual(result["level"], level)
            decisions[filename] = result["request_id"]
        digest = self.call("digest", "--format", "json")
        self.assertEqual(digest["total_pending"], 3)
        self.assertEqual(digest["groups"][0]["risk"], "low")
        self.call("approve", "--batch", digest["batch_id"])
        path = samples / "batch-outline.json"
        receipt = self.call("consume", decisions["batch-outline"], path)
        self.assertTrue(receipt["consumed"])
        self.call("consume", decisions["batch-outline"], path, code=3)
        self.assertEqual(self.call("status", decisions["ask-publish"])["status"], "pending")
        current = self.call("digest", "--format", "json")
        self.assertNotEqual(current["snapshot_id"], digest["snapshot_id"])
        self.assertEqual(current["total_pending"], 1)
        archived = self.call("digest", "--snapshot", digest["snapshot_id"], "--format", "json")
        self.assertEqual(archived, digest)

    def test_dry_run_and_consumption(self) -> None:
        path = self.action("a-read", "file.read")
        preview = self.call("--dry-run", "request", path)
        self.assertTrue(preview["dry_run"])
        self.assertEqual(preview["preview"]["status"], "authorized")
        self.assertEqual(self.call("stats")["requests"], 0)
        rid = self.call("request", path)["request_id"]
        self.assertEqual(self.call("show", rid)["proposal"], json.loads(path.read_text(encoding="utf-8")))
        self.assertEqual(self.call("request", path)["request_id"], rid)
        preview = self.call("consume", rid, path, "--dry-run")
        self.assertTrue(preview["dry_run"])
        self.assertNotIn("consumed", preview)
        self.assertEqual(self.call("status", rid)["status"], "authorized")
        self.assertTrue(self.call("consume", rid, path)["consumed"])
        self.call("consume", rid, path, code=3)
        self.assertEqual(self.call("status", rid)["status"], "consumed")

    def test_batch_review_keeps_ask_separate(self) -> None:
        first, second, third = [self.call("request", self.action(key, kind))["request_id"] for key, kind
                                in (("a-one", "file.write"), ("a-two", "file.write"),
                                    ("a-publish", "publish.public"))]
        summary = self.call("digest", "--format", "json")
        batch = summary["batch_id"]
        self.assertEqual(summary["total_pending"], 3)
        self.assertEqual(summary["total_batch"], 2)
        self.assertEqual(summary["ask"][0]["request_id"], third)
        output = self.invoke("digest", "--format", "markdown")
        self.assertEqual(output.returncode, 0)
        self.assertIn(batch, output.stdout)
        self.call("approve", first, third, code=3)
        self.assertEqual(self.call("status", first)["status"], "pending")
        result = self.call("approve", "--batch", batch)
        self.assertEqual({r["request_id"] for r in result["requests"]}, {first, second})
        self.assertEqual(self.call("status", third)["status"], "pending")
        self.assertEqual(self.call("approve", third)["status"], "authorized")

    def test_selected_decisions_are_atomic_and_defer_can_be_revisited(self) -> None:
        first, second = [self.call("request", self.action(key))["request_id"]
                         for key in ("action-1", "action-2")]
        self.call("reject", first, "missing", code=3)
        self.assertEqual(self.call("status", first)["status"], "pending")
        self.assertEqual(self.call("defer", first)["status"], "deferred")
        self.assertEqual(self.call("digest", "--format", "json")["total_deferred"], 1)
        self.assertEqual(self.call("reject", first)["status"], "rejected")
        self.assertEqual(self.call("approve", second)["status"], "authorized")

    def test_scope_quota_and_revoke(self) -> None:
        current = datetime.now(UTC)
        scope = self.save("scope.json", {
            "id": "grant-1", "actions": ["file.write"], "workspace": "./workspace",
            "max_level": "batch", "max_actions": 1,
            "created_at": (current - timedelta(minutes=1)).isoformat(),
            "expires_at": (current + timedelta(minutes=1)).isoformat(),
        })
        self.assertEqual(self.call("scope", "grant", scope, "--dry-run")["preview"]["status"], "active")
        self.assertEqual(self.call("scope", "list"), [])
        self.call("scope", "grant", scope)
        action = self.action("a-scoped")
        rid = self.call("request", action, "--scope", "grant-1")["request_id"]
        self.assertEqual(self.call("status", rid)["level"], "auto")
        policy = self.project / "approval-diet.json"
        original = policy.read_bytes()
        policy.write_bytes(b"{")
        self.call("scope", "revoke", "grant-1")
        self.call("scope", "revoke", "grant-1")
        policy.write_bytes(original)
        self.assertTrue(self.call("scope", "list")[0]["revoked"])
        self.call("consume", rid, action, code=3)
        self.assertEqual([e["event_type"] for e in self.call("audit")].count("scope_revoked"), 1)

    def test_offline_queue_influences_action_review(self) -> None:
        fixture = self.save("issue.json", {
            "task_id": "task-01", "status": "ready",
            "body": "---\napproval-level: ask\nrisk: high\nscope: local\nreversible: true\n---\n",
        })
        self.call("queue", fixture, "--dry-run")
        self.assertEqual(self.call("queue"), [])
        self.assertEqual(self.call("queue", fixture)[0]["level"], "ask")
        self.assertEqual(self.call("queue")[0]["task_id"], "task-01")
        action = self.action("a-file", "file.read")
        self.assertEqual(self.call("classify", action)["level"], "ask")
