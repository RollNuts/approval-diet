"""Strict JSON and shared wire formats."""
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
LEVELS = ("auto", "batch", "ask", "deny")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("ascii")).hexdigest()


def _unique(pairs: list[tuple]) -> dict:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj


def _invalid(_: str) -> None:
    raise ValueError("expected finite JSON numbers")


def read_json(path: Path) -> dict:
    with path.open("rb") as stream:
        data = stream.read(1_048_577)
    if len(data) > 1_048_576:
        raise ValueError("JSON file exceeds 1 MiB")
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid)
    except (UnicodeError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("expected valid UTF-8 JSON") from exc
    if not isinstance(obj, dict):
        raise ValueError("expected a JSON object")
    return obj
