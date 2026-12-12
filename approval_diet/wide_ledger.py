"""Convert a wide metrics ledger into the pipeline ledger format.

Many operators keep one row per post with checkpoint metrics spread
across columns (``views_24h``, ``likes_24h``, ``views_72h``, ...).
The pipeline ledger instead keeps one row per checkpoint, which is
what ``pipeline analyze`` and ``pipeline snapshot`` read. This module
bridges the two without inventing data:

- Blank metrics stay blank (unknown), never zero.
- A checkpoint row is emitted only when at least one metric for that
  checkpoint is recorded; a post with no metrics at all still gets
  one row with a blank checkpoint so the post itself is not lost.
- Columns with no target field are preserved verbatim in ``notes``
  as ``extra: key=value; ...`` instead of being dropped.

Column mapping (source -> target):
    date -> date, platform|channel -> channel, ep|item_id -> item_id,
    url|post_url -> post_url, length_sec|duration_sec -> duration_sec,
    topic/format/hook/notes/media_sha256/changed_variable -> same name,
    <metric>_<checkpoint> -> <metric> on a row with that checkpoint,
    where <metric> is views/likes/saves/shares/comments/followers_delta
    and <checkpoint> is 24h/72h/7d. ``followers_delta_24h`` maps to
    ``followers_delta`` on the 24h row. Everything else is preserved
    in notes as described above.

Everything is local and deterministic: no network, no credentials.
"""
import csv
import math
from pathlib import Path

from .pipeline import LEDGER_FIELDS, METRIC_FIELDS

CHECKPOINTS = ("24h", "72h", "7d")
ALIASES = {
    "channel": ("platform", "channel"),
    "item_id": ("ep", "item_id"),
    "post_url": ("url", "post_url"),
    "duration_sec": ("length_sec", "duration_sec"),
}
PASSTHROUGH = ("date", "topic", "format", "hook", "media_sha256",
               "changed_variable")


def _first(row: dict, names: tuple) -> str:
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return value
    return ""


def _check_number(value: str, field: str, allow_negative: bool = False) -> str:
    if value == "":
        return value
    try:
        number = float(value)
    except ValueError:
        raise ValueError(f"wide ledger field {field!r} is not numeric: {value!r}")
    if not math.isfinite(number) or (number < 0 and not allow_negative):
        raise ValueError(f"wide ledger field {field!r} must be finite"
                         + ("" if allow_negative else " and >= 0")
                         + f": {value!r}")
    return value


def convert_rows(rows: list[dict]) -> list[dict]:
    """Wide rows (one per post) -> pipeline rows (one per checkpoint)."""
    converted = []
    for row in rows:
        consumed = set()
        base = {field: "" for field in LEDGER_FIELDS}
        for field in PASSTHROUGH:
            base[field] = row.get(field) or ""
            consumed.add(field)
        for target, names in ALIASES.items():
            base[target] = _first(row, names)
            consumed.update(names)
        base["duration_sec"] = _check_number(base["duration_sec"],
                                             "duration_sec")
        notes = row.get("notes") or ""
        consumed.add("notes")
        extra = []
        for key, value in row.items():
            if key in consumed or value in (None, ""):
                continue
            if any(key == f"{metric}_{checkpoint}"
                   for metric in METRIC_FIELDS for checkpoint in CHECKPOINTS):
                continue
            extra.append(f"{key}={value}")
        if extra:
            preserved = "extra: " + "; ".join(extra)
            notes = f"{notes} | {preserved}" if notes else preserved
        base["notes"] = notes
        emitted = False
        for checkpoint in CHECKPOINTS:
            metrics = {}
            for metric in METRIC_FIELDS:
                value = row.get(f"{metric}_{checkpoint}") or ""
                metrics[metric] = _check_number(
                    value, f"{metric}_{checkpoint}",
                    allow_negative=(metric == "followers_delta"))
            if not any(metrics.values()):
                continue
            out = dict(base)
            out.update(metrics)
            out["checkpoint"] = checkpoint
            converted.append(out)
            emitted = True
        if not emitted:
            converted.append(base)
    return converted


def convert_file(source: Path, destination: Path,
                 overwrite: bool = False) -> dict:
    if destination.exists() and not overwrite:
        raise ValueError(
            f"{destination} already exists; pass --overwrite to replace it")
    with source.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    converted = convert_rows(rows)
    with destination.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=LEDGER_FIELDS)
        writer.writeheader()
        writer.writerows(converted)
    return {"source_rows": len(rows), "converted_rows": len(converted),
            "output": str(destination)}
