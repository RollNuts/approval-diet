# approval-diet

**One daily review for AI edits. You decide what goes live.**

[![tests](https://github.com/RollNuts/approval-diet/actions/workflows/tests.yml/badge.svg)](https://github.com/RollNuts/approval-diet/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Runtime](https://img.shields.io/badge/runtime-stdlib%20only-0F766E)
![Telemetry](https://img.shields.io/badge/telemetry-none-475569)
[![License](https://img.shields.io/badge/license-MIT-2563EB)](LICENSE)

![approval-diet demo](assets/demo.png)

## Five actions. Two human decisions.

```text
  Read outline.md           AUTO    Authorized
  Edit outline.md           BATCH   ┐
  Edit checklist.md         BATCH   ┘ One review
  Publish release note      ASK     Waiting for you
  Access credentials        DENY    Blocked
```

Approve both edits together. Publishing still needs your permission.
Fixing three typos shouldn't interrupt you three times — publishing
the draft should.

You gave your AI agents permission to work, and now they ask you to
approve *everything* — every file read, every draft, every test run.
The other option, full auto-approve, is how a credential ends up in a
public post.

`approval-diet` is the middle path: a local, offline approval queue
that classifies every agent action by risk, lets the safe ones through,
batches the reversible ones into **one daily digest**, and keeps
publishing, spending, and secrets under individual human control.
It works with any agent — Muse, Codex, ChatGPT, or your own scripts —
because it is just a CLI with a JSON contract. Python standard library
only, zero recurring cost, no telemetry.

| Level | Meaning | Example |
| --- | --- | --- |
| 🟢 `auto` | Proceed, no interruption | Read a workspace file, run local tests |
| 🔵 `batch` | One shared review in the daily digest | Reversible edits with a rollback plan |
| 🟠 `ask` | Individual human decision | Publish, send a message, spend money |
| 🔴 `deny` | Blocked — approval cannot release it | Disclose a credential, touch a protected path |

## Try it in 60 seconds

Nothing to install. Python 3.11+ and a clone are enough:

```console
git clone https://github.com/RollNuts/approval-diet.git
cd approval-diet
python -m approval_diet init
python -m approval_diet classify examples/actions/auto-read.json    # -> auto
python -m approval_diet classify examples/actions/deny-secret.json  # -> deny
python -m approval_diet request examples/actions/batch-outline.json
python -m approval_diet request examples/actions/ask-publish.json
python -m approval_diet digest --format markdown
```

The digest shows the reversible edit waiting in a batch and the
publication held for individual review. That is the whole idea:
**fewer, better-timed interruptions.**

## Why not just…

| Scenario | Approve everything | YOLO mode | approval-diet |
| --- | --- | --- | --- |
| Read workspace files | Every time | Unchecked | Automatic |
| Make 10 reversible edits | 10 reviews | Unchecked | 1 batch review |
| Publish a post | Individual review | Unchecked | Individual review |
| Spend money | Individual review | Unchecked | Individual review |
| Access credentials | Manual decision | Unchecked | Blocked |
| Reuse an approval | Depends on setup | Unchecked | Rejected |

## Highlights

- **Fail-closed classification** across seven risk dimensions
  (reversibility, externality, money, publicity, credentials,
  destructiveness, blast radius). Unknown actions never become `auto`.
- **One-shot authorizations** bound to a SHA-256 fingerprint of the
  exact action. Replay and payload substitution are refused.
- **Daily digest** — approve a batch of reversible edits in one review;
  `ask` items are always decided individually.
- **Time-limited scopes** — grant `file.write` in one directory for
  15 minutes, capped and revocable, instead of permanent trust.
- **Audit + stats** — SQLite log of every decision, plus an
  "interruptions avoided" counter so you can see the diet working.
- **Content pipeline module** — channel rules as data, mechanical QC
  gates, duplicate refusal, and posting as an ordinary `publish.public`
  proposal. Bring your own platform adapter.
- **Engagement analytics** — likes/views/saves/shares from the pipeline
  ledger become rates (not raw likes), per-topic/format/hook rankings
  with small-sample shrinkage, and an explainable next-topic shortlist
  with an exploration bonus for untested ideas and a diversity penalty
  for repeats. `pipeline analyze LEDGER.csv --candidates CANDIDATES.json`
- **88 offline tests**, CI on Ubuntu + Windows, Python 3.11 / 3.13.

## 日本語で一言

AIエージェントに仕事を任せると、承認カードが山ほど来る。
かといって全部自動承認は怖い。approval-diet は、その中間です。
安全な作業は自動で通し、戻せる編集は1日1回のダイジェストで
まとめて承認し、公開・課金・秘密情報だけは個別に止める。
特定のAIに依存しない、無料・オフライン・標準ライブラリのみの
小さなOSSです。

---

## Five-minute quick start

Open a terminal in the repository. Use a Python 3.11+ interpreter for `python` throughout. On systems with the Windows launcher, `py -3.11` works in its place.

```console
python -m approval_diet init
python -m approval_diet policy validate
python -m approval_diet classify examples/actions/auto-read.json
python -m approval_diet classify examples/actions/deny-secret.json
python -m approval_diet request examples/actions/batch-outline.json
python -m approval_diet request examples/actions/batch-checklist.json
python -m approval_diet request examples/actions/ask-publish.json
python -m approval_diet digest --format markdown
```

`init` prepares `workspace/`, the operator's `approval-diet.json` and `.approval-diet/state.sqlite3`. The read classifies as `auto` and credential disclosure as `deny`. On a fresh project the digest now shows two edits in a batch and one publication awaiting individual review. The examples only exercise authorization.

Review the descriptions, targets and rollback plans. Use `show REQUEST_ID` to inspect the full stored proposal and compare its payload digest with the planned bytes. In the commands below, replace `BATCH_ID` with the batch ID **from the digest you reviewed**. Replace `OUTLINE_REQUEST_ID` with the outline's request ID and `PUBLISH_REQUEST_ID` with the publication's request ID.

```console
python -m approval_diet approve --batch BATCH_ID
python -m approval_diet consume OUTLINE_REQUEST_ID examples/actions/batch-outline.json
python -m approval_diet status PUBLISH_REQUEST_ID
python -m approval_diet stats
python -m approval_diet audit
```

Consumption returns a receipt. A second consumption of the same request fails. The publication still shows `pending`. It can be decided by ID. Use a separate state directory for experiments with the global option `python -m approval_diet --root PATH COMMAND`. Action file arguments refer to files relative to your current working directory. Local resource names in those files are relative to the project root.

Run the test suite offline with `python -m unittest discover -s tests -v`.

## Risk classification

Each dimension has a floor. The maximum of all risk floors, applicable policy rules and issue hints determines the base level. Order of precedence is `deny > ask > batch > auto`. A named, active grant may cover eligible low-impact work. Mandatory human review always applies.

| Dimension | Default decision floor |
| --- | --- |
| Reversibility | `ask` if rollback is unavailable. For non-read actions, `reversible: true` also requires a nonblank rollback description. |
| Externality | `ask` for external actions or an external-effect flag. |
| Money | `ask` for a financial commitment or an asserted monetary impact. |
| Publicity | `ask` for public publication or an asserted public effect. |
| Credentials | `deny` for credential access, disclosure or an asserted credential impact. Protected paths also produce `deny`. |
| Destructiveness | `ask` for deletion or destructive modification. Ordinary snapshot-backed edits fall under the configured write rule. |
| Blast radius | Count declared affected resources or use a larger explicit estimate. Default cutoffs are `batch` at 3, `ask` at 10 and `deny` at 50. |

| Result | Example under the bundled policy | Action for the caller |
| --- | --- | --- |
| `auto` | One workspace file read, a sandboxed local test, or creation of a new draft with rollback | Submit, then consume the unchanged authorized request. |
| `batch` | A reversible `file.write` inside the authorized workspace | Wait for a reviewed batch or individual decision. |
| `ask` | `publish.public`, `message.send` or `payment.commit` | Present the request for explicit individual review. |
| `deny` | `credential.disclose`, an unsafe path or a protected resource | Stop. A human approval cannot release it. |

A well-formed, unrecognized action receives the configured fallback of `ask` or `deny`. Malformed input produces an error and no authorization. Executors should implement only action types they understand.

## Policy configuration

Edit `approval-diet.json` as the operator, then run `policy validate`. It is a versioned JSON object. UTF-8 input, unique keys, strict field names and genuine JSON booleans are required. The bundled configuration is ready to copy. [Example policy](examples/policy.json)

| Field | Meaning |
| --- | --- |
| `version` | Integer `1` selects this schema. |
| `default_level` | Fallback for unmatched actions or uncovered resources, `ask` by default or `deny` for a closed allowlist. |
| `workspaces` | Non-overlapping project-relative directory boundaries such as `["./workspace"]`. When omitted, boundaries are inferred from explicit local rule scopes. |
| `protected` | Files or subtrees inside a workspace that always require denial. Include every project-specific sensitive path. |
| `thresholds` | Integer `batch_at`, `ask_at`, `deny_at` cutoffs in strictly increasing order between 1 and 1000. |
| `wip_limit` | Maximum number of local tasks in `in-progress`. Default 3. |
| `rules` | Rules with unique `id`, exact `action`, `level` and a `scope` for local permissions. Optional `require_reversible` selects only reversible proposals. Optional `human_required: true` keeps `batch` actions under human review even when a grant matches. |

Supported policy action names are `file.read`, `file.write`, `file.delete`, `draft.create`, `test.run`, `publish.public`, `message.send`, `payment.commit`, `credential.access` and `credential.disclose`. Rules cannot lower built-in floors. Duplicate conditions are rejected. Overlapping distinct rules use the strictest matching level across affected resources.

Use literal `/`-separated relative paths. Absolute paths, `..`, wildcards, links, device names and reserved locations such as `.git`, `.env` and the control database fail closed. Authorize exact files under one workspace per action. Directory operations and recursive wildcards are outside the MVP.

## Proposals and the agent contract

Use one opaque `task_id` for a unit of work and one globally unique opaque `action_id` for each intended operation. Keep an action ID stable across retries. IDs are 1–64 ASCII letters, digits, underscores or hyphens and start with a letter or digit. Include a dotted `action`, a nonempty list of distinct `resources`, a short `description` and a boolean `reversible`. Use project-relative file names for local actions and opaque destination IDs for external actions.

`rollback` describes how to recover. Optional booleans `external`, `money`, `public`, `credentials` and `destructive` can raise risk. Optional `blast_radius` must cover at least the listed resources. `issue`, when supplied, contains the four supported issue fields. A scope belongs to the operator's grant registry. Select it explicitly with `--scope` on `classify` or `request`.

For a write, draft, test, publication, message or payment, include `payload_sha256`, the lowercase 64-digit SHA-256 digest of the exact operation payload. In `batch-outline.json` the proposed file bytes are `# Outline\n\n- Introduction\n` encoded as UTF-8. The path and operation type are bound by the enclosing action fingerprint. In a real adapter also bind other effect-bearing parameters and preconditions to that digest. The enclosing proposal fingerprint is SHA-256 of ASCII JSON produced by `json.dumps(action, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)`. Object key order and indentation may change between calls. Array order and every field value are significant. Keep the original operation and payload in trusted storage. [Example proposals](examples/actions/)

| Step | Command after `python -m approval_diet` | Contract |
| --- | --- | --- |
| Preview | `classify ACTION.json [--scope ID]` | Returns one effective `level`, dimensions, matched rules, reasons, required authorization, matching policy boundaries and applicable grant ID. |
| Submit | `request ACTION.json [--scope ID]` | Returns a stable `request_id`, fingerprint and status. Retrying unchanged input retrieves the existing request. Reusing its action ID for changed content fails. |
| Inspect one proposal | `show REQUEST_ID` | Returns the stored proposal, payload digest when supplied, fingerprint and decision. Denied requests return `proposal: null`. |
| Poll | `status REQUEST_ID` | Only `authorized` can proceed to consumption. Route `pending` to human review, and hold `deferred`. Stop on stale, denied, rejected or consumed requests. |
| Review | `digest --format json` or `digest --format markdown` | Saves eligible batches, individual asks, deferred work and stale IDs. Use `digest --snapshot SNAPSHOT_ID` to retrieve the original review. |
| Decide | `approve --batch BATCH_ID`, `approve REQUEST_ID`, `reject REQUEST_ID`, `defer REQUEST_ID` | A batch applies only to its immutable membership. Pass multiple request IDs to approve a selection of batch items atomically. Decide each ask individually. Approve or reject a deferred item individually. Generate a new digest after decisions change membership. |
| Consume | `consume REQUEST_ID ACTION.json` | The trusted executor supplies the exact proposal again, checks a successful receipt and performs that exact action once. |
| Inspect | `queue`, `scope list`, `audit`, `stats` | Local task state, grants, structured audit events and aggregate counts. |

For example, a trusted adapter can submit a validated proposal, save the returned ID, and hand a pending request to the review UI.

```python
import json
import subprocess
import sys

def call(*args: str) -> dict:
    run = subprocess.run(
        [sys.executable, "-m", "approval_diet", *args],
        text=True, capture_output=True, check=True,
    )
    return json.loads(run.stdout)

proposal = "examples/actions/batch-outline.json"
request = call("request", proposal)
print(request["request_id"], request["status"])
```

A trusted executor can use the same helper after review. First revalidate the payload bytes, destination and expected preconditions against the saved proposal. Then claim the one-shot authorization.

```python
status = call("status", request["request_id"])
if status["status"] == "authorized":
    receipt = call("consume", request["request_id"], proposal)
    if receipt.get("consumed") is True and receipt["fingerprint"] == request["fingerprint"]:
        print("Authorization consumed for", receipt["request_id"])
        # Dispatch the validated operation here.
```

Approval decisions and state mutations use SQLite transactions. Issued authorizations expire after 24 hours. Consumption rechecks the action fingerprint, effective project policy, task restrictions, current paths, expiry and any named grant before atomically marking the request consumed. For local targets, the stored metadata fingerprint covers existence, device/inode, file mode, size, modification time and status-change time as reported by the host. A change requires a fresh review. A changed action or stale policy requires a fresh proposal ID and review. A successful `classify`, `request` or `status` response always requires the separate `consume` step before dispatch.

Commands return JSON on stdout except for human-readable help and Markdown digests. Errors produce JSON on stderr. Inspect status and level even when the command succeeded. Exit codes are `0` for success (including a classified denial or a pending request), `2` for argument or validation errors, `3` for an invalid state transition or stale/replayed authorization, and `1` for operational errors. Use `--dry-run` on database mutations to roll them back and inspect a JSON preview. Initialization creates filesystem state and has no preview. Only a real successful `consume` returns a top-level `consumed: true` receipt.

## Sample daily digest

Run `digest` when you review your day. It covers all outstanding work, including earlier submissions. Within the batch, it groups by task, action type and risk. The risk label is high for individual-review and denied base decisions. A batch-size blast radius or medium issue risk gives medium, and other eligible items show low. The saved review ID retrieves the full historical display. The batch ID authorizes only the eligible members after revalidation. This is an excerpt with shortened IDs for readability. Use the full IDs printed by the CLI.

```text
# Approval digest

3 pending · 2 in batch · 1 individual · 0 deferred

Saved review dig_…

## Batch bat_…
### t10 · file.write · batch · low

- req_93b6… — Save the revised outline.
  - Resources workspace/outline.md · Estimated blast radius 1
  - Reversible yes · Rollback Restore outline.md from the pre-write snapshot.
  - Reasons policy_batch
- req_dce2… — Save the review checklist.
  - Resources workspace/checklist.md · Estimated blast radius 1
  - Reversible yes · Rollback Restore checklist.md from the pre-write snapshot.
  - Reasons policy_batch

## Individual approval required (excluded from batch)

- req_3e53… · t11 · publish.public · ask · high — Publish the approved release note.
```

## Time-limited scopes

The operator grants a unique ID for specific action types under one existing directory, with a risk ceiling (`auto` or `batch`), UTC creation/expiry times and an optional positive `max_actions`. This MVP supports scoped `file.read` and `file.write`. The grant ceiling keeps public, destructive, unknown and denied work outside its authority. Mandatory human review also takes precedence. Multiple resources must all fit its boundary.

Use this example on a fresh project. It creates a one-use grant for one subdirectory and refreshes the historical timestamps in the sample JSON. Run the Python snippet from the repository after `init`.

```python
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

target = Path("workspace/notes")
target.mkdir(exist_ok=True)
grant = json.loads(Path("examples/scope.json").read_text(encoding="utf-8"))
start = datetime.now(UTC)
grant.update(workspace=target.as_posix(), created_at=start.isoformat(),
             expires_at=(start + timedelta(minutes=15)).isoformat())
Path(".approval-diet/grant.json").write_text(json.dumps(grant), encoding="utf-8")
action = json.loads(Path("examples/actions/batch-outline.json").read_text(encoding="utf-8"))
action.update(action_id="a106", resources=["workspace/notes/outline.md"])
Path(".approval-diet/scoped-action.json").write_text(json.dumps(action), encoding="utf-8")
```

```console
python -m approval_diet scope grant .approval-diet/grant.json
python -m approval_diet request .approval-diet/scoped-action.json --scope local-edit
python -m approval_diet scope list
python -m approval_diet scope revoke local-edit
```

The request can initially show `authorized`. Revoking before consumption makes it stale. On a separate trial, consume while the grant is active to see `used` increase and its status become `exhausted`. Each use is charged on successful consumption. UTC expiration and action limits apply again at that point. Grant IDs are permanent. Use a fresh ID for a new window.

## GitHub Issues and Projects

For an offline task queue, run `python -m approval_diet queue examples/issues/task.json examples/issues/review.json`. Then use `queue` to list the tasks. The parser reads four literal fields between `---` lines. `approval-level`, `risk` and `reversible` can increase the review floor. The `scope` field is informational. The queue blocks an additional in-progress task once `wip_limit` is reached.

The local `.github/` scaffolding includes four issue templates, a label catalog, tests and a triage workflow for future activation. For a Projects board, group by Ready, In progress, Waiting approval, Blocked and Done. Display approval/risk labels and save separate batch and ask views. The optional workflow manages issue labels. Projects board moves and local fixture imports are operator-managed. [GitHub setup and fixture format](docs/github.md)

## Content pipeline

`pipeline plan|proposal|metrics|analyze` generalizes a daily posting routine:
channel rules (duration floor, aspect, native-aspect requirement, AI
label, caption rules) are configuration, items pass mechanical QC
gates, duplicates are refused against a metrics ledger, and posting is
an ordinary `publish.public` proposal through the approval flow. The
module never posts or holds credentials; a trusted platform adapter
consumes the authorized proposal. [Pipeline guide](docs/pipeline.md)
`pipeline analyze` reads the same ledger's views/likes/saves/shares and
ranks topics, formats and hooks by rate, then scores candidate next
topics with exploration and diversity corrections, so the next post is
chosen from evidence instead of habit. [Analytics guide](docs/analytics.md)

## Statistics

`stats` uses local request and decision rows. Repeated submissions and repeated approvals count once.

| Field | Calculation |
| --- | --- |
| `requests` | Count of distinct stored requests. |
| `automatic_approval_rate` | Requests initially classified `auto`, including scoped approvals, divided by all requests. Zero for an empty database. |
| `human_approval_count` | Number of approved request decisions, including those approved in batches. |
| `batch_approval_count` / `batch_approved_actions` | Distinct applied batch IDs / number of approved requests linked to those batches. |
| `denied_action_count` | Requests initially classified `deny`. Operator rejections are separate decisions. |
| `oldest_pending_seconds` | Whole seconds since the oldest request still stored as pending or deferred, or zero when none remain. |
| `estimated_interruptions_avoided` | Automatic approvals + batch-approved requests − applied batches. This estimate assumes each would otherwise need individual review. |

## Architecture and limits

`cli.py` parses commands. `policy.py`, `paths.py` and `classifier.py` validate the policy, check local boundaries and compute risk. `scopes.py` enforces grants. `approvals.py` manages request, review and consumption transitions. `digest.py` groups and renders requests. `issues.py` parses untrusted queue data. `storage.py` owns SQLite transactions and schema. `audit.py` writes structured events and computes statistics. `pipeline.py` is the generic content pipeline.

The CLI relies on an operator-controlled dispatcher to restrict who can approve, grant, revoke and consume. An agent with unrestricted shell or database access can bypass that boundary. Trusted adapters must independently verify operation details and rollback availability, recheck targets at the moment of execution, and handle crashes between local consumption and an external effect. An append-only local audit log protects against ordinary application edits. The host owner controls its integrity. Raw action contents belong in a separate trusted store. Keep personal information and secrets out of descriptions and paths as well as IDs. [Security model and operating assumptions](SECURITY.md)

Released under the [MIT License](LICENSE).

---

## Contributing & changelog

See [CONTRIBUTING.md](CONTRIBUTING.md) for the ground rules
(fail-closed, stdlib only, no secrets in fixtures) and
[CHANGELOG.md](CHANGELOG.md) for release notes.

If approval cards are eating your day too, a ⭐ helps other
agent users find this.
