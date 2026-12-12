# 30-second demo

Five actions, two human decisions. Every line below was verified
against the bundled examples.

```console
$ python -m approval_diet init
$ python -m approval_diet request examples/actions/auto-read.json    # level: auto
$ python -m approval_diet request examples/actions/deny-secret.json  # level: deny
$ python -m approval_diet request examples/actions/batch-outline.json
$ python -m approval_diet request examples/actions/batch-checklist.json
$ python -m approval_diet request examples/actions/ask-publish.json
$ python -m approval_diet digest --format markdown
3 pending · 2 in batch · 1 individual · 0 deferred
```

Approve the batch (use the `bat_…` ID from your digest), then check
that publishing is still waiting for you:

```console
$ python -m approval_diet approve --batch bat_…
$ python -m approval_diet status req_…        # the publish request: pending
```

Authorizations are single-use. Consuming the same approval twice
fails with exit code 3:

```console
$ python -m approval_diet consume req_… examples/actions/batch-outline.json
  "consumed": true
$ python -m approval_diet consume req_… examples/actions/batch-outline.json
{"error": "no unused authorization, check status", "exit_code": 3}
$ python -m approval_diet stats
  "estimated_interruptions_avoided": 2
```

The CLI authorizes actions; it does not execute the proposed edits or
publication. A trusted executor performs the exact approved action
once, after a successful `consume`.
