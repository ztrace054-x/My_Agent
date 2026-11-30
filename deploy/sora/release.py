"""Build and verify a source-bound SORA release candidate."""

import argparse
import gzip
import hashlib
import io
import json
import platform
import re
import subprocess
import sys
import tarfile
import zlib
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from scripts.check_committed_secrets import identify

POLICY = "deploy/sora/release-files.txt"
LOCK = "requirements-linux-cp312.lock"
NODE_LOCK = "web/package-lock.json"
SBOM = "sbom.cdx.json"
MANIFEST = "release-manifest.json"
ARCHIVE = "sora-rc.tar.gz"
CHECKSUM = "sora-rc.tar.gz.sha256"
PYTHON = "3.12.16"
MAX_FILE = 8 * 1024**2
MAX_ARCHIVE = 32 * 1024**2
MAX_TAR = 64 * 1024**2
HASH = r"[0-9a-f]{64}"
COMMIT = r"[0-9a-f]{40}"
PIN = re.compile(r"([a-zA-Z0-9_.-]+)==([a-zA-Z0-9.+!-]+)((?: --hash=sha256:[0-9a-f]{64})+)")


class ReleaseError(Exception):
    pass


def require(condition, code):
    if not condition:
        raise ReleaseError(code)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True) + "\n").encode()


def json_object(raw):
    def unique(entries):
        result = {}
        for key, value in entries:
            require(key not in result, "duplicate_json_key")
            result[key] = value
        return result

    result = json.loads(raw, object_pairs_hook=unique)
    require(type(result) is dict, "invalid_metadata")
    return result


def git(repo, *args):
    return subprocess.run(("git", "--no-replace-objects", "-C", str(repo), *args), check=True, capture_output=True,
                          timeout=30).stdout


def branch_name(repo, branch):
    require(bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", branch)), "invalid_branch")
    git(repo, "check-ref-format", "refs/heads/" + branch)


def safe_path(name):
    path = PurePosixPath(name)
    require(str(path) == name and len(name) <= 100 and not path.is_absolute()
            and all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_@.-]*", piece)
                    for piece in path.parts), "invalid_archive_path")
    blocked = {"logs", "backups", "cache", "__pycache__", "credentials", "secrets", "data", "node_modules"}
    require(not blocked.intersection(path.parts)
            and not set(path.suffixes).intersection({".db", ".sqlite", ".sqlite3", ".log",
                                                     ".pem", ".key", ".tar", ".gz", ".zip"})
            and (".env" not in path.suffixes or name.endswith(".env.example")),
            "private_artifact_path")


def safe_content(name, data):
    require(not identify(data) and not data.startswith(b"SQLite format 3\x00"), "sensitive_artifact_content")
    require(b"\x00" not in data, "binary_payload_not_allowed")
    data.decode("utf-8")
    if name.endswith(".env.example"):
        for line in data.decode().splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                key, sep, value = line.partition("=")
                require(sep and (not re.search(r"KEY|TOKEN|PASSWORD|SECRET", key, re.I) or not value.strip()),
                        "nonempty_example_credential")


