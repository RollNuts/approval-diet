# AGENTS.md

Instructions for any executor (human or AI) working in this repository.
This file is executor-independent: no specific AI product or model is assumed.

## Where work is defined
- Tasks are defined in GitHub Issues. One issue = one deliverable.
- Issue bodies carry the instruction, scope, and completion criteria.
- Deliverables land as branches and commits. Record the commit SHA in the issue.

## Completion criteria
- Write completion criteria as measurable numbers where possible
  (test counts, thresholds, file paths, exit codes), not impressions.
- Run the test suite before claiming completion. Report the actual result.
- Mechanical checks (tests, format validation, scans) belong in CI.

## Hard rules
- Free first: no paid services, no metered APIs, no credit-card registration
  as a premise of any design.
- No personal information in this repository: no real names beyond the public
  account handle, no email addresses, no local filesystem paths, no tokens,
  keys, or credentials of any kind.
- Publishing, posting, sending, or anything that moves money requires the
  owner's explicit confirmation first.
- Do not rush. Be careful, prioritize quality over speed.
- Keep the surface small: do not add services, dashboards, or ledgers when an
  existing one can absorb the work.

## Workflow
- Do not push directly to `main` for feature work; use a branch named after
  the work (`feat/...`, `fix/...`, `docs/...`), never after the executor.
- Small, reviewable commits. One concern per commit where practical.
- If blocked, record the blocker and the exact stopping point in the issue
  instead of retrying blindly. Rate-limit signals (429) mean stop and report.
