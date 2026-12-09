"""QA only: localhost fixture and temporary SQLite database."""
from hashlib import sha256
import json
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root),str(root/"tests")]
from app.conversation.server import make_server, serve
from app.conversation.auth import auth_path, initialize
from app.conversation.skill_execution import Approval, Journal, plan_task
from app.conversation.skills import Registry
from app.conversation.workspace_tools import READ_PERMISSION
from test_conversation_engine import Fixture

OPERATION = "cc4601a9-3658-4ca3-9e5f-96aae36e7500"
EVIDENCE = "The fixture documents a synthetic calibration interval."


class BrowserProvider(Fixture):
    timeout = 5

    def stream(self, history, control):
        if control.category == "deep research":
            if control.max_output_tokens == 256:
                yield '["calibration interval"]'
            else:
                yield json.dumps({"sections": [{"step": 1, "status": "supported", "passages": [
                    {"citation": "K1", "quote": EVIDENCE}
                ]}]})
        elif control.knowledge not in ("", "[]"):
            first = json.loads(control.knowledge)[0]
            quote = first["body"].splitlines()[0] if first["name"] == "Approved local inspection" else EVIDENCE
            yield json.dumps({"status": "supported", "passages": [{"citation": "K1", "quote": quote}]})
        elif history[-1]["text"] == "Reconnect fixture":
            yield "Reconnect prefix "
            end = time.monotonic() + 2.5
            while time.monotonic() < end:
                control.check()
                time.sleep(.025)
            yield "and tail"
        elif history[-1]["text"] == "Edited voice draft":
            yield "<speak>" + "Long fixture reply. " * 22 + "</speak>"
        else:
            yield from super().stream(history, control)


class AlternateProvider(BrowserProvider):
    name = "Fixture alternate"
    model = "fixture-alternate"


with TemporaryDirectory() as temp:
    os.environ["SORA_RESEARCH_WEB"] = "0"
    initialize(auth_path(Path(temp) / "fixture.sqlite3"), "synthetic browser fixture password")
    if path_file := os.getenv("SORA_QA_DB_PATH_FILE"):
        Path(path_file).write_text(str(Path(temp) / "fixture.sqlite3"))
    active = BrowserProvider()
    server = make_server(Path(temp) / "fixture.sqlite3", active,
                         int(os.getenv("SORA_QA_PORT", "8001")),
                         provider_options=(active, AlternateProvider()))
    server.engine.knowledge.ingest_upload("calibration.txt", EVIDENCE.encode(), approve=True, share=True)
    server.engine.skill_journal = Journal(Path(temp) / "skills")
    conversation = server.engine.store.create()["id"]
    server.engine.store.rename(conversation, "Locally granted inspection")
    workspace = Path(temp) / "artifacts"
    workspace.mkdir(mode=0o700)
    source = workspace / "example.py"
    source.write_text("assert True\n")
    source.chmod(0o600)
    plan = plan_task(Registry(), "secure code review", workspace, source.name, OPERATION,
                     artifact_sha256=sha256(source.read_bytes()).hexdigest())
    approval = Approval(plan, plan.digest(), frozenset({READ_PERMISSION}), True)
    server.engine.skill_journal.grant(plan, approval, conversation)
    raise SystemExit(serve(server))
