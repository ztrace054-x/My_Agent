"""Run a local review interactively."""
import argparse
import json
import re
import sys
from pathlib import Path
from uuid import uuid4

from langgraph.types import Command

from app.core.config import read_json
from app.providers import MockAssessment
from app.security.audit import ApprovalAudit, AuditError
from app.security.checkpoint import CheckpointAudit
from app.security.scope_policy import ScopePolicyLoader
from app.workflows.review import build_review_graph


def main() -> int:
    try:
        return run()
    except AuditError:
        print(json.dumps({"status": "blocked", "error_category": "audit_integrity_or_storage"}), file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 - CLI boundary must redact arbitrary exception text.
        # Exception text and tracebacks can contain inputs and file paths.
        print(json.dumps({"status": "error", "error_category": "unexpected_error"}), file=sys.stderr)
        return 1


def run() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--audit-db", type=Path, default=Path(".my_agent/approval-audit-v1.sqlite3"))
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--phase07", action="store_true", help="Review offline inventory evidence")
    parser.add_argument("--request-id", help="Optional Phase 07 request ID for audit deduplication")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--verify-audit", action="store_true")
    action.add_argument("--enroll-audit", action="store_true")
    action.add_argument("--backup-audit", type=Path, metavar="NEW_DB")
    action.add_argument("--recover-audit", type=Path, metavar="NEW_DB")
    args = parser.parse_args()

    if args.request_id is not None and (
        not args.phase07 or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", args.request_id)
    ):
        parser.error("--request-id requires --phase07 and a lowercase local identifier")
    if args.phase07 and (args.verify_audit or args.enroll_audit or args.backup_audit or args.recover_audit):
        parser.error("--phase07 is a review mode")
    audit = ApprovalAudit(args.audit_db)
    if args.checkpoint is not None:
        audit = CheckpointAudit(args.audit_db, args.checkpoint)
    if args.enroll_audit or args.backup_audit is not None or args.recover_audit is not None:
        if not isinstance(audit, CheckpointAudit):
            parser.error("This action requires --checkpoint")
        if args.enroll_audit:
            status, records = "enrolled", audit.enroll()
        else:
            destination = args.backup_audit or args.recover_audit
            status = "backed_up" if args.backup_audit is not None else "recovered"
            records = audit.copy_verified(destination)
        print(json.dumps({"status": status, "records": records}))
        return 0
    if args.verify_audit:
        if not args.audit_db.is_file():
            raise AuditError("Audit database missing")
        print(json.dumps({"status": "verified", "records": audit.verify()}))
        return 0
    if args.scope is None or args.input is None:
        parser.error("--scope and --input are required for review")
    try:
        provider = MockAssessment() if args.phase07 else None
        graph = build_review_graph(ScopePolicyLoader.load(args.scope), audit=audit, provider=provider)
        submission = read_json(args.input)
        field = "evidence" if args.phase07 else "observation"
        if not isinstance(submission, dict) or submission.keys() != {"asset_id", field}:
            raise ValueError("Invalid submission")
    except (ValueError, OSError) as error:
        # Only project-owned validation messages may be printed.
        safe_reasons = {
            "Expected a regular JSON file", "JSON input exceeds 64 KiB",
            "Duplicate JSON key", "Malformed UTF-8 JSON", "Nonfinite JSON number",
            "Invalid scope configuration", "Scope allowlist must be a nonempty list",
            "Scope allowlist contains an invalid asset ID", "Invalid submission",
        }
        reason = str(error) if type(error) is ValueError and str(error) in safe_reasons else "Cannot validate local input"
        print(json.dumps({"status": "blocked", "error_category": "invalid_local_input",
                          "reason": reason}), file=sys.stderr)
        return 2

    thread_id = "v7:" + args.request_id if args.request_id is not None else str(uuid4())
    config = {"configurable": {"thread_id": thread_id}}
    result = graph.invoke(submission, config=config)
    if result.get("__interrupt__"):
        audit.verify()
        review = result["__interrupt__"][0].value
        print(json.dumps(review, indent=2, ensure_ascii=True))
        try:
            reviewer = input("Reviewer name: ")
            accepted = input("Approve draft? Type yes to approve: ").strip().lower() == "yes"
        except (EOFError, KeyboardInterrupt):
            print(json.dumps({"status": "cancelled"}), file=sys.stderr)
            return 2
        result = graph.invoke(Command(resume={"reviewer": reviewer, "accepted": accepted}), config=config)

    summary = {"status": result["status"]}
    if "scope_decision" in result:
        summary["scope_decision"] = result["scope_decision"]
    print(json.dumps(summary), file=sys.stderr)
    if result["status"] == "drafted":
        print(result["draft"], end="")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
