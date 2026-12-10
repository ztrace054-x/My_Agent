"""Run the authenticated browser gate against a verified, disposable release."""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

QA = Path(__file__).resolve().parent
REPO = QA.parents[1]
sys.path.insert(0, str(REPO))
from deploy.sora import release


@contextmanager
def running(command, *, cwd, env, log):
    with log.open("wb") as output, subprocess.Popen(
        command, cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def wait_for(path, process):
    deadline = time.monotonic() + 15
    while not path.is_file():
        if process.poll() is not None or time.monotonic() >= deadline:
            raise RuntimeError(f"QA process failed to publish {path.name}")
        time.sleep(.05)
    return path.read_text()


def run_case(chrome, node, stage, files, expected_hashes, *, mismatch):
    candidate = stage / "candidate"
    release.materialize(files, candidate)
    if mismatch:
        with (candidate / "web/dist/app.js").open("ab") as output:
            output.write(b"\n// QA: intentionally mismatched served asset\n")
    profile = stage / "chrome"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(stage), "TMPDIR": str(stage), "LANG": "C.UTF-8"}
    with running([sys.executable, "-IB", str(QA / "fixture_server.py"), str(stage)],
                 cwd=candidate, env=env, log=stage / "fixture.log") as fixture:
        receipt = json.loads(wait_for(stage / "fixture.json", fixture))
        if receipt["cwd"] != str(candidate) or receipt["server"] != str(candidate / "app/conversation/server.py"):
            raise RuntimeError("Unexpected QA backend import root")
        print("Backend", json.dumps(receipt), flush=True)

        # A throwaway profile and dead loopback proxy keep Chromium off external
        # destinations. Chromium's implicit loopback bypass admits the fixture.
        flags = [
            "--headless", "--no-first-run", "--no-default-browser-check",
            "--disable-background-networking", "--disable-component-update",
            "--disable-quic", "--disable-sync",
            "--proxy-server=http://127.0.0.1:1",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
            f"--user-data-dir={profile}", "about:blank",
        ]
        with running([chrome, *flags], cwd=stage, env=env, log=stage / "chrome.log") as browser:
            debug_port = wait_for(profile / "DevToolsActivePort", browser).splitlines()[0]
            result = subprocess.run([node, str(QA / "conversation.mjs")], cwd=stage,
                                    env={**env, "SORA_QA_DEBUG_PORT": debug_port,
                                         "SORA_QA_PORT": str(receipt["port"]), "SORA_QA_RELEASE": str(stage),
                                         "SORA_QA_ASSET_HASHES": json.dumps(expected_hashes)},
                                    timeout=90)
        if (stage / "egress-blocked").exists():
            raise RuntimeError("QA backend attempted off-loopback networking")
        if mismatch:
            if result.returncode != 42 or (stage / "attempts.jsonl").exists():
                raise RuntimeError("Wrong-asset run failed to reject app.js before provider dispatch")
        elif result.returncode:
            raise RuntimeError("Release browser acceptance failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--branch", required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--chrome", default="google-chrome")
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    files = release.verify(REPO, args.commit, args.branch, args.archive, args.sha256)
    chrome, node = shutil.which(args.chrome), shutil.which(args.node)
    if not chrome or not node or sys.version_info[:2] != (3, 12):
        parser.error("Python 3.12, Chromium and the candidate's pinned Node are required")
    manifest = json.loads(files[release.MANIFEST])
    chrome, node = (str(Path(executable).absolute()) for executable in (chrome, node))
    node_version = subprocess.check_output([node, "--version"], text=True).strip()
    if node_version != "v" + manifest["runtime"]["node_for_asset_rebuild"]:
        parser.error("Use Node " + manifest["runtime"]["node_for_asset_rebuild"])
    print(f"Verified {args.commit} ({args.branch}) archive SHA-256 {args.sha256}", flush=True)
    print(f"{platform.platform()} · Python {platform.python_version()} · Node {node_version}", flush=True)

    expected_hashes = {name: manifest["files"]["web/dist/" + name]["sha256"] for name in ("app.js", "live.js")}
    with TemporaryDirectory(prefix="sora-m0-") as negative:
        run_case(chrome, node, Path(negative), files, expected_hashes, mismatch=True)
    with TemporaryDirectory(prefix="sora-m0-") as positive:
        run_case(chrome, node, Path(positive), files, expected_hashes, mismatch=False)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (release.ReleaseError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from None
