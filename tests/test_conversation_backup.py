import hashlib
import http.client
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from time import perf_counter

import pytest

from app.conversation import backup
from app.conversation.auth import OwnerAuth, auth_path, initialize
from app.conversation.knowledge import Knowledge
from app.conversation.memory import Memory
from app.conversation.server import make_server
from app.conversation.security_workspaces import Workspaces
from app.conversation.store import Store
from app.conversation.usage import Attempt

PASSWORD = "synthetic recovery fixture only"


def seed(root, count=1, *, workspace=False):
    root.mkdir(mode=0o700)
    path = root / backup.CHAT
    store = Store(path)
    path.chmod(0o600)
    if workspace:
        workspaces = Workspaces(store)
        project = workspaces.create({"kind": "pentest", "name": "Restore fixture"})["id"]
        workspaces.add(project, "target", {"host": "example.org"})
    for i in range(count):
        cid = store.create()["id"]
        mid, _ = store.reserve(cid, f"fixture-{i}", f"Synthetic question {i}", "fixture", "mock")
        store.append(mid, "Synthetic completed answer")
        store.finish(mid, "completed")
        attempt = Attempt(context_messages=1, context_chars=20)
        store.begin_attempt(mid, attempt, 0)
    memory = Memory(store.tx)
    memory.save("project", "fixture", "fixture", "Synthetic durable preference", confirmed=True)
    knowledge_file = root / "fixture.md"
    knowledge_file.write_text("# Synthetic evidence\nSynthetic recovery evidence.")
    Knowledge(store.tx).ingest(knowledge_file, approve=True, share=True)
    active_cid = store.create()["id"]
    active_mid, _ = store.reserve(active_cid, "in-flight", "Synthetic interrupted question", "fixture", "mock")
    store.append(active_mid, "Synthetic partial answer")
    initialize(auth_path(path), PASSWORD)
    token = OwnerAuth(auth_path(path)).login(PASSWORD)
    return path, cid, active_cid, token


@pytest.fixture
def pair(tmp_path):
    return seed(tmp_path / "source")


@pytest.fixture
def archive(tmp_path, pair):
    dest = tmp_path / "archive"
    backup.create(pair[0], dest)
    return dest


@pytest.mark.parametrize("legacy_workspaces", [False, True])
def test_backup_restore_preserves_data_and_requires_fresh_login(tmp_path, legacy_workspaces):
    source, completed, active, token = seed(tmp_path / "source", workspace=not legacy_workspaces)
    with sqlite3.connect(auth_path(source)) as db:
        db.execute("INSERT INTO sessions VALUES (?,0)", (bytes(32),))
    if legacy_workspaces:
        with closing(sqlite3.connect(source)) as db, db:
            db.execute("DROP TABLE agent_tasks")
            db.execute("DROP TABLE security_records")
            db.execute("DROP TABLE security_projects")
    original = {item: item.read_bytes() for item in (source, auth_path(source))}
    archive, restored = (tmp_path / name for name in ("archive", "restored"))
    metadata = backup.create(source, archive)
    assert backup.verify(archive) == metadata
    assert metadata["databases"][backup.AUTH]["rows"]["sessions"] == 2
    assert all(item.stat().st_mode & 0o777 == 0o600 for item in archive.iterdir())
    assert archive.stat().st_mode & 0o777 == 0o700
    result = backup.restore(archive, restored)
    assert result["revoked_sessions"] == 2
    path = Path(result["conversation_database"])
    store = Store(path)
    workspaces = Workspaces(store)
    if legacy_workspaces:
        assert workspaces.projects() == []
    else:
        project, = workspaces.projects()
        target, = workspaces.history(project["id"], kind="target")
        assert (project["name"], target["data"]["host"]) == ("Restore fixture", "example.org")
    assert store.chat(completed)["messages"][-1]["text"] == "Synthetic completed answer"
    assert store.chat(completed)["messages"][-1]["state"] == "completed"
    interrupted = store.chat(active)["messages"][-1]
    assert (interrupted["state"], interrupted["error"], interrupted["text"]) == (
        "interrupted", "server_restart", "Synthetic partial answer")
    assert "Synthetic durable preference" in str(Memory(store.tx).list())
    assert "Synthetic recovery evidence" in str(Knowledge(store.tx).search("recovery"))
    with store.tx(False) as db:
        assert db.execute("SELECT count(*) FROM model_usage").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM events WHERE event='interrupted'").fetchone()[0] == 1
    auth = OwnerAuth(auth_path(path))
    with auth.connect() as db:
        assert db.execute("SELECT count(*) FROM sessions").fetchone() == (0,)
        owner = db.execute("SELECT salt,verifier FROM owner").fetchone()
    with closing(sqlite3.connect(auth_path(source))) as db:
        assert db.execute("SELECT salt,verifier FROM owner").fetchone() == owner
    assert not auth.valid(token)
    assert auth.valid(auth.login(PASSWORD))
    assert all(item.read_bytes() == contents for item, contents in original.items())


