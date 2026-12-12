"""Command-line interface for a local approval-diet project."""
import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from . import analytics, audit, digest, issues, pipeline, scopes, wide_ledger
from .approvals import Approvals, Conflict
from .common import read_json
from .paths import local_path
from .policy import DEFAULT_POLICY, load_policy
from .storage import transaction


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def parser() -> Parser:
    cli = Parser(prog="approval-diet", description="Classify, review, and consume local approvals.")
    cli.add_argument("--root", type=Path, default=Path.cwd(), help="project directory (default cwd)")
    cli.add_argument("--dry-run", action="store_true", help="preview the result and roll back changes")
    commands = cli.add_subparsers(dest="command", required=True)

    def command(name: str, help_text: str, *, group=commands) -> argparse.ArgumentParser:
        item = group.add_parser(name, help=help_text)
        item.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS,
                          help="preview the result and roll back changes")
        return item

    command("init", "initialize or verify project policy and state")
    policies = commands.add_parser("policy", help="inspect project policy").add_subparsers(
        dest="operation", required=True)
    validation = command("validate", "validate the current or specified policy", group=policies)
    validation.add_argument("file", nargs="?", type=Path)

    for name, help_text in (("classify", "evaluate an action without requesting it"),
                            ("request", "submit an immutable action proposal")):
        item = command(name, help_text)
        item.add_argument("file", type=Path, metavar="ACTION.json")
        item.add_argument("--scope", metavar="SCOPE_ID", help="consider this existing grant")
    report = command("digest", "snapshot pending proposals for human review")
    report.add_argument("--format", choices=("markdown", "json"), default="markdown")
    report.add_argument("--snapshot", metavar="SNAPSHOT_ID", help="display a saved review")
    approve = command("approve", "approve selected requests or a digest snapshot")
    approve.add_argument("ids", nargs="*", metavar="REQUEST_ID")
    approve.add_argument("--batch", metavar="BATCH_ID")
    for name in ("reject", "defer"):
        command(name, f"{name} selected requests").add_argument(
            "ids", nargs="+", metavar="REQUEST_ID")

    grants = commands.add_parser("scope", help="manage authorization grants").add_subparsers(
        dest="operation", required=True)
    command("grant", "add a time-limited scope", group=grants).add_argument(
        "file", type=Path, metavar="SCOPE.json")
    command("list", "list grants and usage", group=grants)
    command("revoke", "revoke a grant immediately", group=grants).add_argument("scope_id")
    command("queue", "list local tasks or import issue fixtures").add_argument(
        "files", type=Path, nargs="*", metavar="ISSUE.json")
    pipe = commands.add_parser("pipeline", help="generic content publishing pipeline").add_subparsers(
        dest="operation", required=True)
    plan = command("plan", "pick the next postable item per channel", group=pipe)
    plan.add_argument("config", type=Path, metavar="CONFIG.json")
    plan.add_argument("items", type=Path, metavar="ITEMS.json")
    plan.add_argument("--ledger", type=Path, help="metrics ledger CSV")
    proposal = command("proposal", "build a publish proposal for one item", group=pipe)
    proposal.add_argument("config", type=Path, metavar="CONFIG.json")
    proposal.add_argument("item", type=Path, metavar="ITEM.json")
    proposal.add_argument("--channel", required=True)
    proposal.add_argument("--task-id", required=True)
    proposal.add_argument("--action-id", required=True)
    metrics = command("metrics", "summarize a metrics ledger CSV", group=pipe)
    metrics.add_argument("ledger", type=Path, metavar="LEDGER.csv")
    analyze = command("analyze", "analyze likes/views and rank next topics", group=pipe)
    analyze.add_argument("ledger", type=Path, metavar="LEDGER.csv")
    analyze.add_argument("--candidates", type=Path, metavar="CANDIDATES.json",
                         help="candidate topics to rank against history")
    analyze.add_argument("--recent", type=int, default=5,
                         help="recent posts penalized for topic repeats")
    analyze.add_argument("--format", choices=("json", "markdown"), default="json")
    snapshot = command("snapshot", "append captured-at metrics snapshots to a ledger", group=pipe)
    snapshot.add_argument("ledger", type=Path, metavar="LEDGER.csv")
    snapshot.add_argument("snapshot", type=Path, metavar="SNAPSHOT.json")
    convert = command("convert-wide", "convert a wide one-row-per-post ledger "
                      "to the pipeline ledger format", group=pipe)
    convert.add_argument("source", type=Path, metavar="WIDE.csv")
    convert.add_argument("destination", type=Path, metavar="LEDGER.csv")
    convert.add_argument("--overwrite", action="store_true",
                         help="replace the destination if it exists")
    command("audit", "show structured audit events")
    command("stats", "show aggregate approval statistics")
    command("status", "inspect a request before consumption").add_argument("request_id")
    command("show", "review the immutable proposal and its decision").add_argument("request_id")
    consume = command("consume", "claim one authorization for an exact proposal")
    consume.add_argument("request_id")
    consume.add_argument("file", type=Path, metavar="ACTION.json")
    return cli


def initialize(root: Path) -> dict:
    root.mkdir(mode=0o700, exist_ok=True, parents=True)
    policy_path = local_path(root, "approval-diet.json")
    with transaction(root, initialize=True) as conn:
        initialized = conn.execute("SELECT 1 FROM audit WHERE event_type='initialized' LIMIT 1").fetchone()
        if not policy_path.exists():
            if initialized:
                raise Conflict("project policy is missing, restore the operator's policy file")
            with policy_path.open("x", encoding="utf-8") as stream:
                json.dump(DEFAULT_POLICY, stream, indent=2)
                stream.write("\n")
        policy = load_policy(policy_path)
        for name in policy["workspaces"]:
            local_path(root, name).mkdir(mode=0o700, parents=True, exist_ok=True)
        if not initialized:
            audit.record(conn, "initialized", "ready")
    return {"initialized": True, "policy": "approval-diet.json", "workspaces": policy["workspaces"]}


