"""Offline engagement analytics for the content pipeline ledger.

Likes alone do not tell you what to make next: a post can collect many
likes simply because it was shown to more people.  This module turns a
metrics ledger (views, likes, saves, shares, comments, follower delta)
into rates, per-topic/format/hook aggregates with small-sample shrinkage,
an exploration bonus for under-tested ideas, and a diversity penalty for
repeating whatever was posted most recently.  The output is a ranked,
explainable shortlist for choosing the next topic -- not a promise that
anything will go viral.

Everything is local and deterministic: no network, no credentials, no
platform SDK.  Blank metrics stay unknown and are never invented.
"""
import math
import statistics
from collections import defaultdict
from datetime import date
from typing import Any

# Relative value of one action per view.  A share or a new follower is
# worth more than a like because it brings the next viewer.
WEIGHTS = {"likes": 1.0, "comments": 3.0, "saves": 4.0,
           "shares": 5.0, "followers_delta": 8.0}
DIMENSIONS = ("topic", "format", "hook", "channel", "changed_variable",
              "duration_bucket")
# Prior strength for shrinkage: a topic needs roughly this many posts
# before its own average outweighs the global average.
PRIOR_POSTS = 3.0


def _number(row: dict, field: str):
    value = row.get(field, "")
    if value in ("", None):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"ledger field {field!r} is not numeric: {value!r}")
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"ledger field {field!r} must be a finite number >= 0")
    return number


def duration_bucket(row: dict) -> str:
    duration = _number(row, "duration_sec")
    if duration is None:
        return "unknown"
    for limit, label in ((15, "<15s"), (30, "15-30s"), (60, "30-60s"),
                         (90, "60-90s")):
        if duration < limit:
            return label
    return "90s+"


def latest_rows(ledger: list[dict]) -> list[dict]:
    """One row per post: the checkpoint with the most views.

    Ledgers record the same post at 24h/72h/7d; counting every checkpoint
    would double-count one post and bias topics measured more often.
    """
    best: dict[tuple, dict] = {}
    for row in ledger:
        key = (row.get("channel", ""), row.get("item_id", ""),
               row.get("post_url", ""))
        views = _number(row, "views") or -1
        if key not in best or views >= (_number(best[key], "views") or -1):
            best[key] = row
    return list(best.values())


def post_metrics(row: dict) -> dict:
    """Rates and a composite score for one post; blanks stay ``None``."""
    views = _number(row, "views")
    metrics: dict[str, Any] = {"views": views}
    weighted = 0.0
    seen = False
    for field, weight in WEIGHTS.items():
        value = _number(row, field)
        metrics[field] = value
        metrics[f"{field}_rate"] = (
            value / views if views and value is not None else None)
        if value is not None:
            weighted += weight * value
            seen = True
    metrics["engagement_rate"] = (
        sum(_number(row, f) or 0 for f in WEIGHTS if _number(row, f) is not None)
        / views if views and seen else None)
    metrics["weighted_engagement_rate"] = (
        weighted / views if views and seen else None)
    # Reach matters, but logarithmically: 10x the views is not 10x the
    # evidence that the topic is good.  Quality (weighted rate) scales it.
    metrics["score"] = (
        math.log1p(views) * (0.5 + metrics["weighted_engagement_rate"])
        if views and metrics["weighted_engagement_rate"] is not None else None)
    return metrics


def _mean(values: list[float]):
    return sum(values) / len(values) if values else None


def _shrunk(values: list[float], global_mean):
    """Mean pulled toward the global mean until the sample earns trust."""
    if not values or global_mean is None:
        return None
    n = len(values)
    return (n / (n + PRIOR_POSTS)) * _mean(values) + (
        PRIOR_POSTS / (n + PRIOR_POSTS)) * global_mean


def _dimension_value(row: dict, dimension: str) -> str:
    if dimension == "duration_bucket":
        return duration_bucket(row)
    value = str(row.get(dimension, "") or "").strip()
    return value or "unknown"


