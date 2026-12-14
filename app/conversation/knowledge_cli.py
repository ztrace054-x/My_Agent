"""Manage the single owner's knowledge base from a private terminal."""
import argparse
import json
import os
import sqlite3
from pathlib import Path

from . import knowledge_packs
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
    commands.add_parser("packs", help="List the bundled packs and their review status")
    sync = commands.add_parser("sync-packs", help="Preview selected additions and replacements as local only")
    sync.add_argument("ids", nargs="+")
    sync.add_argument("--approve", action="store_true")
    sync.add_argument("--snapshot")
    pack = commands.add_parser("ingest-pack", help="Import one reviewed bundled pack")
    pack.add_argument("id")
    pack.add_argument("--approve", action="store_true", required=True)
    pack.add_argument("--share-with-model", action="store_true")
    pack.add_argument("--replace", action="store_true")
    retire = commands.add_parser("retire-pack", help="Retain a pack's records but remove it from retrieval")
    retire.add_argument("id", help="Indexed document ID from list")
    retire.add_argument("--snapshot", required=True, help="Current retirement_snapshot from list")
    retire.add_argument("--approve", action="store_true", required=True)
    delete = commands.add_parser("delete")
    delete.add_argument("id")
    delete.add_argument("--approve", action="store_true", required=True)
    search = commands.add_parser("search")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=4)
    search.add_argument("--document")
    args = parser.parse_args()
    try:
        if args.command == "packs":
            print(json.dumps(list(knowledge_packs.catalog().values()), ensure_ascii=False, indent=2))
            return
        kb = Knowledge(local_db(args.db, SCHEMA))
        if args.command == "sync-packs":
            result = kb.sync_packs(args.ids, approve=args.approve, snapshot=args.snapshot)
            if result.get("failed"):
                print(json.dumps(result, indent=2))
                raise SystemExit(1)
        elif args.command == "ingest":
            result = kb.ingest(args.path, approve=args.approve, share=args.share_with_model,
                               replace=args.replace, url=args.url, version=args.version)
        elif args.command == "ingest-pack":
            result = kb.ingest_pack(args.id, approve=args.approve, share=args.share_with_model,
                                    replace=args.replace)
        elif args.command == "retire-pack":
            result = kb.retire_pack(args.id, approve=args.approve, expected_snapshot=args.snapshot)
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
