"""QA only: localhost fixture and temporary SQLite database."""
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root),str(root/"tests")]
from app.conversation.server import make_server
from app.conversation.auth import auth_path, initialize
from test_conversation_engine import Fixture

with TemporaryDirectory() as temp:
    initialize(auth_path(Path(temp) / "fixture.sqlite3"), "synthetic browser fixture password")
    if path_file := os.getenv("SORA_QA_DB_PATH_FILE"):
        Path(path_file).write_text(str(Path(temp) / "fixture.sqlite3"))
    with make_server(Path(temp)/"fixture.sqlite3",Fixture(),int(os.getenv("SORA_QA_PORT","8001"))) as server:
        server.serve_forever()
