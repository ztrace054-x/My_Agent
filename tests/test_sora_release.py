import gzip
import json
import io
import subprocess
import tarfile
import sys
from pathlib import Path

import pytest

from deploy.sora import provision, release

BRANCH = "feat/fixture-release"
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def source(tmp_path):
    repo = tmp_path / "source"
    repo.mkdir()
    release.git(repo, "init", "-q")
    files = {
        release.LOCK: b"fixture==1.0.0 --hash=sha256:" + b"a" * 64 + b"\n"
                      b"indirect==2.0.0 --hash=sha256:" + b"b" * 64 + b"\n",
        "requirements.txt": b"fixture>=1\n",
        "app/fixture.py": b"fixture = True\n",
        "deploy/sora/sora-ops@.service": b"[Service]\nType=oneshot\n",
        "deploy/sora/sora.env.example": b"GEMINI_API_KEY=\n",
        "web/package.json": (ROOT / "web/package.json").read_bytes(),
        release.NODE_LOCK: (ROOT / release.NODE_LOCK).read_bytes(),
    }
    for name, data in {**files, release.POLICY: ("\n".join(sorted([*files, release.POLICY])) + "\n").encode(),
                       ".env": b"private-fixture-value", "private.sqlite3": b"SQLite format 3\x00",
                       "logs/private.log": b"log-fixture", ".git-credentials": b"fake-private-login",
                       ".venv/bin/python": b"fixture", "backup-copy/archive": b"fixture"}.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    release.git(repo, "add", ".")
    commit = commit_all(repo)
    return repo, commit


def commit_all(repo):
    release.git(repo, "add", ".")
    release.git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "fixture")
    return release.git(repo, "rev-parse", "HEAD").decode().strip()


@pytest.fixture
def packed(tmp_path, source):
    repo, commit = source
    output = tmp_path / "output"
    expected = release.pack(repo, commit, BRANCH, output)
    archive = output / release.ARCHIVE
    files = release.verify(repo, commit, BRANCH, archive, expected)
    return archive, expected, files


def test_reproducible_manifest_and_sbom(tmp_path, source, packed):
    repo, commit = source
    archive, expected, files = packed
    (repo / "app/fixture.py").write_text("changed after commit\n")
    (repo / "untracked.txt").write_text("private")
    repeat = tmp_path / "repeat"
    assert release.pack(repo, commit, BRANCH, repeat) == expected
    assert (repeat / release.ARCHIVE).read_bytes() == archive.read_bytes()
    assert (repeat / release.CHECKSUM).read_text().split()[0] == expected
    assert files["app/fixture.py"] == b"fixture = True\n"
    assert all(not key.startswith((".env", ".git", ".venv", "logs/", "backup-copy/"))
               and key != "private.sqlite3" for key in files)
    manifest = json.loads(files[release.MANIFEST])
    assert manifest["commit"] == commit and manifest["branch"] == BRANCH
    assert manifest["dependency_locks"][release.LOCK] == release.digest(files[release.LOCK])
    sbom = json.loads(files[release.SBOM])
    assert sbom["specVersion"] == "1.6"
    assert [c["properties"][0]["value"] for c in sbom["components"]] == ["direct", "transitive"]
    assert sbom["components"][0]["purl"] == "pkg:pypi/fixture@1.0.0"
    extracted = tmp_path / "extracted"
    release.materialize(files, extracted)
    assert {str(p.relative_to(extracted)) for p in extracted.rglob("*") if p.is_file()} == set(files)
    with pytest.raises(FileExistsError):
        release.materialize(files, extracted)


@pytest.mark.parametrize("defect", ["archive", "missing", "unexpected", "manifest", "lock", "payload", "trail"])
def test_rejects_tampered_release(tmp_path, source, packed, defect):
    repo, commit = source
    original, expected, files = packed
    archive = tmp_path / "modified.tar.gz"
    epoch = json.loads(files[release.MANIFEST])["source_date_epoch"]
    if defect == "archive":
        archive.write_bytes(original.read_bytes() + b"modified")
        with pytest.raises(release.ReleaseError, match="archive_checksum"):
            release.verify(repo, commit, BRANCH, archive, expected)
        return
    elif defect == "missing":
        del files["app/fixture.py"]
    elif defect == "unexpected":
        files["unexpected.txt"] = b"extra"
    elif defect == "manifest":
        files[release.MANIFEST] = files[release.MANIFEST].replace(b"3.12.16", b"3.99.99")
    elif defect == "lock":
        files[release.LOCK] += b"# modification\n"
    elif defect == "payload":
        files["app/fixture.py"] = b"fixture = False\n"
    data = release.tar_bytes(files, epoch) + (b"extra" if defect == "trail" else b"")
    archive.write_bytes(gzip.compress(data, mtime=0))
    with pytest.raises(release.ReleaseError):
        release.verify(repo, commit, BRANCH, archive, release.digest(archive.read_bytes()))