def aggregate(rows: list[dict], dimension: str) -> list[dict]:
    """Rank the values of one dimension (topic, format, hook, ...)."""
    if dimension not in DIMENSIONS:
        raise ValueError(f"dimension must be one of {DIMENSIONS}")
    scored = [(row, post_metrics(row)) for row in rows]
    global_score = _mean([m["score"] for _, m in scored if m["score"] is not None])
    total = len(scored)
    groups: dict[str, list] = defaultdict(list)
    for row, metrics in scored:
        groups[_dimension_value(row, dimension)].append(metrics)
    ranked = []
    for value, members in groups.items():
        views = [m["views"] for m in members if m["views"] is not None]
        scores = [m["score"] for m in members if m["score"] is not None]
        shrunk = _shrunk(scores, global_score)
        # UCB-style exploration bonus: under-tested values get a fair
        # chance instead of the winner being reposted forever.
        bonus = math.sqrt(2.0 * math.log(total + 2) / (len(members) + 1))
        ranked.append({
            "value": value,
            "posts": len(members),
            "median_views": statistics.median(views) if views else None,
            "total_views": sum(views) if views else None,
            "like_rate": _mean([m["likes_rate"] for m in members
                                if m["likes_rate"] is not None]),
            "save_rate": _mean([m["saves_rate"] for m in members
                                if m["saves_rate"] is not None]),
            "share_rate": _mean([m["shares_rate"] for m in members
                                 if m["shares_rate"] is not None]),
            "comment_rate": _mean([m["comments_rate"] for m in members
                                   if m["comments_rate"] is not None]),
            "follower_rate": _mean([m["followers_delta_rate"] for m in members
                                    if m["followers_delta_rate"] is not None]),
            "score": _mean(scores),
            "shrunk_score": shrunk,
            "exploration_bonus": bonus,
            "rank_score": (shrunk + bonus) if shrunk is not None else None,
            "confidence": ("low" if len(members) < 3 else
                           "medium" if len(members) < 8 else "high"),
        })
    ranked.sort(key=lambda e: (e["rank_score"] is not None,
                               e["rank_score"] or 0), reverse=True)
    return ranked


def trend(rows: list[dict]) -> dict:
    """Recent half vs earlier half, by post date, on log views."""
    dated = []
    for row in rows:
        try:
            when = date.fromisoformat(str(row.get("date", ""))[:10])
        except ValueError:
            continue
        views = _number(row, "views")
        if views:
            dated.append((when, math.log1p(views)))
    dated.sort()
    if len(dated) < 4:
        return {"posts": len(dated), "direction": "insufficient_data",
                "recent_vs_earlier": None}
    half = len(dated) // 2
    earlier = _mean([v for _, v in dated[:half]])
    recent = _mean([v for _, v in dated[half:]])
    ratio = math.expm1(recent) / math.expm1(earlier) if earlier else None
    direction = ("up" if ratio and ratio > 1.2 else
                 "down" if ratio and ratio < 0.8 else "flat")
    return {"posts": len(dated), "direction": direction,
            "recent_vs_earlier": ratio}


def recommend(rows: list[dict], candidates: list[dict], *,
              recent: int = 5) -> list[dict]:
    """Rank candidate next topics against history, penalizing repeats.

    Each candidate is ``{"topic": ..., "format": ..., "hook": ...}`` with
    only ``topic`` required.  Unseen topics are not scored zero: they get
    the global average plus an exploration bonus, so the shortlist mixes
    proven topics with deliberate experiments.  A topic posted among the
    most recent ``recent`` posts is penalized, because posting the same
    thing again is how a feed goes stale.
    """
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("candidates must be a non-empty list")
    stats = {dim: {e["value"]: e for e in aggregate(rows, dim)}
             for dim in ("topic", "format", "hook")}
    global_score = _mean([post_metrics(r)["score"] for r in rows
                          if post_metrics(r)["score"] is not None])
    dated = sorted(rows, key=lambda r: str(r.get("date", "")))
    recent_topics = [str(r.get("topic", "")).strip()
                     for r in dated[-recent:]] if recent > 0 else []
    results = []
    for candidate in candidates:
        if not isinstance(candidate, dict) or not str(
                candidate.get("topic", "")).strip():
            raise ValueError("each candidate needs a non-empty topic")
        topic = str(candidate["topic"]).strip()
        parts, reasons = [], []
        for dim in ("topic", "format", "hook"):
            value = str(candidate.get(dim, "") or "").strip()
            if not value:
                continue
            entry = stats[dim].get(value)
            if entry and entry["rank_score"] is not None:
                parts.append(entry["rank_score"])
                reasons.append(
                    f"{dim} {value!r}: {entry['posts']} post(s), "
                    f"median views {entry['median_views']}, "
                    f"like rate {entry['like_rate']}, "
                    f"confidence {entry['confidence']}")
            else:
                base = global_score or 0.0
                bonus = math.sqrt(2.0 * math.log(len(rows) + 2))
                parts.append(base + bonus)
                reasons.append(f"{dim} {value!r}: untested, exploration bonus")
        score = _mean(parts) or 0.0
        repeats = recent_topics.count(topic)
        if repeats:
            penalty = 0.5 * repeats
            score -= penalty
            reasons.append(
                f"posted {repeats} time(s) in the last {recent} posts: "
                f"-{penalty} diversity penalty")
        results.append({"topic": topic,
                        "format": candidate.get("format"),
                        "hook": candidate.get("hook"),
                        "score": score, "reasons": reasons})
    results.sort(key=lambda e: e["score"], reverse=True)
    return results


