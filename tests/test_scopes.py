import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from approval_diet import scopes


class ScopeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "workspace" / "drafts"
        self.folder.mkdir(parents=True)
        self.db = self.root / "test.sqlite"
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(scopes.SCHEMA)
        self.now = self.enterContext(patch.object(scopes, "_now"))
        self.now.return_value = "2026-01-01T12:00:00.000000Z"
        example = Path(__file__).resolve().parents[1] / "examples" / "scope.json"
        self.spec = json.loads(example.read_text(encoding="utf-8"))
        self.spec["workspace"] = "workspace/drafts"
        self.action = {"action": "file.write", "resources": ["./workspace/drafts/note.md"]}

    def grant(self, **changes):
        policy = {"workspaces": ["./workspace"]}
        return scopes.grant(self.conn, {**self.spec, **changes}, policy, self.root)

    def applies(self, level="batch", **changes):
        return scopes.applicable(self.conn, "local-edit", {**self.action, **changes}, level, self.root)

    def test_time_window_is_half_open(self):
        self.grant(expires_at="2026-01-01T12:00:00.001+00:00")
        self.assertTrue(self.applies())
        self.now.return_value = "2026-01-01T12:00:00.000999Z"
        self.assertTrue(self.applies())
        self.now.return_value = "2026-01-01T12:00:00.001000Z"
        self.assertFalse(self.applies())
        self.assertEqual(scopes.list_scopes(self.conn)[0]["status"], "expired")
        with self.assertRaises(ValueError):
            scopes.spend(self.conn, "local-edit")

    def test_revoked_grant_never_replaced(self):
        self.assertFalse(self.applies())
        self.grant()
        result = scopes.revoke(self.conn, "local-edit")
        self.assertTrue(result["revoked"])
        self.assertFalse(self.applies())
        self.now.return_value = "2026-01-01T12:01:00.000000Z"
        self.assertEqual(scopes.revoke(self.conn, "local-edit"), result)
        with self.assertRaises(ValueError):
            scopes.spend(self.conn, "local-edit")
        with self.assertRaises(ValueError):
            self.grant()
        with self.assertRaises(ValueError):
            scopes.revoke(self.conn, "missing")

    def test_every_path_must_be_in_scope(self):
        self.grant()
        self.assertTrue(self.applies())
        self.assertFalse(self.applies(resources=[]))
        for path in ("workspace/drafts", "workspace/drafts2/f", "workspace/drafts/../f",
                     "workspace/drafts/*", "/workspace/drafts/f", "workspace/drafts/link?", None):
            with self.subTest(path=path):
                self.assertFalse(self.applies(resources=self.action["resources"] + [path]))

    def test_directory_replaced_by_symlink(self):
        self.grant()
        self.folder.rename(self.root / "other")
        try:
            self.folder.symlink_to(self.root / "other", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.assertFalse(self.applies())
        with self.assertRaises(ValueError):
            self.grant(id="linked")

    def test_outside_and_protected_directories_are_ineligible(self):
        (self.root / "workspace2").mkdir()
        (self.folder / ".git").mkdir()
        with self.assertRaises(ValueError):
            self.grant(workspace="workspace2")
        with self.assertRaises(ValueError):
            self.grant(workspace="workspace/drafts/.git")
        policy = {"workspaces": ["workspace"], "protected": ["workspace/Drafts"]}
        with self.assertRaises(ValueError):
            scopes.grant(self.conn, self.spec, policy, self.root)

    def test_only_explicit_levels_and_actions(self):
        self.grant()
        for level in ("ask", "deny", "unknown"):
            self.assertFalse(self.applies(level))
        self.assertFalse(self.applies(action="file.read"))
        self.assertFalse(self.applies(action="publish.public"))

    def test_optional_limit_and_auto_ceiling(self):
        del self.spec["max_actions"]
        self.grant(max_level="auto", actions=["file.read"])
        self.assertFalse(self.applies(action="file.read"))
        for _ in range(3):
            self.assertTrue(self.applies("auto", action="file.read"))
            scopes.spend(self.conn, "local-edit")
        self.assertEqual(scopes.list_scopes(self.conn)[0]["used"], 3)

    def test_concurrent_last_use(self):
        self.grant()
        self.conn.commit()

        def attempt(_):
            conn = sqlite3.connect(self.db)
            try:
                with conn:
                    scopes.spend(conn, "local-edit")
                return True
            except ValueError:
                return False
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(attempt, range(4))), 1)
        self.assertFalse(self.applies())
        self.assertEqual(scopes.list_scopes(self.conn)[0]["status"], "exhausted")

    def test_invalid_specifications_fail_closed(self):
        invalid = {
            "id": ["", "*", "a/b", "a" * 65],
            "workspace": [".", "..", "*", "workspace/missing", "workspace/../workspace", None],
            "max_level": ["ask", "deny", True],
            "max_actions": [None, 0, -1, 1.5, 2**63, True],
            "actions": ["file.write", [], [[]], ["file.*"], ["file.read"] * 2, ["publish.public"]],
            "expires_at": ["2026-01-01T12:00:00Z", "2026-01-03T12:00:00", "2026-01-03T12:00:00+01:00"],
            "created_at": ["2026-01-01T12:01:00Z", "2026-01-01", None],
            "revoked": [False],
        }
        for key, values in invalid.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.grant(**{key: value})
        del self.spec["expires_at"]
        with self.assertRaises(ValueError):
            self.grant()
        self.assertEqual(scopes.list_scopes(self.conn), [])
