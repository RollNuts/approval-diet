"""Generic, platform-agnostic content publishing pipeline.

This module replaces a hand-run daily posting routine (originally a
short-video routine) with data-driven pieces any operator can reuse:

- channels are configuration, not code (duration floor, aspect ratio,
  native-aspect requirement, AI-label requirement, caption rules);
- items are manifests checked by mechanical QC gates before posting;
- a ledger records what was posted where, so duplicates are refused
  and metrics stay attached to the post they belong to;
- posting itself is expressed as an approval-diet ``publish.public``
  proposal, so it flows through the same classify/request/approve/
  consume machinery as every other action.  This module never posts,
  never holds credentials, and never talks to a network.  A trusted
  adapter for a concrete platform consumes an authorized proposal and
  performs the upload with its own credentials.

Nothing here is specific to one creator, one platform, or one AI.
"""
import csv
import hashlib
import io
import re
from pathlib import Path
from typing import Any

from .common import ID, canonical

ASPECT = re.compile(r"([1-9][0-9]*):([1-9][0-9]*)")
LEDGER_FIELDS = (
    "date", "channel", "item_id", "media_sha256", "duration_sec",
    "post_url", "views", "likes", "saves", "shares", "comments",
    "followers_delta", "checkpoint", "changed_variable", "notes",
    # Topic metadata so analytics can learn what to make next.
    "topic", "format", "hook",
)
LEGACY_LEDGER_FIELDS = LEDGER_FIELDS[:-3]
METRIC_FIELDS = ("views", "likes", "saves", "shares", "comments", "followers_delta")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_channel(channel: Any) -> dict:
    """Validate one channel configuration object, fail closed."""
    if not isinstance(channel, dict):
        raise ValueError("channel must be an object")
    allowed = {"name", "min_duration_sec", "aspect", "require_native_aspect",
               "ai_label_required", "caption_required", "caption_forbidden",
               "visibility"}
    unknown = set(channel) - allowed
    if unknown:
        raise ValueError(f"unknown channel fields: {sorted(unknown)}")
    name = channel.get("name")
    if not isinstance(name, str) or not ID.fullmatch(name):
        raise ValueError("channel name must be an opaque ID")
    floor = channel.get("min_duration_sec", 0)
    if not _is_number(floor) or floor < 0:
        raise ValueError("min_duration_sec must be a non-negative number")
    aspect = channel.get("aspect")
    if aspect is not None and not (isinstance(aspect, str) and ASPECT.fullmatch(aspect)):
        raise ValueError("aspect must look like '9:16'")
    for flag in ("require_native_aspect", "ai_label_required"):
        if flag in channel and not isinstance(channel[flag], bool):
            raise ValueError(f"{flag} must be a boolean")
    for key in ("caption_required", "caption_forbidden"):
        value = channel.get(key, [])
        if not isinstance(value, list) or not all(
                isinstance(v, str) and v for v in value):
            raise ValueError(f"{key} must be a list of non-empty strings")
    visibility = channel.get("visibility", "public")
    if visibility not in ("public", "unlisted", "private"):
        raise ValueError("visibility must be public, unlisted or private")
    return {
        "name": name,
        "min_duration_sec": floor,
        "aspect": aspect,
        "require_native_aspect": channel.get("require_native_aspect", False),
        "ai_label_required": channel.get("ai_label_required", False),
        "caption_required": list(channel.get("caption_required", [])),
        "caption_forbidden": list(channel.get("caption_forbidden", [])),
        "visibility": visibility,
    }


def validate_config(config: Any) -> dict:
    if not isinstance(config, dict) or set(config) - {"version", "channels"}:
        raise ValueError("pipeline config must contain version and channels")
    if config.get("version") != 1:
        raise ValueError("pipeline config version must be 1")
    channels = config.get("channels")
    if not isinstance(channels, list) or not channels:
        raise ValueError("channels must be a non-empty list")
    validated = [validate_channel(c) for c in channels]
    names = [c["name"] for c in validated]
    if len(set(names)) != len(names):
        raise ValueError("channel names must be unique")
    return {"version": 1, "channels": validated}


