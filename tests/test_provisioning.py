import os
import subprocess
import sys

import pytest

from deploy.sora import ops, provision


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def test_verified_install_is_repeatable(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    command("git", "-C", str(source), "init", "-q")
    (source / "requirements-linux-cp312.lock").write_text("")
    (source / "example.py").write_text("verified = True\n")
    command("git", "-C", str(source), "add", ".")
    command("git", "-C", str(source), "-c", "user.name=Fixture",
            "-c", "user.email=fixture@example.test", "commit", "-qm", "fixture")
    commit = command("git", "-C", str(source), "rev-parse", "HEAD")
    (source / "example.py").write_text("unreviewed = True\n")
    root = tmp_path / "installation"
    release = provision.install_release(source, commit, root, sys.executable)
    assert (release / "example.py").read_text() == "verified = True\n"
    assert provision.install_release(source, commit, root, sys.executable) == release
    assert not (root / "current").exists()
    with pytest.raises(provision.ProvisionError, match="full_commit"):
        provision.install_release(source, commit[:8], root, sys.executable)


def test_render_restricts_ingress_and_publish_rejects_drift(tmp_path):
    settings = ("10.10.0.2", "10.10.0.0/24", "10.10.0.7", "10.10.0.53",
                "10.10.0.54", "sora.internal.test")
    nginx, nft = provision.render(provision.TEMPLATES, *settings)
    assert "listen 10.10.0.2:443 ssl;" in nginx
    assert "ip saddr 10.10.0.7 tcp dport 22" in nft
    assert "192.0.2." not in nginx + nft
    with pytest.raises(provision.ProvisionError, match="private_ipv4"):
        provision.render(provision.TEMPLATES, "8.8.8.8", *settings[1:])
    with pytest.raises(provision.ProvisionError, match="hostname"):
        provision.render(provision.TEMPLATES, *settings[:-1], "test; include extra;")
    target = tmp_path / "config"
    provision.publish(target, b"example", 0o600)
    provision.publish(target, b"example", 0o600)
    with pytest.raises(provision.ProvisionError, match="differs"):
        provision.publish(target, b"different", 0o600)
    assert target.read_bytes() == b"example"


def test_release_switch_backup_order_and_rollback_preserves_data(tmp_path, monkeypatch):
    class Manager:
        def show(self, unit):
            return {"ActiveState": "inactive", "Result": "success", "MainPID": "0"}

        def stop(self, unit):
            events.append(("stop", unit))

        def start(self, unit):
            events.append(("start", unit))

    root = tmp_path
    events = []
    database = root / "data"
    database.write_bytes(b"synthetic data")
    first, second = (root / "releases" / (letter * 40) for letter in "ab")
    for release in (first, second):
        (release / ".venv/bin").mkdir(parents=True)
        (release / ".venv/bin/python").touch()
        (release / ".sora-release").write_text(release.name)

    monkeypatch.setattr(provision, "health", lambda _: events.append("ready"))
    manager = Manager()

    def switch(release, compatible=False, backup=lambda: events.append("backup")):
        provision.switch_release(root, release, manager, lambda _: {},
                                 backup=backup, compatible=compatible)

    switch(first)
    events.clear()
    switch(first)
    assert events == [("start", ops.APP), "ready", ("start", ops.PROXY)]
    with pytest.raises(provision.ProvisionError, match="compatibility"):
        switch(second)
    assert provision.current(root) == first
    events.clear()
    switch(second, True)
    assert events == ["backup", ("stop", ops.PROXY), ("stop", ops.APP),
                      ("start", ops.APP), "ready", ("start", ops.PROXY)]
    switch(first, True)
    assert provision.current(root) == first
    assert database.read_bytes() == b"synthetic data"


def test_migration_checks_before_restore_and_has_no_cutover(tmp_path):
    observed = []
    archive, restore = tmp_path / "archive", tmp_path / "restore"
    provision.migrate(tmp_path, archive, restore, execute=lambda *args, **_: observed.append(args))
    assert observed[0][-2:] == ("_verify", str(archive))
    assert observed[1][-3:] == ("_restore", str(archive), str(restore))
    assert not restore.exists()


def test_provisioning_gate_never_mutates_by_default():
    process = subprocess.run(
        [sys.executable, "-m", "deploy.sora.provision", "bootstrap"], capture_output=True, text=True)
    assert process.returncode == 1
    assert process.stderr.strip() == "future_host_apply_flag_required"


@pytest.mark.skipif(os.getuid() == 0, reason="Migration workers must run unprivileged")
def test_synthetic_migration_preserves_history_memory_and_knowledge(tmp_path, monkeypatch):
    from app.conversation import backup
    from app.conversation.auth import OwnerAuth, auth_path
    from app.conversation.knowledge import Knowledge
    from app.conversation.memory import Memory
    from app.conversation.store import Store
    from test_conversation_backup import PASSWORD, seed

    source, completed, _, token = seed(tmp_path / "source")
    original = [item.read_bytes() for item in (source, auth_path(source))]
    archive, restored = tmp_path / "incoming", tmp_path / "restored"
    backup.create(source, archive)
    monkeypatch.setattr(provision, "as_service", lambda *args: args)

    def worker(_interpreter, *args, **kwargs):
        kwargs.pop("cwd")
        return provision.run(sys.executable, *args, **kwargs)

    provision.migrate(tmp_path, archive, restored, execute=worker)
    store = Store(restored / backup.CHAT)
    assert store.chat(completed)["messages"][-1]["text"] == "Synthetic completed answer"
    assert "Synthetic durable preference" in str(Memory(store.tx).list())
    assert "Synthetic recovery evidence" in str(Knowledge(store.tx).search("recovery"))
    owner = OwnerAuth(auth_path(store.path))
    assert not owner.valid(token)
    assert owner.valid(owner.login(PASSWORD))
    assert [item.read_bytes() for item in (source, auth_path(source))] == original
