"""Read-only telemetry comparison for one explicitly selected database."""
import argparse
import json
import math
import sqlite3
from collections import defaultdict
from pathlib import Path
from statistics import median


def distribution(values):
    values = sorted(v for v in values if v is not None)
    return {"samples": len(values), "median": median(values) if len(values) >= 10 else None,
            "p95": values[math.ceil(.95 * len(values))-1] if len(values) >= 20 else None}


def report(db):
    db.row_factory = sqlite3.Row
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='model_usage'").fetchone():
        return {"coverage": "No instrumented attempts in this database"}
    fields = {row[1] for row in db.execute("PRAGMA table_info(model_usage)")}
    category = "u.task_category" if "task_category" in fields else "NULL"
    groups = defaultdict(list)
    for row in db.execute(f"""SELECT m.provider,m.model,m.error,{category} AS category,
        u.* FROM model_usage u JOIN messages m ON m.id=u.message"""):
        groups[row["provider"],row["model"]].append(row)
    results = []
    for (provider,model), rows in groups.items():
        measured = [r for r in rows if r["success"] == 1]
        buckets = defaultdict(list)
        tools = defaultdict(int)
        for row in rows:
            tools[row["category"] or "unclassified"] += row["external_calls"]
        for row in measured:
            size = row["context_chars"]
            buckets["unknown" if size is None else "under 4k chars" if size < 4000 else "4k–16k chars" if size < 16000 else "16k+ chars"].append(row)
        finalized = sum(r["success"] is not None for r in rows)
        results.append(dict(provider=provider, model=model, attempts=len(rows),
            successful_streams=len(measured), unfinished=len(rows)-finalized,
            auth_failures=sum(r["success"]==0 and r["error"]=="provider_auth" for r in rows),
            failure_rate=sum(r["success"]==0 for r in rows)/finalized if finalized else None,
            retry_rate=sum(r["attempt_index"]>0 for r in rows)/len(rows),
            attempts_per_dispatched_turn=len(rows)/len({r["message"] for r in rows}),
            external_calls_by_category=dict(tools),
            by_context={key:{field:distribution(r[field] for r in sample)
                        for field in ("prompt_tokens","completion_tokens","provider_ms","app_ms")}
                        for key,sample in buckets.items()}))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    with sqlite3.connect(args.database.resolve().as_uri()+"?mode=ro",uri=True) as db:
        print(json.dumps(report(db), indent=2))
