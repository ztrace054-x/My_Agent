"""QA only: localhost fixture and temporary SQLite database."""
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
from test_conversation_engine import Fixture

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
            yield json.dumps({"status": "supported", "passages": [{"citation": "K1", "quote": EVIDENCE}]})
        elif history[-1]["text"] == "Reconnect fixture":
            yield "Reconnect prefix "
            end = time.monotonic() + 2.5
            while time.monotonic() < end:
                control.check()
                time.sleep(.025)
            yield "and tail"
        else:
            yield from super().stream(history, control)


class AlternateProvider(BrowserProvider):
    name = "Fixture alternate"
    model = "fixture-alternate"


with TemporaryDirectory() as temp:
    initialize(auth_path(Path(temp) / "fixture.sqlite3"), "synthetic browser fixture password")
    if path_file := os.getenv("SORA_QA_DB_PATH_FILE"):
        Path(path_file).write_text(str(Path(temp) / "fixture.sqlite3"))
    active = BrowserProvider()
    server = make_server(Path(temp) / "fixture.sqlite3", active,
                         int(os.getenv("SORA_QA_PORT", "8001")),
                         provider_options=(active, AlternateProvider()))
    server.engine.knowledge.ingest_upload("calibration.txt", EVIDENCE.encode(), approve=True, share=True)
    raise SystemExit(serve(server))