def source(repo, commit, branch):
    require(bool(re.fullmatch(COMMIT, commit)), "full_source_commit_required")
    branch_name(repo, branch)
    require(git(repo, "rev-parse", "--verify", commit + "^{commit}").decode().strip() == commit,
            "source_commit_mismatch")
    names = git(repo, "show", commit + ":" + POLICY).decode().splitlines()
    require(names == sorted(set(names)) and {LOCK, NODE_LOCK, POLICY}.issubset(names)
            and 0 < len(names) <= 512, "invalid_release_allowlist")
    tree = {}
    for entry in git(repo, "ls-tree", "-rz", commit).split(b"\x00"):
        if entry:
            info, name = entry.split(b"\t", 1)
            mode, kind, oid = info.split()
            if mode in (b"100644", b"100755") and kind == b"blob":
                tree[name.decode("utf-8", errors="surrogateescape")] = oid.decode()
    files = {}
    for name in names:
        safe_path(name)
        require(name in tree and name not in (SBOM, MANIFEST), "missing_release_source_file")
        require(int(git(repo, "cat-file", "-s", tree[name])) <= MAX_FILE, "release_source_too_large")
        data = git(repo, "cat-file", "blob", tree[name])
        safe_content(name, data)
        files[name] = data
    require(sum(map(len, files.values())) <= MAX_TAR // 2, "release_source_too_large")
    epoch = int(git(repo, "show", "-s", "--format=%ct", commit))
    require(0 <= epoch <= 0xFFFFFFFF, "invalid_source_timestamp")
    return files, epoch


def normalized(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def runtime(files):
    node = json_object(files["web/package.json"])
    lock = json_object(files[NODE_LOCK])
    root = lock.get("packages", {}).get("", {})
    fields = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
    require(lock.get("lockfileVersion") == 3 and set(lock["packages"]) == {""}
            and all(not node.get(field) and not root.get(field) for field in fields)
            and (node["name"], node["version"], node["engines"])
            == (root["name"], root["version"], root["engines"]), "unsupported_node_dependency_graph")
    require(bool(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", node["engines"]["node"])), "invalid_node_version")
    return {"python_requires": "==3.12.*", "python_ci": PYTHON, "node_for_asset_rebuild": node["engines"]["node"]}


def sbom(files, commit, timestamp, tools, requirements):
    direct = {normalized(re.split(r"[<>=!~]", line, maxsplit=1)[0].strip())
              for line in files["requirements.txt"].decode().splitlines() if line.strip()
              and not line.lstrip().startswith("#")}
    components = []
    seen = set()
    for raw in files[LOCK].decode().splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        pin = PIN.fullmatch(raw.strip())
        require(pin is not None, "unhashed_or_invalid_python_pin")
        name, version, hashes = pin.groups()
        name = normalized(name)
        require(name not in seen, "duplicate_python_pin")
        seen.add(name)
        purl = "pkg:pypi/" + name + "@" + version
        relationship = "direct" if name in direct else "transitive"
        properties = [{"name": "sora:dependency-relationship", "value": relationship}]
        if name == "pytest":
            properties.append({"name": "sora:usage", "value": "test"})
        components.append({"type": "library", "name": name, "version": version, "purl": purl,
                           "bom-ref": purl, "hashes": [{"alg": "SHA-256", "content": item.split(":")[1]}
                                                        for item in sorted(set(hashes.split()))],
                           "properties": properties})
    require(bool(direct) and direct <= seen, "missing_direct_dependency")
    tools_list = [{"type": "application", "name": name, "version": version}
                  for name, version in sorted(tools.items())]
    tools_list.append({"type": "application", "name": "Node.js asset builder",
                       "version": requirements["node_for_asset_rebuild"]})
    root = "sora:" + commit
    return {"bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
            "metadata": {"timestamp": timestamp, "tools": {"components": tools_list},
                         "component": {"type": "application", "name": "SORA", "version": commit,
                                       "bom-ref": root}},
            "components": components,
            "dependencies": [{"ref": root, "dependsOn": [c["bom-ref"] for c in components
                                                         if c["name"] in direct]}]}


def tool_versions(repo):
    return {"Python": platform.python_version(), "git": git(repo, "--version").decode().strip().removeprefix("git version "),
            "zlib": zlib.ZLIB_RUNTIME_VERSION, "SORA release builder": "1"}


def complete(files, commit, branch, epoch, tools):
    require(set(tools) == {"Python", "git", "zlib", "SORA release builder"}
            and tools["SORA release builder"] == "1"
            and all(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9.+-]{1,60}", value)
                    for value in tools.values()), "invalid_build_tools")
    timestamp = datetime.fromtimestamp(epoch, timezone.utc).isoformat()
    requirements = runtime(files)
    payload = {**files, SBOM: encode(sbom(files, commit, timestamp, tools, requirements))}
    manifest = {"schema": 1, "release": "sora-rc-" + commit, "commit": commit, "branch": branch,
                "build_timestamp": timestamp, "source_date_epoch": epoch, "runtime": requirements,
                "build_tools": tools, "dependency_locks": {name: digest(payload[name]) for name in (LOCK, NODE_LOCK)},
                "files": {name: {"sha256": digest(data), "bytes": len(data)} for name, data in payload.items()}}
    return {**payload, MANIFEST: encode(manifest)}


def tar_bytes(files, epoch):
    wire = io.BytesIO()
    with tarfile.open(fileobj=wire, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, data in sorted(files.items()):
            member = tarfile.TarInfo(name)
            member.size, member.mode, member.mtime = len(data), 0o644, epoch
            archive.addfile(member, io.BytesIO(data))
    return wire.getvalue()


def pack(repo, commit, branch, output):
    files, epoch = source(repo, commit, branch)
    payload = complete(files, commit, branch, epoch, tool_versions(repo))
    binary = io.BytesIO()
    with gzip.GzipFile(fileobj=binary, mode="wb", filename="", mtime=0, compresslevel=9) as stream:
        stream.write(tar_bytes(payload, epoch))
    archive = binary.getvalue()
    require(len(archive) <= MAX_ARCHIVE, "archive_too_large")
    output.mkdir(mode=0o700)
    (output / ARCHIVE).write_bytes(archive)
    checksum = digest(archive)
    (output / CHECKSUM).write_text(checksum + "  " + ARCHIVE + "\n", encoding="ascii")
    return checksum


def verify(repo, commit, branch, archive, expected_digest):
    require(bool(re.fullmatch(HASH, expected_digest)), "trusted_archive_sha256_required")
    with archive.open("rb") as stream:
        packed = stream.read(MAX_ARCHIVE + 1)
    require(0 < len(packed) <= MAX_ARCHIVE, "archive_too_large")
    require(digest(packed) == expected_digest, "archive_checksum_mismatch")
    with gzip.GzipFile(fileobj=io.BytesIO(packed)) as stream:
        wire = stream.read(MAX_TAR + 1)
    require(len(wire) <= MAX_TAR, "archive_expansion_limit")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(wire), mode="r:") as bundle:
        for member in bundle:
            safe_path(member.name)
            require(member.isreg() and member.name not in files and len(files) <= 513
                    and 0 <= member.size <= MAX_FILE, "invalid_archive_member")
            with bundle.extractfile(member) as stream:
                files[member.name] = stream.read()
    require(MANIFEST in files, "missing_release_manifest")
    manifest = json_object(files[MANIFEST])
    require(manifest.get("commit") == commit and manifest.get("branch") == branch
            and type(manifest.get("build_tools")) is dict, "manifest_provenance_mismatch")
    trusted_files, epoch = source(repo, commit, branch)
    expected = complete(trusted_files, commit, branch, epoch, manifest["build_tools"])
    require(files.keys() == expected.keys(), "release_inventory_mismatch")
    require(files == expected, "release_file_or_manifest_mismatch")
    require(wire == tar_bytes(expected, epoch), "noncanonical_tar_payload")
    return files


def materialize(files, destination):
    destination.mkdir(mode=0o700)
    for name, data in files.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        for parent in path.parents:
            if parent == destination:
                break
            parent.chmod(0o755)
        with path.open("xb") as output:
            output.write(data)
        path.chmod(0o644)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--commit", required=True)
    parser.add_argument("--branch", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--output", type=Path, required=True)
    for name in ("verify", "extract"):
        action = commands.add_parser(name)
        action.add_argument("--archive", type=Path, required=True)
        action.add_argument("--sha256", required=True)
        if name == "extract":
            action.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "build":
            print(pack(args.repo, args.commit, args.branch, args.output))
        else:
            files = verify(args.repo, args.commit, args.branch, args.archive, args.sha256)
            if args.command == "extract":
                materialize(files, args.destination)
            print("release_verified")
    except ReleaseError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, KeyError, AttributeError, EOFError, RecursionError, subprocess.SubprocessError,
            tarfile.TarError, zlib.error):
        print("invalid_release_or_source", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
