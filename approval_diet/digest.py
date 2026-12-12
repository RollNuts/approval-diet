"""Present a review snapshot without deciding or granting any permissions."""


def build_digest(items: list[dict], batch_id: str | None) -> dict:
    """Group only pending batch requests. Order requests oldest first per group."""
    grouped: dict[tuple[str, str, str], list[dict]] = {}
    ask: list[dict] = []
    deferred: list[dict] = []
    for item in sorted(items, key=lambda row: (row["created_at"], row["request_id"])):
        level = item["level"]
        if level not in ("batch", "ask") or item["status"] not in ("pending", "deferred"):
            raise ValueError("Digest accepts only pending or deferred human reviews")
        if item["status"] == "deferred":
            deferred.append(item)
        elif level == "ask":
            ask.append(item)
        else:
            key = item["task_id"], item["action"], item["risk"]
            grouped.setdefault(key, []).append(item)
    groups = [
        {"task_id": task, "action": action, "level": "batch", "risk": risk, "items": rows}
        for (task, action, risk), rows in sorted(grouped.items())
    ]
    return {
        "batch_id": batch_id if groups else None,
        "total_pending": len(items) - len(deferred),
        "total_batch": len(items) - len(deferred) - len(ask),
        "total_ask": len(ask),
        "total_deferred": len(deferred),
        "groups": groups,
        "ask": ask,
        "deferred": deferred,
    }


def _literal(value: str) -> str:
    """Single-line code span. Prevent injected Markdown, bidi and terminal controls."""
    visible = "".join(c if c.isprintable() else ascii(c)[1:-1] for c in value.replace("\\", "\\\\"))
    visible = visible.replace("`", r"\x60").replace("<", r"\x3c")
    return f"`{visible or '(empty)'}`"


def _context(row: dict) -> str:
    return " · ".join(_literal(row[key]) for key in ("task_id", "action", "level", "risk"))


def _details(item: dict, *, grouped: bool = False) -> list[str]:
    title = _literal(item["request_id"])
    if not grouped:
        title += " · " + _context(item)
    resources = ", ".join(map(_literal, item["resources"])) or "Unspecified"
    reasons = ", ".join(map(_literal, item["reasons"])) or "Unspecified"
    reversible = "yes" if item["reversible"] else "no"
    rollback = _literal(item["rollback"]) if item["rollback"] else "Unspecified"
    return [
        f"- {title} — {_literal(item['description'])}",
        f"  - Resources {resources} · Estimated blast radius {item['blast_radius']}",
        f"  - Reversible {reversible} · Rollback {rollback}",
        f"  - Reasons {reasons}",
    ]


def markdown(digest: dict) -> str:
    """Render trusted structure and literal, untrusted proposal details."""
    lines = [
        "# Approval digest",
        "",
        f"{digest['total_pending']} pending · {digest['total_batch']} in batch · "
        f"{digest['total_ask']} individual · {digest['total_deferred']} deferred",
    ]
    if digest.get("snapshot_id"):
        lines.extend(["", "Saved review " + _literal(digest["snapshot_id"])])
    if digest["groups"]:
        label = _literal(digest["batch_id"]) if digest["batch_id"] else "preview"
        lines.extend(["", f"## Batch {label}"])
        for group in digest["groups"]:
            lines.extend(["", "### " + _context(group), ""])
            for item in group["items"]:
                lines.extend(_details(item, grouped=True))
    for key, heading in (("ask", "Individual approval required"), ("deferred", "Deferred")):
        if digest[key]:
            lines.extend(["", f"## {heading} (excluded from batch)", ""])
            for item in digest[key]:
                lines.extend(_details(item))
    if digest.get("stale"):
        lines.extend(["", "## Stale (reject and resubmit)", ""])
        lines.extend("- " + _literal(rid) for rid in digest["stale"])
    return "\n".join(lines) + "\n"
