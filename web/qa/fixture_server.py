"""QA only: localhost fixture and temporary SQLite database."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root),str(root/"tests")]
from app.conversation.server import make_server
from test_conversation_engine import Fixture

with TemporaryDirectory() as temp:
    with make_server(Path(temp)/"fixture.sqlite3",Fixture()) as server:
        server.serve_forever()
