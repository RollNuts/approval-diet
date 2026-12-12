"""Pure policy evaluation. Inputs describe intent, never executable code."""
import re
from pathlib import Path

from .common import ID, LEVELS
from .issues import metadata_floor
from .paths import local_path, within
from .policy import ACTION_TYPE, EXTERNAL, LOCAL, SECRET, reserved

_REQUIRED = {"action_id", "task_id", "action", "resources", "description", "reversible"}
_FLAGS = {"external", "money", "public", "credentials", "destructive"}
_OPTIONAL = _FLAGS | {"rollback", "payload_sha256", "blast_radius", "issue"}


def validate_action(action: dict) -> None:
    if (not isinstance(action, dict) or not _REQUIRED <= action.keys()
            or action.keys() - _REQUIRED - _OPTIONAL):
        raise ValueError("invalid action fields, see examples/actions")
    for key in ("task_id", "action_id"):
        if not isinstance(action[key], str) or not ID.fullmatch(action[key]):
            raise ValueError(f"{key} must be a short opaque identifier")
    kind = action["action"]
    if not isinstance(kind, str) or len(kind) > 80 or not ACTION_TYPE.fullmatch(kind):
        raise ValueError("action must be a dotted action type")
    for key in ("description", "rollback"):
        value = action.get(key, "")
        if (not isinstance(value, str) or len(value) > 240 or not value.isprintable()
                or (key == "description" and not value.strip())):
            raise ValueError(f"{key} must be short, printable text")
    for key in _FLAGS | {"reversible"}:
        if type(action.get(key, False)) is not bool:
            raise ValueError(f"{key} must be a boolean")
    resources = action["resources"]
    if (not isinstance(resources, list) or not 1 <= len(resources) <= 1000
            or any(not isinstance(s, str) or not s.strip() or not s.isprintable()
                   or len(s) > 512 for s in resources) or len(set(resources)) != len(resources)):
        raise ValueError("resources must be a non-empty list of distinct resource names")
    radius = action.get("blast_radius", len(resources))
    if type(radius) is not int or not len(resources) <= radius <= 2**31 - 1:
        raise ValueError("blast_radius must cover all listed resources")
    if "payload_sha256" in action or kind in EXTERNAL + ("file.write", "draft.create", "test.run"):
        sha = action.get("payload_sha256")
        if not isinstance(sha, str) or not re.fullmatch("[a-f0-9]{64}", sha):
            raise ValueError("supply payload_sha256 for the exact operation")
    if "issue" in action:
        metadata_floor(action["issue"])


def classify(action: dict, policy: dict, root: Path, task: dict | None = None) -> dict:
    validate_action(action)
    kind = action["action"]
    resources = action["resources"]
    radius = action.get("blast_radius", len(resources))
    limits = policy["thresholds"]
    reversible = action["reversible"] and (kind == "file.read" or bool(action.get("rollback", "").strip()))
    dimensions = {
        "reversibility": "auto" if reversible else "ask",
        "externality": "ask" if kind in EXTERNAL or action.get("external") else "auto",
        "money": "ask" if kind == "payment.commit" or action.get("money") else "auto",
        "publicity": "ask" if kind == "publish.public" or action.get("public") else "auto",
        "credentials": "deny" if kind in SECRET or action.get("credentials") else "auto",
        "destructiveness": "ask" if kind == "file.delete" or action.get("destructive") else "auto",
        "blast_radius": ("deny" if radius >= limits["deny_at"] else
                         "ask" if radius >= limits["ask_at"] else
                         "batch" if radius >= limits["batch_at"] else "auto"),
    }
    reasons = [key for key, level in dimensions.items() if level != "auto"]
    levels = list(dimensions.values())
    paths = []
    if kind in LOCAL:
        try:
            paths = [local_path(root, name) for name in resources]
            spaces = [local_path(root, name) for name in policy["workspaces"]]
            protected = [local_path(root, name) for name in policy["protected"]]
            if not any(all(space in p.parents for p in paths) for space in spaces):
                reasons.append("outside_workspace")
                levels.append("deny")
            if any(reserved(p, root) or p.is_dir() or any(within(p, b) for b in protected)
                   for p in paths):
                reasons.append("protected_resource")
                levels.append("deny")
            if kind == "draft.create" and any(p.exists() for p in paths):
                reasons.append("draft_already_exists")
                levels.append("deny")
            if len({str(p).casefold() for p in paths}) != len(paths):
                reasons.append("aliased_resources")
                levels.append("deny")
        except (OSError, ValueError):
            reasons.append("unsafe_path")
            levels.append("deny")
    elif any(not ID.fullmatch(name) for name in resources):
        reasons.append("unsafe_target")
        levels.append("deny")

    matched = []
    boundaries = set()
    covered: set[Path] = set()
    mandatory = False
    for rule in policy["rules"]:
        if kind != rule["action"] or rule.get("require_reversible") and not reversible:
            continue
        if "scope" in rule:
            boundary = local_path(root, rule["scope"])
            exact = {p for p in paths if p.is_relative_to(boundary)}
            if not exact and not any(within(p, boundary) for p in paths):
                continue
            # Only exact matches grant permissions. A restriction on any
            # one resource raises the floor for the entire action.
            covered.update(exact)
            boundaries.add(rule["scope"])
        matched.append(rule["id"])
        mandatory |= rule.get("human_required", False)
        levels.append(rule["level"])
        if rule["level"] != "auto":
            reasons.append("policy_" + rule["level"])
    if not matched or set(paths) - covered:
        reasons.append("unmatched_action")
        levels.append(policy["default_level"])
    if "issue" in action:
        floor = metadata_floor(action["issue"])
        if floor != "auto":
            reasons.append("issue_metadata")
            levels.append(floor)
            mandatory = True
    if task:
        floor = "deny" if task["status"] in ("blocked", "done") else task["level"]
        if floor != "auto":
            reasons.append("task_queue")
            levels.append(floor)
            mandatory = True
    level = max(levels, key=LEVELS.index)
    risk = "low"
    if level in ("ask", "deny"):
        risk = "high"
    elif (dimensions["blast_radius"] == "batch" or action.get("issue", {}).get("risk") == "medium"
          or (task and task.get("risk") == "medium")):
        risk = "medium"
    if mandatory and level == "batch":
        reasons.append("human_required")
    return {
        "level": level, "risk": risk, "matched_rules": sorted(matched),
        "reasons": sorted(set(reasons)) or ["policy_auto"],
        "required_authorization": {"auto": "none", "batch": "batch_or_individual",
                                   "ask": "individual", "deny": "prohibited"}[level],
        "policy_scopes": sorted(boundaries), "scope_id": None,
        "scope_eligible": level in ("auto", "batch") and not mandatory,
        "dimensions": dimensions, "blast_radius": radius, "reversible": reversible,
        "policy_version": policy["version"],
    }
