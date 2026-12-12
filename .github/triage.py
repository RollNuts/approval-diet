"""Optional GitHub.com adapter. Read only the trusted default branch and issue data."""

import json
import os
import sys
from http.client import HTTPSConnection
from pathlib import Path
from typing import Iterator
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from approval_diet.issues import STATUSES, assess, parse_frontmatter

LABELS = json.loads((ROOT / ".github/labels.json").read_text(encoding="utf-8"))


def request(method: str, path: str, data: dict | None = None):
    """Use the fixed API host. Neither follow redirects nor log response bodies."""
    connection = HTTPSConnection("api.github.com", timeout=20)
    headers = {
        "Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
        "User-Agent": "approval-diet",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
    }
    try:
        target = f"/repos/{os.environ['GITHUB_REPOSITORY']}{path}"
        connection.request(method, target, json.dumps(data) if data else None, headers)
        response = connection.getresponse()
        raw = response.read()
        if method == "POST" and path == "/labels" and response.status == 422:
            # Another issue run may have just created this label. Verify it exists.
            return request("GET", "/labels/" + quote(data["name"], safe=""))
        if not 200 <= response.status < 300:
            raise RuntimeError(f"GitHub returned HTTP {response.status} during {method}")
        return json.loads(raw) if raw else None
    finally:
        connection.close()


def pages(path: str) -> Iterator[dict]:
    separator = "&" if "?" in path else "?"
    page = 1
    while True:
        items = request("GET", f"{path}{separator}per_page=100&page={page}")
        yield from items
        if len(items) < 100:
            break
        page += 1


def desired_status(event: dict, state: str, labels: set[str]) -> str:
    if state == "closed":
        return "done"
    if event["action"] == "reopened":
        return "ready"
    added = (event.get("label") or {}).get("name", "").lower()
    if event["action"] == "labeled" and added in labels and added.startswith("status:"):
        if added[7:] in STATUSES:
            return added[7:]
    for status in ("blocked", "in-progress", "waiting-approval", "done", "ready"):
        if f"status:{status}" in labels:
            return status
    return "ready"


def run(event: dict, limit: int) -> None:
    number = event["issue"]["number"]
    if type(number) is not int or number < 1:
        raise ValueError("invalid issue number")
    path = f"/issues/{number}"
    issue = request("GET", path)
    labels = {label["name"].lower() for label in issue["labels"]}
    status = desired_status(event, issue["state"], labels)
    try:
        hints = parse_frontmatter(issue["body"])
    except ValueError:
        print("::warning::Invalid issue metadata. Correct all four fields before review.")
        hints = {"approval-level": "deny", "risk": "high", "scope": "invalid", "reversible": False}
    active = 0
    if status == "in-progress":
        active = sum(
            1 for other in pages("/issues?state=open&labels=status%3Ain-progress")
            if "pull_request" not in other and other["number"] != number
        )
    result = assess(hints, status, active, limit, labels)
    if result["wip_violation"]:
        print("::warning::WIP limit exceeded. Free a slot before restarting this task.")

    known = {item["name"].lower() for item in pages("/labels")}
    for name, color in LABELS.items():
        if name not in known:
            request("POST", "/labels", {"name": name, "color": color})
    wanted = set(result["labels"])
    if wanted - labels:
        request("POST", path + "/labels", {"labels": sorted(wanted - labels)})
    for obsolete in sorted((labels & LABELS.keys()) - wanted):
        request("DELETE", path + "/labels/" + quote(obsolete, safe=""))


if __name__ == "__main__":
    from approval_diet.policy import load_policy

    policy = ROOT / "approval-diet.json"
    if not policy.exists() and not policy.is_symlink():
        policy = ROOT / "examples/policy.json"
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    run(event, load_policy(policy).get("wip_limit", 3))