@pytest.mark.parametrize("damage", ["missing-chat", "missing-manifest", "checksum", "corrupt", "manifest",
                                    "permissions", "auth-owner", "version", "extra", "foreign-key", "changed-data"])
def test_verification_fails_closed(archive, damage):
    chat, auth, manifest = (archive / name for name in (backup.CHAT, backup.AUTH, backup.MANIFEST))
    if damage == "missing-chat":
        chat.unlink()
    elif damage == "missing-manifest":
        manifest.unlink()
    elif damage == "checksum":
        data = json.loads(manifest.read_text())
        data["databases"][backup.CHAT]["sha256"] = "0" * 64
        manifest.write_text(json.dumps(data))
    elif damage == "corrupt":
        chat.write_bytes(b"not a database")
        data = json.loads(manifest.read_text())
        data["databases"][backup.CHAT]["sha256"] = hashlib.sha256(chat.read_bytes()).hexdigest()
        manifest.write_text(json.dumps(data))
    elif damage == "manifest":
        manifest.write_text('{"format": 77}')
    elif damage == "permissions":
        auth.chmod(0o644)
    elif damage == "auth-owner":
        with sqlite3.connect(auth) as db:
            db.execute("DELETE FROM owner")
    elif damage == "version":
        with sqlite3.connect(chat) as db:
            db.execute("PRAGMA user_version=9")
    elif damage == "foreign-key":
        with sqlite3.connect(chat) as db:
            db.execute("INSERT INTO knowledge_chunks(document,ordinal,body) VALUES ('missing',0,'Synthetic orphan')")
    elif damage == "changed-data":
        with sqlite3.connect(chat) as db:
            db.execute("UPDATE chats SET title='Synthetic changed title'")
    else:
        (archive / "orphan.sqlite3-wal").touch()
    with pytest.raises((ValueError, sqlite3.Error)):
        backup.verify(archive)


@pytest.mark.parametrize("tail", [b"", b" ", b" invalid trailing data"])
def test_manifest_size_limit_applies_to_verify_and_restore(archive, tmp_path, tail):
    manifest = archive / backup.MANIFEST
    original = manifest.read_bytes()
    # The first 16 KiB is a complete JSON document with legal trailing whitespace.
    boundary = original.ljust(16 * 1024, b" ")
    manifest.write_bytes(boundary + tail)
    destination = tmp_path / "restored"
    if not tail:
        assert backup.verify(archive) == json.loads(original)
        assert backup.restore(archive, destination)["rows"]
    else:
        with pytest.raises(backup.RecoveryError, match="Backup manifest exceeds"):
            backup.verify(archive)
        with pytest.raises(backup.RecoveryError, match="Backup manifest exceeds"):
            backup.restore(archive, destination)
        assert not destination.exists()
        assert not list(tmp_path.glob(backup.STAGING + "*"))
        assert manifest.read_bytes() == boundary + tail


