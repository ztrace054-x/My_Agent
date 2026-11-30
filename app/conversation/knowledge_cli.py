"""Manage the single owner's knowledge base from a private terminal."""
import argparse
import json
import os
import sqlite3
from pathlib import Path

from .knowledge import Knowledge, SCHEMA
from .memory_cli import local_db


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(os.getenv("MY_AGENT_DB", Path.home()/".local/share/my-agent/conversations.sqlite3")))
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("ingest")
    add.add_argument("path", type=Path)
    add.add_argument("--approve", action="store_true", required=True)
    add.add_argument("--share-with-model", action="store_true")
    add.add_argument("--replace", action="store_true")
    add.add_argument("--url")
    add.add_argument("--version")
    commands.add_parser("list")
    delete = commands.add_parser("delete")
    delete.add_argument("id")
    delete.add_argument("--approve", action="store_true", required=True)
    search = commands.add_parser("search")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=4)
    search.add_argument("--document")
    args = parser.parse_args()
    try:
        kb = Knowledge(local_db(args.db, SCHEMA))
        if args.command == "ingest":
            result = kb.ingest(args.path, approve=args.approve, share=args.share_with_model,
                               replace=args.replace, url=args.url, version=args.version)
        elif args.command == "delete":
            result = kb.delete(args.id, approve=args.approve)
        elif args.command == "search":
            result = kb.search(args.query, args.limit, document=args.document)
        else:
            result = kb.list()
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise SystemExit(f"Knowledge operation failed ({type(exc).__name__}). Check source, approval and database.") from None
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