def validate_item(item: Any) -> dict:
    """Validate one content item manifest (metadata only, no media bytes)."""
    if not isinstance(item, dict):
        raise ValueError("item must be an object")
    allowed = {"item_id", "media_sha256", "duration_sec", "width", "height",
               "native_aspect", "ai_generated", "captions", "qc_passed"}
    unknown = set(item) - allowed
    if unknown:
        raise ValueError(f"unknown item fields: {sorted(unknown)}")
    item_id = item.get("item_id")
    if not isinstance(item_id, str) or not ID.fullmatch(item_id):
        raise ValueError("item_id must be an opaque ID")
    digest = item.get("media_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("media_sha256 must be a lowercase SHA-256 digest")
    duration = item.get("duration_sec")
    if not _is_number(duration) or duration <= 0:
        raise ValueError("duration_sec must be a positive number")
    for key in ("width", "height"):
        value = item.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError(f"{key} must be a positive integer")
    for flag in ("native_aspect", "ai_generated", "qc_passed"):
        if not isinstance(item.get(flag), bool):
            raise ValueError(f"{flag} must be a boolean")
    captions = item.get("captions", {})
    if not isinstance(captions, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in captions.items()):
        raise ValueError("captions must map channel names to strings")
    return {**item, "captions": dict(captions)}


def check_item(channel: dict, item: dict) -> list[str]:
    """Mechanical QC gates. Returns failure codes; empty means postable."""
    failures = []
    if not item["qc_passed"]:
        failures.append("qc_not_passed")
    if item["duration_sec"] < channel["min_duration_sec"]:
        failures.append("duration_below_floor")
    if channel["aspect"]:
        want_w, want_h = (int(part) for part in channel["aspect"].split(":"))
        # Cross-multiply instead of dividing so 1080x1920 matches 9:16 exactly.
        if item["width"] * want_h != item["height"] * want_w:
            failures.append("aspect_mismatch")
        if channel["require_native_aspect"] and not item["native_aspect"]:
            # A landscape clip cropped or padded into portrait is not a
            # native vertical item, however correct its final dimensions.
            failures.append("not_native_aspect")
    caption = item["captions"].get(channel["name"])
    if caption is None:
        failures.append("caption_missing")
    else:
        for needle in channel["caption_required"]:
            if needle not in caption:
                failures.append("caption_missing_required_text")
                break
        for needle in channel["caption_forbidden"]:
            if needle in caption:
                failures.append("caption_contains_forbidden_text")
                break
    return failures


def read_ledger(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        if set(row) == set(LEGACY_LEDGER_FIELDS):
            for field in LEDGER_FIELDS:
                row.setdefault(field, "")
        elif set(row) != set(LEDGER_FIELDS):
            raise ValueError("ledger header does not match the expected fields")
    return rows


def append_ledger(path: Path, row: dict) -> None:
    unknown = set(row) - set(LEDGER_FIELDS)
    if unknown:
        raise ValueError(f"unknown ledger fields: {sorted(unknown)}")
    exists = path.is_file()
    fields = LEDGER_FIELDS
    if exists:
        with path.open(newline="", encoding="utf-8") as stream:
            header = next(csv.reader(stream), [])
        if tuple(header) == LEGACY_LEDGER_FIELDS:
            if any(row.get(f) for f in LEDGER_FIELDS[len(LEGACY_LEDGER_FIELDS):]):
                raise ValueError(
                    "ledger predates topic/format/hook columns; add those "
                    "three columns to the header before recording them")
            fields = LEGACY_LEDGER_FIELDS
        elif tuple(header) != LEDGER_FIELDS:
            raise ValueError("ledger header does not match the expected fields")
    with path.open("a", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        if not exists:
            writer.writeheader()
        # Missing metrics stay blank. Never invent a number.
        writer.writerow({field: row.get(field, "") for field in fields})


def already_posted(ledger: list[dict], channel: str, item: dict) -> bool:
    """Same item, or same media bytes, on the same channel counts as a duplicate."""
    return any(
        row["channel"] == channel
        and (row["item_id"] == item["item_id"]
             or row["media_sha256"] == item["media_sha256"])
        for row in ledger
    )


def plan(config: dict, items: list[dict], ledger: list[dict]) -> dict:
    """Pick the first postable, not-yet-posted item per channel, in order."""
    config = validate_config(config)
    validated = [validate_item(item) for item in items]
    selections, skipped = [], []
    for channel in config["channels"]:
        chosen = None
        for item in validated:
            if already_posted(ledger, channel["name"], item):
                skipped.append({"channel": channel["name"],
                                "item_id": item["item_id"], "reason": "duplicate"})
                continue
            failures = check_item(channel, item)
            if failures:
                skipped.append({"channel": channel["name"],
                                "item_id": item["item_id"], "reason": failures})
                continue
            chosen = item
            break
        selections.append({
            "channel": channel["name"],
            "item_id": chosen["item_id"] if chosen else None,
            "status": "ready" if chosen else "no_postable_item",
        })
    return {"selections": selections, "skipped": skipped}


def publish_proposal(channel: dict, item: dict, *, task_id: str,
                     action_id: str) -> dict:
    """Build the approval-diet proposal for one posting.

    The payload digest binds channel, item, caption, visibility and the
    AI-label flag, so approving one caption cannot be replayed for
    another.  Classification floors make this ``ask``: publication is
    external and public, so it always gets an individual decision or a
    standing operator grant outside this module.
    """
    channel = validate_channel(channel)
    item = validate_item(item)
    failures = check_item(channel, item)
    if failures:
        raise ValueError(f"item fails QC gates: {failures}")
    payload = {
        "channel": channel["name"],
        "item_id": item["item_id"],
        "media_sha256": item["media_sha256"],
        "duration_sec": item["duration_sec"],
        "caption": item["captions"][channel["name"]],
        "visibility": channel["visibility"],
        "ai_label": bool(channel["ai_label_required"] and item["ai_generated"]),
    }
    return {
        "task_id": task_id,
        "action_id": action_id,
        "action": "publish.public",
        "resources": [f"channel:{channel['name']}"],
        "description": f"Publish {item['item_id']} to {channel['name']}.",
        "reversible": True,
        "rollback": "Delete or unlist the post on the platform.",
        "external": True,
        "public": channel["visibility"] == "public",
        "payload_sha256": hashlib.sha256(
            canonical(payload).encode("ascii")).hexdigest(),
    }


def metric_rates(row: dict) -> dict:
    """Save/share/follower rates for one ledger row; blank stays unknown."""
    def number(field: str):
        value = row.get(field, "")
        if value in ("", None):
            return None
        return float(value)

    views = number("views")
    rates = {}
    for field in ("likes", "saves", "shares", "comments", "followers_delta"):
        value = number(field)
        rates[f"{field}_rate"] = (
            value / views if views and value is not None else None)
    return rates


def metrics_summary(ledger: list[dict]) -> dict:
    """Per-channel post counts and mean rates over rows that have data."""
    summary: dict[str, dict] = {}
    for row in ledger:
        entry = summary.setdefault(row["channel"], {"posts": 0, "rated": 0,
                                                     "saves_rate": [],
                                                     "shares_rate": [],
                                                     "followers_delta_rate": []})
        if row.get("post_url"):
            entry["posts"] += 1
        rates = metric_rates(row)
        if any(value is not None for value in rates.values()):
            entry["rated"] += 1
            for key, value in rates.items():
                if value is not None:
                    entry[key].append(value)
    for entry in summary.values():
        for key in ("saves_rate", "shares_rate", "followers_delta_rate"):
            values = entry[key]
            entry[key] = sum(values) / len(values) if values else None
    return summary


def ledger_csv(rows: list[dict]) -> str:
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=LEDGER_FIELDS)
    writer.writeheader()
    for row in rows:
        writer.writerow({field: row.get(field, "") for field in LEDGER_FIELDS})
    return stream.getvalue()


CHECKPOINTS = ("24h", "72h", "7d")
_SNAPSHOT_FIELDS = {"channel", "item_id", "post_url", "checkpoint",
                    "captured_at", "source", "metrics", "notes"}
_SNAPSHOT_AT = re.compile(r"snapshot_at=([^;\s]+)")


def _validate_snapshot(snapshot: Any) -> dict:
    """Validate one metrics snapshot, fail closed.

    A snapshot is numbers someone already read (for example off a public
    post page) plus when they were read.  It carries no credentials and
    triggers no network access; unknown fields are refused so secrets
    cannot ride along into the ledger.
    """
    from datetime import datetime

    if not isinstance(snapshot, dict):
        raise ValueError("snapshot must be an object")
    unknown = set(snapshot) - _SNAPSHOT_FIELDS
    if unknown:
        raise ValueError(f"unknown snapshot fields: {sorted(unknown)}")
    channel = snapshot.get("channel")
    if not isinstance(channel, str) or not channel.strip():
        raise ValueError("snapshot channel is required")
    item_id = snapshot.get("item_id", "")
    post_url = snapshot.get("post_url", "")
    if not (isinstance(item_id, str) and item_id.strip()) and not (
            isinstance(post_url, str) and post_url.strip()):
        raise ValueError("snapshot needs item_id or post_url to match a post")
    checkpoint = snapshot.get("checkpoint")
    if checkpoint not in CHECKPOINTS:
        raise ValueError(f"checkpoint must be one of {CHECKPOINTS}")
    captured_at = snapshot.get("captured_at")
    if not isinstance(captured_at, str):
        raise ValueError("captured_at (ISO 8601 with timezone) is required")
    try:
        parsed = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"captured_at is not ISO 8601: {captured_at!r}")
    if parsed.tzinfo is None:
        raise ValueError("captured_at must carry a timezone offset")
    metrics = snapshot.get("metrics")
    if not isinstance(metrics, dict) or not metrics:
        raise ValueError("metrics must be a non-empty object")
    unknown_metrics = set(metrics) - set(METRIC_FIELDS)
    if unknown_metrics:
        raise ValueError(f"unknown metric fields: {sorted(unknown_metrics)}")
    clean = {}
    for field, value in metrics.items():
        if value is None:
            continue  # unrecorded stays unknown, never zero
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or value < 0 or value != int(value):
            raise ValueError(f"metric {field!r} must be an integer >= 0")
        clean[field] = str(int(value))
    if not clean:
        raise ValueError("metrics has no recorded values")
    source = snapshot.get("source", "")
    notes = snapshot.get("notes", "")
    for label, value in (("source", source), ("notes", notes)):
        if not isinstance(value, str) or len(value) > 200 or "\n" in value:
            raise ValueError(f"{label} must be a short single-line string")
    return {"channel": channel.strip(), "item_id": str(item_id).strip(),
            "post_url": str(post_url).strip(), "checkpoint": checkpoint,
            "captured_at": parsed.isoformat(), "source": source.strip(),
            "metrics": clean, "notes": notes.strip()}


def _snapshot_key(row: dict) -> tuple:
    match = _SNAPSHOT_AT.search(row.get("notes", "") or "")
    return (row.get("channel", ""), row.get("item_id", ""),
            row.get("post_url", ""), row.get("checkpoint", ""),
            match.group(1) if match else "")


def ingest_snapshots(path: Path, snapshots: Any, *,
                     dry_run: bool = False) -> dict:
    """Append captured-at metrics snapshots to the ledger, deduplicated.

    Each snapshot must match a post already in the ledger (same channel
    and item_id or post_url); identity fields (date, duration, topic,
    format, hook) are copied from that post so ``pipeline analyze``
    keeps reading one consistent format.  An exact re-ingest (same post,
    checkpoint, captured_at and metrics) is skipped, not duplicated.
    The same captured_at with different metrics is a conflict and the
    whole batch is refused before anything is written.
    """
    if isinstance(snapshots, dict) and "snapshots" in snapshots:
        snapshots = snapshots["snapshots"]
    if isinstance(snapshots, dict):
        snapshots = [snapshots]
    if not isinstance(snapshots, list) or not snapshots:
        raise ValueError("snapshots must be an object or a non-empty list")
    validated = [_validate_snapshot(s) for s in snapshots]
    ledger = read_ledger(path)
    if not ledger:
        raise ValueError("ledger is empty or missing; record the post first")
    existing = {}
    for row in ledger:
        if _SNAPSHOT_AT.search(row.get("notes", "") or ""):
            existing[_snapshot_key(row)] = row
    planned, added, skipped = [], [], []
    for snap in validated:
        matches = [r for r in ledger
                   if r.get("channel") == snap["channel"]
                   and ((snap["item_id"] and r.get("item_id") == snap["item_id"])
                        or (snap["post_url"]
                            and r.get("post_url") == snap["post_url"]))]
        if not matches:
            raise ValueError(
                f"no ledger post matches channel={snap['channel']!r} "
                f"item_id={snap['item_id']!r} post_url={snap['post_url']!r}")
        base = matches[-1]
        note = f"snapshot_at={snap['captured_at']}"
        if snap["source"]:
            note += f"; source={snap['source']}"
        if snap["notes"]:
            note += f"; {snap['notes']}"
        row = {field: base.get(field, "") for field in LEDGER_FIELDS}
        for field in METRIC_FIELDS:
            row[field] = snap["metrics"].get(field, "")
        row["checkpoint"] = snap["checkpoint"]
        row["notes"] = note
        key = _snapshot_key(row)
        prior = existing.get(key)
        if prior is not None:
            if all(prior.get(f, "") == row[f] for f in METRIC_FIELDS):
                skipped.append({"item_id": row["item_id"],
                                "checkpoint": snap["checkpoint"],
                                "captured_at": snap["captured_at"],
                                "reason": "duplicate"})
                continue
            raise ValueError(
                f"conflicting metrics for {row['item_id']} "
                f"{snap['checkpoint']} at {snap['captured_at']}; "
                "refusing the whole batch")
        existing[key] = row
        planned.append(row)
        added.append({"item_id": row["item_id"],
                      "checkpoint": snap["checkpoint"],
                      "captured_at": snap["captured_at"],
                      "metrics": snap["metrics"]})
    if not dry_run:
        for row in planned:
            append_ledger(path, row)
    return {"added": added, "skipped": skipped, "dry_run": dry_run}
