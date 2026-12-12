# Engagement analytics: likes, views, and choosing the next topic

Posting the same kind of video every day and hoping is not a strategy.
The pipeline ledger already records views, likes, saves, shares,
comments and follower delta per post. `pipeline analyze` turns that
ledger into a decision: which topics, formats and hooks actually earn
attention, and what to make next.

```console
python -m approval_diet pipeline analyze examples/pipeline/ledger.csv \
  --candidates examples/pipeline/candidates.json --format markdown
```

## Record topic metadata

The ledger has three topic columns — `topic`, `format`, `hook` — filled
in when the post is recorded:

| Column | Example values |
| --- | --- |
| `topic` | `magic-city`, `dragon-battle`, `cooking` |
| `format` | `flythrough`, `character-closeup`, `fixed-camera` |
| `hook` | `first-frame-landmark`, `roar-opening`, `question` |

Old ledgers without these columns still read fine; analytics warns that
topic choice cannot be learned until they are filled in. Add the three
columns to the header to start recording them. Blank metrics stay blank:
an unrecorded like count is unknown, never zero.

Record metrics at fixed checkpoints (24h, 72h, 7d). Analysis keeps one
row per post — the checkpoint with the most views — so a post measured
three times is not counted three times.

## What the analysis computes

- **Rates, not raw likes.** Likes grow with reach, so posts are compared
  by like/save/share/comment/follower rate per view. A share or a new
  follower is weighted above a like because it brings the next viewer.
- **A composite score** per post: log views (reach, with diminishing
  returns) scaled by weighted engagement quality.
- **Per-dimension rankings** for topic, format, hook, channel, changed
  variable and duration bucket: posts, median views, mean rates, and a
  confidence label (`low` under 3 posts, `medium` under 8).
- **Shrinkage.** A topic's average is pulled toward the global average
  until it has a few posts, so one lucky video does not crown a topic
  and one flop does not bury it.
- **Trend.** Recent half vs earlier half of posts, on log views.
- **Warnings** when the sample is too small or data is missing, instead
  of confident-looking nonsense.

## Choosing the next topic

Pass candidate ideas as JSON:

```json
{"candidates": [
  {"topic": "magic-city", "format": "flythrough", "hook": "first-frame-landmark"},
  {"topic": "underwater-city", "format": "flythrough", "hook": "first-frame-landmark"}
]}
```

Each candidate is scored from its topic/format/hook history, with two
corrections that keep a feed alive:

- **Exploration bonus (UCB-style).** Untested or rarely tested ideas get
  the global average plus a bonus that shrinks as they are tried, so the
  shortlist mixes proven topics with deliberate experiments instead of
  reposting the current winner forever.
- **Diversity penalty.** A topic posted among the most recent posts
  (`--recent`, default 5) is penalized per repeat. The same video, or
  the same topic back to back, is how a feed goes stale.

Every recommendation lists its reasons — post count, median views, like
rate, confidence, penalties — so the operator can disagree with the
ranking for a stated cause. The output is a shortlist, not an order:
nothing here posts, spends, or touches a network.

## Weekly loop

1. Record each post with topic/format/hook; update metrics at checkpoints.
2. Run `pipeline analyze` with next week's candidate topics.
3. Pick from the shortlist; change exactly one variable versus the last
   comparable post and record it in `changed_variable`.
4. After a few weeks, topics with `medium`/`high` confidence and high
   save/share rates are the proven core; keep roughly one slot in five
   for an untested candidate so the core keeps being challenged.

## Recording snapshots

Numbers read off a public post page (or any dashboard) go in as a
captured-at snapshot, so re-reading the same checkpoint never
double-counts and the capture time stays attached to the numbers:

```console
python -m approval_diet pipeline snapshot LEDGER.csv SNAPSHOT.json
```

```json
{"channel": "short-video", "item_id": "ep01", "checkpoint": "24h",
 "captured_at": "2026-01-02T21:00:00+09:00", "source": "public-page",
 "metrics": {"views": 1200, "likes": 90, "saves": 40,
             "shares": 18, "comments": 6}}
```

The snapshot must match a post already in the ledger (same channel and
`item_id` or `post_url`); date, duration and topic/format/hook are
copied from that post. `checkpoint` is `24h`, `72h` or `7d`, and
`captured_at` must be ISO 8601 with a timezone. A batch file
(`{"snapshots": [...]}`) is validated as a whole before anything is
written. Re-ingesting the exact same snapshot is skipped as a
duplicate; the same capture time with different metrics is refused as
a conflict. Unknown fields are rejected, so credentials cannot ride
along into the ledger, and nothing here touches a network. Add
`--dry-run` to preview without writing.

## Converting a wide ledger

If your existing ledger keeps one row per post with checkpoint
metrics in columns (`views_24h`, `likes_24h`, `views_72h`, ...),
convert it once instead of maintaining two formats:

```console
python -m approval_diet pipeline convert-wide WIDE.csv LEDGER.csv
```

Mapping: `platform`→`channel`, `ep`→`item_id`, `url`→`post_url`,
`length_sec`→`duration_sec`, `date`/`topic`/`format`/`hook`/`notes`
unchanged, and each `<metric>_<checkpoint>` column becomes that
metric on a row for the checkpoint (24h/72h/7d). A checkpoint row is
emitted only when a metric for it is recorded; a post with no
metrics still gets one row with a blank checkpoint. Blank metrics
stay blank, never zero. Columns with no target field are preserved
in `notes` as `extra: key=value; ...`, not dropped. After
conversion, keep the pipeline ledger as the single source of truth
and append new numbers with `pipeline snapshot`.