@pytest.mark.parametrize("private", [".env", "private.sqlite3", "example_credential", "embedded_credential"])
def test_fail_closed_if_policy_contains_private_content(tmp_path, source, private):
    repo, _ = source
    path = repo / release.POLICY
    if private == "example_credential":
        (repo / "deploy/sora/sora.env.example").write_text("GEMINI_API_KEY=synthetic-usertoken\n")
    elif private == "embedded_credential":
        (repo / "app/fixture.py").write_text("fixture = '" + "AI" + "za" + "Z" * 35 + "'\n")
    else:
        path.write_text("\n".join(sorted([*path.read_text().splitlines(), private])) + "\n")
    commit = commit_all(repo)
    target = tmp_path / "rejected"
    with pytest.raises(release.ReleaseError):
        release.pack(repo, commit, BRANCH, target)
    assert not target.exists()


def test_artifact_install_verifies_before_any_mutation(tmp_path, source, packed):
    repo, commit = source
    archive, expected, _ = packed
    root = tmp_path / "installation"
    commands = []

    def execute(*args, **_):
        commands.append(args)
        if args[1:3] == ("-m", "venv"):
            interpreter = Path(args[3]) / "bin/python"
            interpreter.parent.mkdir(parents=True)
            interpreter.touch()

    with pytest.raises(release.ReleaseError):
        provision.install_artifact(repo, commit, BRANCH, archive, "0" * 64, root, sys.executable, execute=execute)
    assert not root.exists() and not commands
    installed = provision.install_artifact(repo, commit, BRANCH, archive, expected, root, sys.executable, execute=execute)
    assert provision.release_path(root, commit) == installed
    assert "--require-hashes" in commands[1] and "--only-binary=:all:" in commands[1]
    assert (installed / "app/fixture.py").stat().st_mode & 0o777 == 0o644
    assert not (root / "current").exists()
    assert provision.install_artifact(repo, commit, BRANCH, archive, expected, root, sys.executable, execute=execute) == installed
    assert len(commands) == 3
    (installed / "app/fixture.py").write_text("tampered")
    with pytest.raises(provision.ProvisionError, match="existing_release_artifact_differs"):
        provision.install_artifact(repo, commit, BRANCH, archive, expected, root, sys.executable, execute=execute)
    assert len(commands) == 3


@pytest.mark.parametrize("kind", ["symlink", "traversal"])
def test_rejects_unsafe_members(tmp_path, source, kind):
    repo, commit = source
    wire = io.BytesIO()
    with tarfile.open(fileobj=wire, mode="w") as bundle:
        member = tarfile.TarInfo("symlink" if kind == "symlink" else "../escape")
        if kind == "symlink":
            member.type = tarfile.SYMTYPE
            member.linkname = "release-manifest.json"
        bundle.addfile(member)
    blob = gzip.compress(wire.getvalue(), mtime=0)
    path = tmp_path / "unsafe.gz"
    path.write_bytes(blob)
    with pytest.raises(release.ReleaseError, match="invalid_archive"):
        release.verify(repo, commit, BRANCH, path, release.digest(blob))


def test_python_unhashed_pin_is_rejected(tmp_path, source):
    repo, _ = source
    (repo / release.LOCK).write_text("fixture==1.0.0\n")
    commit = commit_all(repo)
    with pytest.raises(release.ReleaseError, match="unhashed"):
        release.pack(repo, commit, BRANCH, tmp_path / "unpinned")



def test_git_replace_refs_cannot_change_the_approved_source(tmp_path, source, packed):
    repo, approved = source
    _, expected, files = packed
    (repo / "app/fixture.py").write_text("fixture = False\n")
    replacement = commit_all(repo)
    release.git(repo, "replace", approved, replacement)
    assert release.pack(repo, approved, BRANCH, tmp_path / "repacked") == expected
    assert files["app/fixture.py"] == b"fixture = True\n"


def test_tracked_release_imports_service_without_checkout(tmp_path):
    """Exercise the intended artifact, not imports from the source worktree."""
    commit = release.git(ROOT, "rev-parse", "HEAD").decode().strip()
    files, _ = release.source(ROOT, commit, BRANCH)
    extracted = tmp_path / "released"
    release.materialize(files, extracted)
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c",
         "import sys; sys.path.insert(0, '.'); "
         "from app.conversation import server; from deploy.sora import preflight"],
        cwd=extracted, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
