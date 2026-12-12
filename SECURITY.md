# Security model

`approval-diet` issues single-use local authorization decisions. The operator owns the project root, policy, database, clock and command dispatcher. The caller that performs an action is responsible for enforcing the decision.

## Deployment boundary

Give each agent a narrow submission interface through a trusted wrapper. The wrapper fixes `--root` and the Python executable, verifies task ownership, and exposes only `classify`, `request` and `status`. Give the human operator exclusive access to policy edits, queue imports, scope grants and review commands. Only a trusted executor should call `consume`. Use OS accounts, file permissions or your existing agent sandbox to enforce these roles. The CLI itself runs with the current OS user's authority. An agent with that authority can approve its own work, change Python modules or replace the database.

Keep the program, policy and `.approval-diet/` outside agent-writable areas. If starting Python from source, use a trusted working directory and module search path. Use a private local disk and trusted filesystem. Protect backups to the same standard. An append-only SQLite audit table prevents ordinary row updates and deletes. A database owner can still alter its schema or replace it from backup. Restoring old state can make previously consumed approvals appear unused. Reconcile outstanding and consumed actions before resuming dispatch after a restore.

## Connecting an executor

1. Map each supported action type to one reviewed operation. Verify the exact target, parameters and destination in trusted code. Derive reversibility, permissions, data sensitivity, external effects and blast radius from that operation. Bind every effect-bearing input to the action fingerprint directly or through `payload_sha256`. For example, a payment manifest must include recipient, currency and amount. Keep raw manifests local to the executor.
2. Show the operator a meaningful description, rollback procedure and an inspectable diff or manifest for consequential actions. Compare the displayed digest with a hash of the exact proposed bytes. The CLI cannot inspect their meaning or verify an agent's description. Verify a rollback actually exists before marking an operation reversible.
3. Use a sandboxed, fixed test entry point for `test.run`. Local tests can execute code supplied by agents. Limit filesystem access, network and credentials. Implement `draft.create` with exclusive creation. Restrict file operations to exact named resources and block recursive expansion.
4. Verify that current targets and any expected pre-write file revisions still match the reviewed operation. Hold safe file handles or otherwise exclude path and symlink substitution between validation and I/O. Policy checks run at request and consumption time. Later changes to the filesystem or an external destination require checks in the executor.
5. Immediately before performing the effect, consume the request with the identical proposal. Process a successful, committed receipt once. Use a downstream idempotency key for external services. A crash after consumption may leave an effect unapplied or its result unknown. Reconcile the destination before requesting a replacement authorization.

The host's UTC clock determines grant and authorization validity. Keep time accurate. Revocation takes effect at the next check and cannot undo a consumed action. SQLite transactions serialize state changes on this machine. Sharing the DB over a network filesystem or coordinating multiple copies can compromise these guarantees.

## Privacy

The audit log contains UTC timestamps, event names, decisions, opaque request identifiers, hashed task/action identifiers, policy version, rule and reason codes, and scope identifiers when relevant. Keep all operator-defined rule and scope IDs impersonal. Hashing short identifiers does not make them confidential. The audit schema omits proposal descriptions, rollback text, resource names, payload contents and issue bodies.

The local request store, saved digest snapshots and review output contain proposal metadata, including descriptions and resource names. Use non-sensitive aliases and short summaries. Keep secrets, personal identifiers, URLs with credentials and payload bytes out of every input field, including free text. Store a digest of the exact operation in `payload_sha256`. The software has no general-purpose secret detector or built-in database encryption.

## Reporting a problem

Stop issuing affected authorizations, isolate the local state, and revoke relevant scopes. Share a minimal synthetic reproduction privately with the maintainer through a channel you already trust. Include the Python version, policy version and observed decision. Omit real credentials, raw databases and private proposals.
