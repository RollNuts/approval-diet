"""Version 1 is a closed vocabulary. New capabilities require adapter review."""
import re
from pathlib import Path

from .common import ID, LEVELS, read_json
from .paths import local_path, within

LOCAL = ("file.read", "file.write", "file.delete", "draft.create", "test.run")
EXTERNAL = ("publish.public", "message.send", "payment.commit")
SECRET = ("credential.access", "credential.disclose")
ACTION_TYPE = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+")
THRESHOLDS = {"batch_at": 3, "ask_at": 10, "deny_at": 50}
DEFAULT_POLICY = {
    "version": 1, "default_level": "ask", "wip_limit": 3,
    "workspaces": ["./workspace"], "protected": ["./workspace/private"],
    "thresholds": THRESHOLDS,
    "rules": [
        {"id": "local-read", "action": "file.read", "scope": "./workspace", "level": "auto"},
        {"id": "local-test", "action": "test.run", "scope": "./workspace", "level": "auto"},
        {"id": "local-draft", "action": "draft.create", "scope": "./workspace", "level": "auto"},
        {"id": "reversible-edit", "action": "file.write", "scope": "./workspace",
         "require_reversible": True, "level": "batch"},
        {"id": "public-publish", "action": "publish.public", "level": "ask"},
        {"id": "outbound-message", "action": "message.send", "level": "ask"},
        {"id": "spend", "action": "payment.commit", "level": "ask"},
        {"id": "secret-disclosure", "action": "credential.disclose", "level": "deny"},
    ],
}


def reserved(path: Path, root: Path) -> bool:
    for part in path.relative_to(root.resolve()).parts:
        name = part.lower()
        if (name in {".git", ".github", ".codex", ".agents", ".ssh", ".aws", ".approval-diet", "approval-diet.json",
                     ".gnupg", ".netrc", "credentials", "secrets"}
                or name.startswith(".env") or name.endswith((".key", ".pem"))):
            return True
    return False


def validate_policy(data: dict, root: Path) -> dict:
    if not isinstance(data, dict) or data.keys() - DEFAULT_POLICY.keys():
        raise ValueError("unknown policy field")
    if type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("policy version must be 1")
    policy = {"default_level": "ask", "wip_limit": 3, "protected": [],
              "thresholds": THRESHOLDS, **data}
    if policy["default_level"] not in ("ask", "deny"):
        raise ValueError("default_level must be ask or deny")
    if type(policy["wip_limit"]) is not int or policy["wip_limit"] < 1:
        raise ValueError("wip_limit must be a positive integer")
    limits = policy["thresholds"]
    if (not isinstance(limits, dict) or limits.keys() != THRESHOLDS.keys()
            or any(type(v) is not int for v in limits.values())
            or not 1 <= limits["batch_at"] < limits["ask_at"] < limits["deny_at"] <= 1000):
        raise ValueError("require integer thresholds 1 <= batch_at < ask_at < deny_at <= 1000")
    rules = policy.get("rules")
    if not isinstance(rules, list) or not all(isinstance(r, dict) for r in rules):
        raise ValueError("rules must be a list of objects")

    if "workspaces" not in policy:
        # A minimal policy can declare its boundaries entirely in local rules.
        policy["workspaces"] = []
        for rule in rules:
            if "scope" in rule and rule["scope"] not in policy["workspaces"]:
                policy["workspaces"].append(rule["scope"])
    spaces = policy["workspaces"]
    if not isinstance(spaces, list) or not isinstance(policy["protected"], list):
        raise ValueError("workspaces and protected must be lists")
    roots = []
    for value in spaces:
        path = local_path(root, value)
        if (reserved(path, root) or (path.exists() and not path.is_dir())
                or any(within(path, p) or within(p, path) for p in roots)):
            raise ValueError("workspaces must be distinct, non-overlapping safe directories")
        roots.append(path)
    protected = [local_path(root, value) for value in policy["protected"]]
    for path in protected:
        if not any(path.is_relative_to(p) for p in roots):
            raise ValueError("protected resource outside workspaces")

    ids, predicates = set(), set()
    for rule in rules:
        if (not {"id", "action", "level"} <= rule.keys()
                or rule.keys() - {"id", "action", "level", "scope", "require_reversible",
                                  "human_required"}):
            raise ValueError("rule needs id, action, level and only supported fields")
        name, kind, level = rule["id"], rule["action"], rule["level"]
        if not isinstance(name, str) or not ID.fullmatch(name) or name in ids:
            raise ValueError("expected unique rule IDs using letters, digits, _ or -")
        ids.add(name)
        if kind not in LOCAL + EXTERNAL + SECRET or level not in LEVELS:
            raise ValueError("unsupported policy action or level")
        for flag in ("require_reversible", "human_required"):
            if type(rule.get(flag, False)) is not bool:
                raise ValueError("rule flags must be booleans")
        if (kind in SECRET and level != "deny"
                or kind in EXTERNAL + ("file.delete",) and level in ("auto", "batch")
                or kind == "file.write" and level == "auto"
                or rule.get("human_required") and level == "auto"):
            raise ValueError("rule conflicts with mandatory approval or denial")
        boundary = None
        if "scope" in rule:
            boundary = local_path(root, rule["scope"])
            if kind not in LOCAL or not any(boundary.is_relative_to(p) for p in roots):
                raise ValueError("rule scope must be within a declared workspace")
            if level != "deny" and (reserved(boundary, root) or any(within(boundary, p) for p in protected)):
                raise ValueError("a permission rule cannot grant access to a protected boundary")
        elif kind in LOCAL and level != "deny":
            raise ValueError("local permission requires an explicit scope")
        predicate = (kind, str(boundary).casefold() if boundary else None,
                     rule.get("require_reversible", False))
        if predicate in predicates:
            raise ValueError("ambiguous duplicate rule condition")
        predicates.add(predicate)
    return policy


def load_policy(path: Path) -> dict:
    if path.is_symlink():
        raise ValueError("policy cannot be a symlink")
    return validate_policy(read_json(path), path.parent)
