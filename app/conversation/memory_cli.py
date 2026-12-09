"""Private local memory management: python -m app.conversation.memory_cli --help."""
import argparse
from contextlib import contextmanager
import getpass
import json
import os
from pathlib import Path
import sqlite3
import stat

from .memory import CATEGORIES, PLAN_PRIORITIES, PLAN_STATES, Memory, SCHEMA, initialize_memory


def local_db(path, schema, *, after_schema=None):
    path=path.expanduser()
    info=path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077
            or path.parent.stat().st_uid!=os.getuid() or path.parent.stat().st_mode & 0o022):
        raise ValueError("Expected an owner-only regular database in an owner-controlled directory")

    @contextmanager
    def tx(write=True):
        db=sqlite3.connect(path.resolve().as_uri()+"?mode=rw",uri=True,timeout=5)
        db.row_factory=sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        finally:
            db.close()

    with tx() as db:
        if db.execute("PRAGMA user_version").fetchone()[0]!=1 or not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chats'").fetchone():
            raise ValueError("Expected an existing SORA database")
        for statement in schema:
            db.execute(statement)
        if after_schema is not None:
            after_schema(db)
    return tx


def local_memory(path):
    return Memory(local_db(path, SCHEMA, after_schema=initialize_memory))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",type=Path,default=Path(os.getenv("MY_AGENT_DB",Path.home()/".local/share/my-agent/conversations.sqlite3")))
    sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("list")
    sub.add_parser("view").add_argument("id")
    history = sub.add_parser("history")
    history.add_argument("id")
    history.add_argument("--limit", type=int, default=30, choices=range(1, 31))
    search=sub.add_parser("search")
    search.add_argument("query")
    search.add_argument("--project",default="")
    search.add_argument("--category",choices=sorted(CATEGORIES))
    search.add_argument("--limit",type=int,default=10,choices=range(1,31))
    def new_record(action):
        command = sub.add_parser(action)
        command.add_argument("category", choices=sorted(CATEGORIES))
        command.add_argument("topic")
        command.add_argument("--project", default="")
        return command

    def revision(action):
        command = sub.add_parser(action)
        command.add_argument("id")
        command.add_argument("--version", type=int, required=True)
        return command

    for cmd in (new_record("create"), revision("update"),
                new_record("feedback"), revision("feedback-update")):
        cmd.add_argument("--confirm",action="store_true",required=True)
        cmd.add_argument("--share-with-model",action="store_true",help="Permit relevant content to reach the configured model")
        expiry = cmd.add_mutually_exclusive_group()
        expiry.add_argument("--expires", help="ISO timestamp including timezone")
        expiry.add_argument("--clear-expiry", action="store_true",
                            help="Remove any previous expiry instead of preserving it")
        cmd.add_argument("--plan-state", choices=PLAN_STATES)
        cmd.add_argument("--priority", choices=PLAN_PRIORITIES)
        due = cmd.add_mutually_exclusive_group()
        due.add_argument("--due", help="ISO deadline including timezone")
        due.add_argument("--clear-due", action="store_true", help="Remove the previous deadline")
        origin = cmd.add_mutually_exclusive_group()
        origin.add_argument("--inferred", dest="inferred", action="store_true", default=None,
                            help="Keep an owner-reviewed hypothesis private and personal")
        origin.add_argument("--explicit", dest="inferred", action="store_false",
                            help="Mark the content as explicitly stated by the owner")
    delete=sub.add_parser("delete")
    delete.add_argument("--id")
    delete.add_argument("--project")
    delete.add_argument("--category",choices=sorted(CATEGORIES))
    delete.add_argument("--confirm",action="store_true",required=True)
    a=parser.parse_args()
    memory=local_memory(a.db)
    if a.action=="list":
        result=memory.list()
    elif a.action=="view":
        result=memory.view(a.id)
    elif a.action=="history":
        result=memory.history(a.id,a.limit)
    elif a.action=="search":
        result=memory.search(a.query,a.project,a.limit,category=a.category)
    elif a.action=="delete":
        result=memory.delete(confirmed=a.confirm,ident=a.id,category=a.category,project=a.project)
    else:
        fields=memory.view(a.id) if a.action in {"update", "feedback-update"} else vars(a)
        expiration = ({"expires": a.expires} if a.expires is not None else
                      {"expires": None} if a.clear_expiry else {})
        planning = {key: value for key, value in (("state", a.plan_state), ("priority", a.priority),
                                                  ("due", a.due)) if value is not None}
        if a.clear_due:
            planning["due"] = None
        result=memory.save(fields["category"],fields["project"],fields["topic"],
            getpass.getpass("Confirmed memory content (hidden): "),confirmed=a.confirm,
            share=a.share_with_model,ident=getattr(a,"id",None),version=getattr(a,"version",None),
            feedback=a.action in {"feedback", "feedback-update"}, inferred=a.inferred, planning=planning or None, **expiration)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    try:
        main()
    except (ValueError,OSError,sqlite3.Error) as exc:
        raise SystemExit(str(exc)) from None
