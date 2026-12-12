import json
import os
import tempfile
import unittest
from pathlib import Path

from approval_diet.paths import local_path
from approval_diet.policy import DEFAULT_POLICY, load_policy, reserved, validate_policy


class PolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.path = self.root / "policy.json"

    def test_minimal_policy_infers_one_explicit_boundary(self) -> None:
        policy = {
            "version": 1, "default_level": "ask", "wip_limit": 3,
            "rules": [
                {"id": "local-read", "action": "file.read", "scope": "./workspace", "level": "auto"},
                {"id": "reversible-edit", "action": "file.write", "scope": "./workspace",
                 "require_reversible": True, "level": "batch"},
                {"id": "public-publish", "action": "publish.public", "level": "ask"},
                {"id": "secret-disclosure", "action": "credential.disclose", "level": "deny"},
            ],
        }
        self.path.write_text(json.dumps(policy), encoding="utf-8")
        self.assertEqual(load_policy(self.path)["workspaces"], ["./workspace"])
        defaults = validate_policy({"version": 1, "rules": []}, self.root)
        self.assertEqual(defaults["workspaces"], [])
        self.assertEqual(defaults["wip_limit"], 3)
        self.assertEqual(defaults["default_level"], "ask")

    def test_bundled_policy_matches_defaults(self) -> None:
        example = Path(__file__).resolve().parents[1] / "examples" / "policy.json"
        self.assertEqual(load_policy(example), DEFAULT_POLICY)

    def test_strict_json_rejects_ambiguous_input(self) -> None:
        for payload in (
            b"{", b"[]", b"\xff", b'{"version": 1, "version": 1, "rules":[]}',
            b'{"version": 1, "rules":[{"id":"a","action":"file.read","level":"auto",'
            b'"scope":"workspace","level":"deny"}]}',
            b'{"version": 1, "rules":[], "wip_limit": NaN}',
            b'{"version":1,"rules":[]}' + b" " * (1024 * 1024),
        ):
            with self.subTest(payload=payload[:60]), self.assertRaises(ValueError):
                self.path.write_bytes(payload)
                load_policy(self.path)

    def test_bad_schema_and_thresholds(self) -> None:
        limits = DEFAULT_POLICY["thresholds"]
        for changes in (
            {"version": True}, {"version": 2}, {"version": 1.0}, {"default_level": "auto"},
            {"default_level": "batch"}, {"wip_limit": 0}, {"wip_limit": True}, {"typo": 1},
            {"rules": None}, {"rules": [None]}, {"rules": [{}]}, {"workspaces": "workspace"},
            {"protected": None}, {"thresholds": {"batch_at": 2}},
            {"thresholds": {**limits, "batch_at": False}},
            {"thresholds": {**limits, "ask_at": limits["batch_at"]}},
            {"thresholds": {**limits, "deny_at": 1001}},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_policy({**DEFAULT_POLICY, **changes}, self.root)

    def test_rule_ambiguity_and_permissions(self) -> None:
        read = DEFAULT_POLICY["rules"][0]
        for rules in (
            [read, {**read, "scope": "workspace/docs"}],  # repeated ID
            [read, {**read, "id": "alias", "scope": "workspace", "level": "deny"}],
            [{**read, "id": "*"}], [{**read, "action": "file.*"}], [{**read, "level": "allow"}],
            [{**read, "require_reversible": 1}], [{**read, "human_required": True}],
            [{**read, "allow": True}], [{**read, "action": "file.write"}],
            [{**read, "action": "file.delete", "level": "batch"}],
            [{"id": "a", "action": "file.read", "level": "auto"}],
            [{"id": "a", "action": "message.send", "level": "batch"}],
            [{"id": "a", "action": "publish.public", "level": "ask", "scope": "workspace"}],
            [{"id": "a", "action": "credential.disclose", "level": "ask"}],
        ):
            with self.subTest(rules=rules), self.assertRaises(ValueError):
                validate_policy({**DEFAULT_POLICY, "rules": rules}, self.root)

    def test_invalid_workspace_and_rule_boundaries(self) -> None:
        (self.workspace / "file").touch()
        for changes in (
            {"workspaces": ["workspace", "./workspace"]},
            {"workspaces": ["workspace", "WORKSPACE"]},
            {"workspaces": ["workspace/docs", "workspace"]},
            {"workspaces": ["workspace/file"], "rules": [], "protected": []},
            {"workspaces": [".git"], "rules": [], "protected": []},
            {"protected": ["workspace-other/private"]},
            {"rules": [{**DEFAULT_POLICY["rules"][0], "scope": "workspace-other"}]},
            {"rules": [{**DEFAULT_POLICY["rules"][0], "scope": "workspace/.SSH"}]},
            {"rules": [{**DEFAULT_POLICY["rules"][0], "scope": "workspace/PRIVATE/notes"}]},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_policy({**DEFAULT_POLICY, **changes}, self.root)

    def test_portable_paths_and_reserved_names(self) -> None:
        path = local_path(self.root, "./workspace/drafts/first draft.md")
        self.assertEqual(path, self.workspace / "drafts" / "first draft.md")
        for name in ("", ".", "./", "/workspace", "../workspace", "workspace/../workspace",
                     "workspace/./file", "workspace//file", "workspace/*", "workspace/[ab]",
                     "workspace/a?", "C:/workspace", r"workspace\name", "workspace/CON.txt",
                     "workspace/file.", "workspace/file ", "workspace/a\x00b", "a" * 513):
            with self.subTest(name=name), self.assertRaises(ValueError):
                local_path(self.root, name)
        for name in (".Git/config", ".env.local", "file.PEM", ".approval-diet/data", ".aws/config"):
            self.assertTrue(reserved(self.workspace / name, self.root))

    def test_policy_and_intermediate_symlinks_are_refused(self) -> None:
        real = self.root / "real.json"
        real.write_text(json.dumps(DEFAULT_POLICY), encoding="utf-8")
        try:
            self.path.symlink_to(real)
            (self.workspace / "link").symlink_to(self.root, target_is_directory=True)
            (self.workspace / "dangling").symlink_to(self.root / "missing")
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks unavailable")
        with self.assertRaises(ValueError):
            load_policy(self.path)
        for name in ("workspace/link/real.json", "workspace/dangling"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                local_path(self.root, name)

    def test_hard_links_are_refused(self) -> None:
        self.path.touch()
        try:
            os.link(self.path, self.workspace / "linked")
        except (OSError, NotImplementedError):
            self.skipTest("Hard links unavailable")
        with self.assertRaises(ValueError):
            local_path(self.root, "workspace/linked")
