"""Print aggregate operational metrics from a SORA SQLite file (read-only)."""
import argparse
import json
import sqlite3
from pathlib import Path


def baseline(db):
    db.row_factory = sqlite3.Row
    return [dict(row) for row in db.execute("""
        SELECT m.provider, m.model, count(*) AS model_requests,
            sum(u.success IS NULL) AS unfinished_attempts,
            sum(u.external_calls) AS external_calls, sum(u.success=0) AS failed_requests,
            sum(u.attempt_index>0) AS retries, avg(u.prompt_tokens) AS avg_input_tokens,
            avg(u.completion_tokens) AS avg_output_tokens, avg(u.total_tokens) AS avg_total_tokens,
            count(u.total_tokens) AS total_token_samples, avg(u.thinking_tokens) AS avg_thinking_tokens,
            avg(u.tool_tokens) AS avg_tool_tokens, avg(u.provider_ms) AS avg_provider_ms,
            avg(u.first_ms) AS avg_first_content_ms, avg(u.context_chars) AS avg_context_chars,
            avg(u.context_messages) AS avg_context_messages,
            avg(CASE WHEN u.attempt_index=0 THEN u.app_ms END) AS avg_app_ms,
            avg(CASE WHEN u.attempt_index=0 THEN u.app_ms -
                (SELECT sum(other.provider_ms) FROM model_usage other WHERE other.message=u.message)
            END) AS avg_nonprovider_ms
        FROM model_usage u JOIN messages m ON m.id=u.message
        GROUP BY m.provider, m.model ORDER BY m.provider, m.model
    """)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    with sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='model_usage'").fetchone():
            raise SystemExit("No instrumented requests: this database predates usage measurement.")
        print(json.dumps(baseline(db), indent=2))