def test_publication_refuses_overwrite_and_rejects_staging_or_symlinks(tmp_path, pair):
    first, second = (tmp_path / name for name in ("first", "second"))
    backup.create(pair[0], first)
    before = (first / backup.MANIFEST).read_bytes()
    with pytest.raises(FileExistsError):
        backup.create(pair[0], first)
    backup.create(pair[0], second)
    assert (first / backup.MANIFEST).read_bytes() == before
    pending = tmp_path / (backup.STAGING + "fixture")
    second.rename(pending)
    with pytest.raises(ValueError, match="Staging"):
        backup.verify(pending)
    link = tmp_path / "link"
    link.symlink_to(first)
    with pytest.raises(ValueError, match="Symlink"):
        backup.verify(link)
    repository = tmp_path / "repository"
    repository.mkdir(mode=0o700)
    (repository / ".git").mkdir()
    with pytest.raises(ValueError, match="outside Git"):
        backup.create(pair[0], repository / "archive")
    with pytest.raises(ValueError, match="traversal"):
        backup.restore(first, tmp_path / ".." / "restore")


def test_failed_restore_leaves_source_and_backup_intact(tmp_path, pair, archive, monkeypatch):
    destination = tmp_path / "restored"
    originals = {file: file.read_bytes() for file in (
        pair[0], auth_path(pair[0]), *(archive / name for name in (backup.CHAT, backup.AUTH, backup.MANIFEST)))}
    def fail(_auth):
        raise OSError("simulated session revocation failure")
    monkeypatch.setattr(OwnerAuth, "revoke", fail)
    with pytest.raises(OSError):
        backup.restore(archive, destination)
    assert not destination.exists()
    assert not list(tmp_path.glob(backup.STAGING + "*"))
    assert all(file.read_bytes() == data for file, data in originals.items())


def test_wal_snapshot_and_refusal_while_writer_is_active(tmp_path, pair):
    source = pair[0]
    with closing(sqlite3.connect(source)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("INSERT INTO chats VALUES ('wal-fixture','Synthetic WAL row','fixture')")
        writer.commit()
        for suffix in ("-wal", "-shm"):
            Path(str(source) + suffix).chmod(0o600)
        writer.execute("BEGIN IMMEDIATE")
        with pytest.raises(ValueError, match="busy"):
            backup.create(source, tmp_path / "busy")
        writer.rollback()
        wal_path = Path(str(source) + "-wal")
        before = source.read_bytes(), wal_path.read_bytes()
        archive = tmp_path / "wal-copy"
        backup.create(source, archive)
        assert (source.read_bytes(), wal_path.read_bytes()) == before
        restored = tmp_path / "restored"
        backup.restore(archive, restored)
        assert Store(restored / backup.CHAT).chat("wal-fixture")["title"] == "Synthetic WAL row"


def test_cli_refuses_running_service(tmp_path, pair):
    source = pair[0]
    server = make_server(source, FixtureProvider(), port=0)
    Path(str(source) + ".lock").chmod(0o600)  # Match the production entry point umask.
    try:
        args = [sys.executable, "-m", "app.conversation.backup", "create",
                "--db", str(source), "--output", str(tmp_path / "archive")]
        assert subprocess.run(args, capture_output=True).returncode != 0
        busy = subprocess.run(args + ["--quiesced"], capture_output=True)
        assert busy.returncode != 0 and b"Source is busy" in busy.stderr
        assert not (tmp_path / "archive").exists()
    finally:
        server.server_close()
        server.db_lock.close()
    subprocess.run(args + ["--quiesced"], check=True, capture_output=True)
    subprocess.run([sys.executable, "-m", "app.conversation.backup", "verify",
                    str(tmp_path / "archive")], check=True, capture_output=True)
    subprocess.run([sys.executable, "-m", "app.conversation.backup", "restore",
                    str(tmp_path / "archive"), "--output", str(tmp_path / "restored")],
                   check=True, capture_output=True)


class FixtureProvider:
    name = "fixture"
    model = "mock"
    configured = True
    demo = True
    timeout = 1

    def stream(self, *_args):
        pytest.fail("Recovery must not invoke any provider")


def test_synthetic_recovery_rehearsal(tmp_path):
    source, _, _, token = seed(tmp_path / "source", count=250)
    archive, restored = (tmp_path / name for name in ("archive", "restored"))
    started = perf_counter()
    metadata = backup.create(source, archive)
    created = perf_counter()
    backup.verify(archive)
    verified = perf_counter()
    # Add completed data on the source after the recovery point.
    store = Store(source)
    post_snapshot = store.create()["id"]
    mid, _ = store.reserve(post_snapshot, "post-snapshot", "Later synthetic turn", "fixture", "mock")
    store.append(mid, "Later synthetic answer")
    store.finish(mid, "completed")
    restore_started = perf_counter()
    result = backup.restore(archive, restored)
    restored_at = perf_counter()
    server = make_server(Path(result["conversation_database"]), FixtureProvider(), port=0)
    assert server.engine.active == {}
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02})
    worker.start()
    try:
        connection = http.client.HTTPConnection(*server.server_address, timeout=5)
        try:
            connection.request("GET", "/api/v1/health")
            assert connection.getresponse().status == 200
        finally:
            connection.close()
        healthy = perf_counter()
        connection = http.client.HTTPConnection(*server.server_address, timeout=5)
        try:
            connection.request("GET", "/api/v1/conversations", headers={"Cookie": "sora_session=" + token})
            assert connection.getresponse().status == 401
        finally:
            connection.close()
        assert result["rows"]["chats"] == 251
        assert all(row["id"] != post_snapshot for row in server.engine.store.list())
        print(json.dumps({
            "backup_seconds": created - started, "verify_seconds": verified - created,
            "restore_seconds": restored_at - restore_started, "restore_to_health_seconds": healthy - restore_started,
            "snapshot_database_bytes": sum(info["bytes"] for info in metadata["databases"].values()),
            "backup_total_bytes": sum(item.stat().st_size for item in archive.iterdir()),
            "retained": result["rows"], "simulated_lost_chats": 1, "simulated_lost_messages": 2,
        }, sort_keys=True))
    finally:
        server.shutdown()
        worker.join()
        server.server_close()
        server.db_lock.close()