def review(args: argparse.Namespace, engine: Approvals) -> dict:
    ids = list(dict.fromkeys(args.ids))
    if args.command == "approve":
        if bool(ids) == bool(args.batch):
            raise ValueError("approve requires REQUEST_ID(s) or --batch BATCH_ID")
        if args.batch:
            return engine.approve_batch(args.batch)
        if len(ids) > 1 and any(engine.status(rid)["level"] != "batch" for rid in ids):
            raise Conflict("approve an ask request individually using its request ID")
    outcome = {"approve": "approved", "reject": "rejected", "defer": "deferred"}[args.command]
    results = [engine.decide(rid, outcome) for rid in ids]
    return results[0] if len(results) == 1 else {"requests": results}


def manage_scope(args: argparse.Namespace, conn: sqlite3.Connection, root: Path) -> Any:
    if args.operation == "grant":
        result = scopes.grant(conn, read_json(args.file), project_policy(root), root)
        audit.record(conn, "scope_granted", "granted", scope_id=result["id"])
    elif args.operation == "revoke":
        before = conn.total_changes
        result = scopes.revoke(conn, args.scope_id)
        if conn.total_changes > before:
            audit.record(conn, "scope_revoked", "revoked", scope_id=result["id"])
    else:
        result = scopes.list_scopes(conn)
    return result


def project_policy(root: Path) -> dict:
    path = local_path(root, "approval-diet.json")
    if not path.is_file():
        raise ValueError("project policy missing, run init in the intended project directory")
    return load_policy(path)


def run_pipeline(args: argparse.Namespace) -> Any:
    if args.operation == "metrics":
        return pipeline.metrics_summary(pipeline.read_ledger(args.ledger))
    if args.operation == "convert-wide":
        return wide_ledger.convert_file(args.source, args.destination,
                                        overwrite=args.overwrite)
    if args.operation == "snapshot":
        return pipeline.ingest_snapshots(
            args.ledger, read_json(args.snapshot), dry_run=args.dry_run)
    if args.operation == "analyze":
        candidates = None
        if args.candidates:
            raw = read_json(args.candidates)
            candidates = raw.get("candidates") if isinstance(raw, dict) else raw
        return analytics.analyze(pipeline.read_ledger(args.ledger),
                                 candidates=candidates, recent=args.recent)
    config = pipeline.validate_config(read_json(args.config))
    if args.operation == "plan":
        raw = read_json(args.items)
        items = raw.get("items")
        if not isinstance(items, list):
            raise ValueError("items file must contain an items list")
        ledger = pipeline.read_ledger(args.ledger) if args.ledger else []
        return pipeline.plan(config, items, ledger)
    channel = next((c for c in config["channels"] if c["name"] == args.channel), None)
    if channel is None:
        raise ValueError(f"unknown channel: {args.channel}")
    return pipeline.publish_proposal(channel, read_json(args.item),
                                     task_id=args.task_id, action_id=args.action_id)


def dispatch(args: argparse.Namespace) -> Any:
    root = args.root.resolve()
    name = args.command
    if name == "init":
        if args.dry_run:
            raise ValueError("init creates the project directory and does not support --dry-run")
        return initialize(root)
    if name == "policy":
        policy = load_policy(args.file) if args.file else project_policy(root)
        return {"valid": True, "version": policy["version"], "rule_count": len(policy["rules"])}
    if name == "pipeline":
        return run_pipeline(args)
    with transaction(root, dry_run=args.dry_run) as conn:
        if name == "scope":
            return manage_scope(args, conn, root)
        if name == "audit":
            return audit.events(conn)
        if name == "stats":
            return audit.stats(conn)
        # Reload after acquiring the write lock to avoid using a policy cached while waiting.
        policy = project_policy(root)
        engine = Approvals(conn, policy, root)
        if name in ("classify", "request"):
            act = read_json(args.file)
            if name == "classify":
                return engine.evaluate(act, args.scope)
            return engine.request(act, args.scope)
        if name in ("approve", "defer", "reject"):
            return review(args, engine)
        if name == "consume":
            return engine.consume(args.request_id, read_json(args.file))
        if name == "status":
            return engine.status(args.request_id)
        if name == "show":
            return engine.show(args.request_id)
        if name == "digest":
            return engine.digest(args.snapshot)
        if name == "queue":
            if not args.files:
                return issues.queue(conn)
            results = []
            for path in args.files:
                result = issues.triage(conn, read_json(path), policy["wip_limit"])
                reasons = ["wip_limit"] if result["wip_violation"] else ["issue_metadata"]
                audit.record(conn, "task_triaged", result["status"], task_id=result["task_id"],
                             evaluation={"level": result["level"], "reasons": reasons})
                results.append(result)
            return results
    raise ValueError("unknown command, see --help")


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
        result = dispatch(args)
        if args.dry_run:
            result = {"dry_run": True, "preview": result}
        elif args.command == "digest" and args.format == "markdown":
            print(digest.markdown(result), end="")
            return 0
        elif args.command == "pipeline" and getattr(args, "operation", "") == "analyze" \
                and args.format == "markdown":
            print(analytics.markdown(result), end="")
            return 0
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0
    except Conflict as exc:
        code, error = 3, str(exc)
    except ValueError as exc:
        code, error = 2, str(exc)
    except (OSError, sqlite3.Error) as exc:
        code, error = 1, str(exc)
    print(json.dumps({"error": error, "exit_code": code}), file=sys.stderr)
    return code
