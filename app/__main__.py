"""Run a local review interactively."""
import argparse
import json
import sys
from pathlib import Path
from uuid import uuid4

from langgraph.types import Command

from app.core.config import read_json
from app.security.scope_policy import ScopePolicyLoader
from app.workflows.review import build_review_graph


def main() -> int:
    try:
        return run()
    except Exception:
        # Exception text and tracebacks can contain inputs and file paths.
        print(json.dumps({"status": "error", "error_category": "unexpected_error"}), file=sys.stderr)
        return 1


def run() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", type=Path, required=True)
    parser.add_argument("--input", type=Path, required=True)
    args = parser.parse_args()

    try:
        graph = build_review_graph(ScopePolicyLoader.load(args.scope))
        submission = read_json(args.input)
        if not isinstance(submission, dict) or submission.keys() != {"asset_id", "observation"}:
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

    config = {"configurable": {"thread_id": str(uuid4())}}
    result = graph.invoke(submission, config=config)
    if result.get("__interrupt__"):
        review = result["__interrupt__"][0].value
        print(json.dumps(review, indent=2, ensure_ascii=True))
        try:
            reviewer = input("Reviewer name: ")
            accepted = input("Approve draft? Type yes to approve: ").strip().lower() == "yes"
        except (EOFError, KeyboardInterrupt):
            print(json.dumps({"status": "cancelled"}), file=sys.stderr)
            return 2
        result = graph.invoke(Command(resume={"reviewer": reviewer, "accepted": accepted}), config=config)

    status = {"status": result["status"]}
    if "scope_decision" in result:
        status["scope_decision"] = result["scope_decision"]
    print(json.dumps(status), file=sys.stderr)
    if result["status"] == "drafted":
        print(result["draft"], end="")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