def test_restore_legacy_bengali_terms_preserves_source_and_audit(tmp_path, pair):
    source = pair[0]
    store = Store(source)
    memory = Memory(store.tx, embedder=None)
    ident = memory.save("personal", "", "bangla", "বাংলাদেশ চাঁদ", confirmed=True)
    with store.tx() as db:
        before_m = list(db.execute("SELECT * FROM owner_memories"))
        before_audit = list(db.execute("SELECT * FROM memory_audit"))
        db.execute("DROP TABLE memory_term_index")
        db.execute("DELETE FROM memory_terms WHERE memory=?", (ident,))
        db.executemany("INSERT INTO memory_terms VALUES(?,?)",
                       ((term, ident) for term in ("ব", "ল", "দ", "শ", "bangla")))
    archive, restored = (tmp_path / name for name in ("legacy", "restored"))
    manifest = backup.create(source, archive)
    assert "memory_term_index" not in manifest["databases"][backup.CHAT]["rows"]
    before = (archive / backup.CHAT).read_bytes()
    assert backup.verify(archive) == manifest
    result = backup.restore(archive, restored)
    assert result["rows"]["memory_term_index"] == 1
    assert result["rows"]["memory_terms"] == manifest["databases"][backup.CHAT]["rows"]["memory_terms"] - 2
    assert (archive / backup.CHAT).read_bytes() == before
    recovered = Store(Path(result["conversation_database"]))
    assert recovered.memory_terms_rebuilt is None
    assert [row["id"] for row in Memory(recovered.tx, embedder=None).search("বাংলাদেশ", "")] == [ident]
    with recovered.tx(False) as db:
        assert list(db.execute("SELECT * FROM owner_memories")) == before_m
        assert list(db.execute("SELECT * FROM memory_audit")) == before_audit
