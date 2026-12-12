# Content pipeline

A generic replacement for a hand-run daily posting routine. The original
routine posted one vertical short video a day to two platforms, with a
duration floor on one of them, different caption rules per platform, an
AI label, a duplicate check, and a metrics ledger. All of that is data
here, so the same code serves any creator, platform, or medium.

## Pieces

| Piece | What it does |
| --- | --- |
| Channel config | Duration floor, aspect ratio, native-aspect requirement, AI-label requirement, required/forbidden caption text, visibility. See `examples/pipeline/config.json`. |
| Item manifest | Opaque ID, media SHA-256, measured duration and dimensions, whether the aspect is native (not cropped or padded from another shape), AI-generated flag, per-channel captions, QC result. Media bytes never enter this tool. |
| QC gates | `check_item` returns failure codes: QC not passed, duration below floor, aspect mismatch, not native aspect, caption missing, required text absent, forbidden text present. Any failure means do not post. |
| Ledger | One CSV row per post/checkpoint. Missing metrics stay blank; numbers are never invented. Duplicate detection uses item ID or media hash per channel. |
| Proposal | `publish_proposal` emits an approval-diet `publish.public` action whose payload digest binds channel, item, caption, visibility and AI-label flag. |
| Metrics | Save, share and follower-conversion rates per channel, averaged only over rows that actually have data. Judge by rates, not raw views; change one variable at a time and record it in `changed_variable`. |

## Daily loop

1. Record metrics for earlier posts at fixed checkpoints (for example
   24h, 72h, 7d) into the ledger. Leave unavailable fields blank.
2. Plan: `python -m approval_diet pipeline plan CONFIG.json ITEMS.json --ledger LEDGER.csv`
   picks the first postable, not-yet-posted item per channel and lists
   why everything else was skipped.
3. Build the proposal for the chosen item:
   `python -m approval_diet pipeline proposal CONFIG.json ITEM.json --channel NAME --task-id T --action-id A`
4. Submit it through the normal approval flow (`request`, digest,
   approve, `consume`). Publication is external and public, so it
   classifies as `ask` and gets an individual decision. An operator who
   has pre-authorized a daily routine approves the digest once; the
   one-shot consumption still prevents replay or caption swaps.
5. A trusted platform adapter performs the upload with its own
   credentials, then appends the ledger row with the post URL.
6. Review rates weekly; change exactly one variable (hook, duration,
   posting time, first caption line, format, music) and note it.

## Stop conditions

- Rate-limit or quota errors from a platform or generator: stop for the
  day, do not retry in a loop. Post from existing stock or skip.
- QC failure or empty stock: skip the day rather than lowering the gate.
- An approval that expires unanswered is reported, not resubmitted
  automatically.

## Boundaries

This module never posts, never holds credentials, and never touches a
network. Platform adapters are separate, operator-controlled code.
Caption rules are operator configuration: for example, one channel may
forbid promotional text that another channel requires. Keep secrets and
personal data out of captions, IDs and ledger notes.