def analyze(ledger: list[dict], *, candidates: list[dict] | None = None,
            recent: int = 5) -> dict:
    rows = latest_rows(ledger)
    scored = [(row, post_metrics(row)) for row in rows]
    with_views = [(r, m) for r, m in scored if m["views"]]
    warnings = []
    if len(with_views) < 5:
        warnings.append("fewer than 5 posts with views: rankings are "
                        "exploration hints, not evidence")
    if any(m["likes"] is None for _, m in with_views):
        warnings.append("some posts have no like count recorded; "
                        "their like rate is unknown, not zero")
    if all(not str(r.get("topic", "")).strip() for r in rows):
        warnings.append("no topic column filled in: fill topic/format/hook "
                        "in the ledger so topic choice can be learned")
    top = sorted(with_views, key=lambda pair: pair[1]["score"] or 0,
                 reverse=True)[:5]
    result = {
        "posts": len(rows),
        "posts_with_views": len(with_views),
        "total_views": sum(m["views"] for _, m in with_views) or None,
        "total_likes": sum(m["likes"] for _, m in with_views
                           if m["likes"] is not None) or None,
        "trend": trend(rows),
        "top_posts": [{
            "item_id": r.get("item_id"), "channel": r.get("channel"),
            "topic": r.get("topic") or None, "views": m["views"],
            "likes": m["likes"], "like_rate": m["likes_rate"],
            "save_rate": m["saves_rate"], "share_rate": m["shares_rate"],
            "score": m["score"],
        } for r, m in top],
        "dimensions": {dim: aggregate(rows, dim) for dim in DIMENSIONS},
        "warnings": warnings,
    }
    if candidates:
        result["recommendations"] = recommend(rows, candidates, recent=recent)
    return result


def _fmt(value, digits=4):
    if value is None:
        return "-"
    if isinstance(value, float):
        if value == int(value) and abs(value) >= 100:
            return f"{int(value):,}"
        return f"{value:.{digits}g}"
    return str(value)


def markdown(result: dict) -> str:
    lines = ["# Engagement analysis", "",
             f"{result['posts']} post(s), {result['posts_with_views']} with views, "
             f"total views {_fmt(result['total_views'])}, "
             f"total likes {_fmt(result['total_likes'])}.",
             f"Trend: {result['trend']['direction']} "
             f"(recent/earlier {_fmt(result['trend']['recent_vs_earlier'], 3)}).",
             ""]
    for warning in result["warnings"]:
        lines.append(f"> Warning: {warning}")
    if result["warnings"]:
        lines.append("")
    lines += ["## Top posts", "",
              "| item | channel | topic | views | likes | like rate | save rate | share rate |",
              "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    for post in result["top_posts"]:
        lines.append(
            f"| {post['item_id']} | {post['channel']} | {post['topic'] or '-'} "
            f"| {_fmt(post['views'])} | {_fmt(post['likes'])} "
            f"| {_fmt(post['like_rate'])} | {_fmt(post['save_rate'])} "
            f"| {_fmt(post['share_rate'])} |")
    for dim in ("topic", "format", "hook"):
        entries = [e for e in result["dimensions"][dim]
                   if e["value"] != "unknown"]
        if not entries:
            continue
        lines += ["", f"## By {dim}", "",
                  "| value | posts | median views | like rate | save rate | share rate | rank score | confidence |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
        for e in entries:
            lines.append(
                f"| {e['value']} | {e['posts']} | {_fmt(e['median_views'])} "
                f"| {_fmt(e['like_rate'])} | {_fmt(e['save_rate'])} "
                f"| {_fmt(e['share_rate'])} | {_fmt(e['rank_score'], 3)} "
                f"| {e['confidence']} |")
    if result.get("recommendations"):
        lines += ["", "## Next-topic shortlist", ""]
        for i, rec in enumerate(result["recommendations"], 1):
            lines.append(f"{i}. **{rec['topic']}** "
                         f"(score {_fmt(rec['score'], 3)})")
            for reason in rec["reasons"]:
                lines.append(f"   - {reason}")
    lines += ["", "Rates beat raw likes: likes grow with reach, so compare "
              "like/save/share per view. Change one variable at a time and "
              "record it in `changed_variable`."]
    return "\n".join(lines) + "\n"
