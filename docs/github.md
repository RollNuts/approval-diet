# Optional GitHub queue

The CLI works offline. Import a local JSON fixture for each task, then list the queue.

```console
python -m approval_diet queue examples/issues/task.json examples/issues/review.json
python -m approval_diet queue
```

A fixture has exactly three fields. Use the opaque identifier from your action as
`task_id`, set `status` to one of the five names below, and put the complete issue
text in `body`. For a GitHub issue, a stable ID such as `issue-42` works well in a
single-repository workspace. The CLI never calls GitHub. Use fixtures to update
the local mirror when a task changes.

## Issue body

Begin the issue at the first character with this block. The four lines can be
reordered. Use one space after each colon and lowercase booleans.

```text
---
approval-level: batch
risk: low
scope: local-workspace
reversible: true
---
Prepare a documentation draft and describe the rollback plan.
```

The parser accepts LF or CRLF line endings. It rejects missing, duplicate or
extra fields, indentation, comments, quotes, YAML tags, nested values and
wildcards. Prose after the block is ignored and excluded from local task rows.
Task IDs and scope hints are 1–64 ASCII letters, digits, underscores or hyphens,
starting with a letter or digit.

| Field | Accepted values | Effect |
| --- | --- | --- |
| `approval-level` | auto, batch, ask, deny | Minimum review level |
| `risk` | low, medium, high | Floor of auto, batch, ask respectively |
| `scope` | Simple identifier | Informational only, never selects a grant |
| `reversible` | true, false | False raises review to at least ask |

The strictest hint wins. Even `approval:auto` confers **no permission**.
A local reimport preserves the highest prior risk and review level and remembers
a false reversibility claim. Use a new task ID for a separately reviewed change
of scope. A denied task remains blocked until marked done.

## Status and work in progress

Use one of `ready`, `in-progress`, `waiting-approval`, `blocked`, or `done`.
Only `in-progress` counts toward the policy's `wip_limit` (default 3). Entering
that state when other tasks already fill the limit sets this task to
`blocked` and flags a WIP violation. Refreshing an active task does not count
it twice. Free a slot and resubmit the blocked task to start it. The local
check and write share a SQLite transaction.

## Optional repository setup

For a future GitHub.com repository, enable Issues and Actions only when ready.
Keep the default branch and its workflows under operator control. Four Markdown
templates in `.github/ISSUE_TEMPLATE/` prefill the supported block. Leave it
at the beginning of the body. The workflow reads the repository's
`approval-diet.json` or falls back to `examples/policy.json` when absent.

On issue creation, edits, closing, reopening and label changes, the triage
workflow uses the default branch and the job's built-in token. Its permissions
are `contents: read` and `issues: write`. The adapter creates the twelve missing
labels listed in [labels.json](../.github/labels.json), retains unrelated
labels, and updates the managed approval, risk and status labels. No separate
GitHub token or Projects integration is required.

* Add a `status:` label to move a task. Closing sets `status:done`. Reopening
  requests `status:ready`.
* Invalid metadata produces a warning, `approval:deny`, `risk:high`, and
  `status:blocked` on an open issue. After repairing the body, the operator
  can remove obsolete stricter risk and approval labels, then add the desired
  status. Editing the body alone preserves stricter labels.
* WIP violations generate a workflow warning and `status:blocked`. The workflow
  counts other open in-progress issues and skips pull requests. GitHub labels
  are a snapshot. Concurrent edits may require a retry or manual reconciliation.
  There is no distributed lock, synchronization with SQLite or remote approval.
* The job consumes issue data as JSON using Python. No issue content enters
  shell commands. Keep credentials, personal data and private payloads out of
  issues, even in private repositories.

## Suggested Projects board

Add the repository's issues to a board and group cards by a single-select
**Status** field with Ready, In progress, Waiting approval, Blocked and Done
columns. Display Labels on each card. Mirror the corresponding `status:` label
when moving cards. Set an In progress column limit equal to `wip_limit`.
Create saved views filtered by `approval:batch` and `approval:ask` for routine
and immediate review. Make the actual decision against a local request ID
or batch ID. The workflow never writes Projects fields.
