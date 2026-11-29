"""Detect common credential formats in Git objects without printing their content."""
import argparse
import re
import subprocess

RULES = {
    "google_api_key": rb"\bAIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9_-])",
    "github_token": rb"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{55,255})\b",
    "aws_access_key_id": rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    "groq_api_key": rb"\bgsk_[A-Za-z0-9]{40,255}(?![A-Za-z0-9_-])",
    "openai_api_key": rb"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{32,255}(?![A-Za-z0-9_-])",
    "slack_token": rb"\bxox[baprs]-[A-Za-z0-9-]{16,255}\b",
    "private_key": rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----[\r\n]+[A-Za-z0-9+/]{20,255}",
}
PATTERNS = {name: re.compile(pattern) for name, pattern in RULES.items()}


def identify(data):
    return [name for name, pattern in PATTERNS.items() if pattern.search(data)]


def object_ids(history):
    if history:
        return subprocess.check_output(
            ["git", "rev-list", "--objects", "--all", "--no-object-names"]
        ).splitlines()
    entries = subprocess.check_output(["git", "ls-files", "--stage", "-z"]).split(b"\0")
    # Inspect the exact indexed objects, regardless of local untracked files or filters.
    return sorted({record.split(b"\t", 1)[0].split()[1] for record in entries
                   if record and not record.startswith(b"160000 ")})


def scan(ids):
    findings = set()
    scanned = 0
    with subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as git:
        for oid in ids:
            git.stdin.write(oid + b"\n")
            git.stdin.flush()
            fields = git.stdout.readline().split()
            if len(fields) != 3 or fields[0] != oid:
                raise ValueError("Git object unavailable")
            _, kind, length = fields
            # Stream objects of any size. Keep overlap for patterns split across reads.
            remaining = int(length)
            tail = b""
            if kind in (b"blob", b"commit", b"tag"):
                scanned += 1
            while remaining:
                chunk = git.stdout.read(min(remaining, 65536))
                if not chunk:
                    raise ValueError("Git object truncated")
                remaining -= len(chunk)
                if kind in (b"blob", b"commit", b"tag"):
                    window = tail + chunk
                    findings.update((oid.decode("ascii"), name) for name in identify(window))
                    tail = window[-2048:]
            if git.stdout.read(1) != b"\n":
                raise ValueError("Git object delimiter missing")
        git.stdin.close()
        if git.wait() != 0:
            raise ValueError("Git object reader failed")
    return scanned, findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="Scan objects reachable from local refs")
    options = parser.parse_args()
    try:
        scanned, findings = scan(object_ids(options.history))
    except (OSError, ValueError, subprocess.CalledProcessError):
        parser.exit(2, "Credential scan failed to read Git objects.\n")
    for oid, rule in sorted(findings):
        print(f"Possible credential in Git object {oid} ({rule})")
    print(f"Scanned {scanned} Git objects, {len(findings)} possible credential matches")
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
