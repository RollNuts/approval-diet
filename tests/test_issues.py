import io
import json
import runpy
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from approval_diet.issues import (
    LEVELS, RISKS, STATUSES, assess, metadata_floor, parse_frontmatter, queue, triage,
)
from approval_diet.storage import transaction

ROOT = Path(__file__).resolve().parents[1]
BODY = "---\napproval-level: auto\nrisk: low\nscope: local-workspace\nreversible: true\n---"


class MetadataTests(unittest.TestCase):
    def test_exact_fields_and_ignored_prose(self):
        body = BODY.replace("\n", "\r\n") + "\r\n---\nrisk: high\n---\n$(echo ignored)"
        self.assertEqual(parse_frontmatter(body), {
            "approval-level": "auto", "risk": "low", "scope": "local-workspace",
            "reversible": True,
        })

    def test_restricted_syntax_and_types(self):
        for body in [
            None, "", "summary\n" + BODY, BODY[:-1], BODY.replace("risk: low", "risk: &x low"),
            BODY.replace("scope: local-workspace", "risk: high"), BODY.replace("scope", "path"),
            BODY.replace("local-workspace", "../other"), BODY.replace("local-workspace", "*"),
            BODY.replace("true", "yes"), BODY.replace("low", "LOW"), BODY.replace("auto", "all"),
            BODY.replace("low", "low\nextra: tag"), BODY.replace("auto", "$(echo ignored)"),
        ]:
            with self.subTest(body=body), self.assertRaises(ValueError):
                parse_frontmatter(body)
        hints = parse_frontmatter(BODY)
        for changed in ({"reversible": 1}, {"risk": []}, {"admin": True}, {"scope": None}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                metadata_floor(hints | changed)

    def test_hints_only_raise_floor(self):
        hints = parse_frontmatter(BODY)
        self.assertEqual(metadata_floor(hints), "auto")
        self.assertEqual(metadata_floor(hints | {"risk": "medium"}), "batch")
        self.assertEqual(metadata_floor(hints | {"risk": "high"}), "ask")
        self.assertEqual(metadata_floor(hints | {"reversible": False}), "ask")
        self.assertEqual(metadata_floor(hints | {"approval-level": "deny"}), "deny")
        self.assertEqual(assess(hints, "ready", 0, 3, ["risk:high"])["level"], "ask")
        self.assertEqual(assess(hints, "ready", 0, 3, ["approval:deny"])["status"], "blocked")

    def test_templates_and_fixtures(self):
        templates = list((ROOT / ".github/ISSUE_TEMPLATE").glob("*.md"))
        self.assertEqual(len(templates), 4)
        for template in templates:
            body = template.read_text(encoding="utf-8").split("\n---\n", 1)[1]
            parse_frontmatter(body)
        for fixture in (ROOT / "examples/issues").glob("*.json"):
            parse_frontmatter(json.loads(fixture.read_text(encoding="utf-8"))["body"])


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        with transaction(self.root, initialize=True):
            pass

    def submit(self, task_id, status="in-progress", body=BODY):
        with transaction(self.root) as conn:
            return triage(conn, dict(task_id=task_id, status=status, body=body), 3)

    def test_concurrent_wip_limit_and_reentry(self):
        with ThreadPoolExecutor(max_workers=6) as workers:
            results = list(workers.map(self.submit, [f"task-{i}" for i in range(6)]))
        active = [row["task_id"] for row in results if row["status"] == "in-progress"]
        excess = [row["task_id"] for row in results if row["wip_violation"]]
        self.assertEqual(len(active), 3)
        self.assertEqual(len(excess), 3)
        self.assertFalse(self.submit(active[0])["wip_violation"])
        self.assertEqual(self.submit(excess[0])["status"], "blocked")
        self.submit(active[0], "done")
        self.assertFalse(self.submit(excess[0])["wip_violation"])
        with transaction(self.root) as conn:
            rows = queue(conn)
        self.assertEqual(len(rows), 6)
        self.assertEqual(sum(row["status"] == "in-progress" for row in rows), 3)

    def test_reimport_cannot_weaken_or_store_prose(self):
        self.submit("id", body=BODY.replace("low", "high") + "\nignored")
        self.assertEqual(self.submit("id")["level"], "ask")
        with transaction(self.root) as conn:
            self.assertNotIn("body", queue(conn)[0])
        for task_id, status in (("../x", "ready"), ("id", "running")):
            with self.subTest(task_id=task_id), self.assertRaises(ValueError):
                self.submit(task_id, status)


class WorkflowTests(unittest.TestCase):
    def simulate(self, body, others):
        adapter = runpy.run_path(str(ROOT / ".github/triage.py"))
        labels = adapter["LABELS"]
        expected = {f"{key}:{value}" for key, values in (
            ("approval", LEVELS), ("risk", RISKS), ("status", STATUSES)
        ) for value in values}
        self.assertEqual(set(labels), expected)
        existing = ["status:ready", "status:in-progress", "unrelated"]
        writes = []

        def fake(method, path, data=None):
            if method != "GET":
                writes.append((method, path, data))
            elif path == "/issues/4":
                return {"state": "open", "labels": [{"name": x} for x in existing], "body": body}
            elif path.startswith("/issues?"):
                return others + [{"number": 4}, {"number": 5, "pull_request": {}}]
            elif path.startswith("/labels?"):
                return []
            else:
                self.fail("unexpected API request")

        run = adapter["run"]
        event = {"issue": {"number": 4}, "action": "labeled", "label": {"name": "status:in-progress"}}
        output = io.StringIO()
        with patch.dict(run.__globals__, request=fake), redirect_stdout(output):
            run(event, 3)
        self.assertEqual({data["name"] for _, path, data in writes if path == "/labels"}, expected)
        self.assertNotIn("unrelated", str(writes))
        return writes, output.getvalue()

    def test_wip_and_managed_labels(self):
        writes, output = self.simulate(BODY, [{"number": i} for i in range(3)])
        self.assertIn("WIP limit exceeded", output)
        self.assertIn(("DELETE", "/issues/4/labels/status%3Ain-progress", None), writes)
        _, output = self.simulate(BODY, [{"number": 1}, {"number": 2}])
        self.assertEqual(output, "")

    def test_invalid_body_is_blocked_without_echoing_it(self):
        writes, output = self.simulate("$(echo invalid-body)", [])
        self.assertIn("Invalid issue metadata", output)
        self.assertIn(("POST", "/issues/4/labels",
                       {"labels": ["approval:deny", "risk:high", "status:blocked"]}), writes)
        self.assertNotIn("invalid-body", str(writes) + output)
