"""Disposable UI QA server on port 8002; never uses the owner database or credentials."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root), str(root / "tests")]
from app.conversation.server import make_server
from test_conversation_engine import Fixture
with TemporaryDirectory(prefix="sora-phase1-") as temp:
    server = make_server(Path(temp) / "qa.sqlite3", Fixture(), 8002)
    try:
        server.serve_forever()
    finally:
        server.engine.shutdown()
        server.server_close()
        server.db_lock.close()
