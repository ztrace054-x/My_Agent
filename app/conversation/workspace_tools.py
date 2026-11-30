"""Fixed, read-only worker for approved local text artifact metadata."""
import hashlib
import json
import os
import re
import resource
import stat
import sys
from contextlib import ExitStack
from pathlib import PurePosixPath

MAX_INPUT = 512_000
MAX_OUTPUT = 4096
READ_PERMISSION = "workspace.read"
PROFILES = {
    "evidence-report": ("file-sha256", "text-stats"),
    "scope-roe": ("text-stats",),
}

PATH_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["path"],
               "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 240}}}


def valid_path(path):
    if not isinstance(path, str) or len(path) > 240:
        return False
    name = PurePosixPath(path)
    return (bool(name.parts) and str(name) == path and not name.is_absolute()
            and len(name.parts) <= 8 and name.suffix.lower() in {".txt", ".md"}
            and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", part)
                    and not re.search(r"credential|password|secret|token|cookie|session|private[_.-]key",
                                      part, re.I)
                    for part in name.parts))


def file_sha256(data):
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def text_stats(data):
    text = data.decode("utf-8")
    return {"bytes": len(data), "lines": text.count("\n") + int(bool(text) and not text.endswith("\n"))}


TOOLS = {"file-sha256": file_sha256, "text-stats": text_stats}
OUTPUT_FIELDS = {
    "file-sha256": {"sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                    "bytes": {"type": "integer", "minimum": 0, "maximum": MAX_INPUT}},
    "text-stats": {"bytes": {"type": "integer", "minimum": 0, "maximum": MAX_INPUT},
                   "lines": {"type": "integer", "minimum": 0, "maximum": MAX_INPUT}},
}


def metadata(tool):
    fields = OUTPUT_FIELDS[tool]
    return {"name": tool, "permissions": [READ_PERMISSION], "approval": "exact-plan",
            "input_schema": PATH_SCHEMA,
            "output_schema": {"type": "object", "additionalProperties": False,
                              "required": sorted(fields), "properties": fields}}


def valid_output(tool, result):
    fields = OUTPUT_FIELDS[tool]
    if type(result) is not dict or result.keys() != fields.keys():
        return False
    for key, value in result.items():
        if key == "sha256":
            if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
                return False
        elif type(value) is not int or not 0 <= value <= MAX_INPUT:
            return False
    return True


def private_dir(fd, uid):
    info = os.fstat(fd)
    if info.st_uid != uid or info.st_mode & 0o077:
        raise ValueError("private_workspace_required")


def read_file(root, path):
    if not valid_path(path):
        raise ValueError("invalid_path")
    uid = os.getuid()
    private_dir(root, uid)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    with ExitStack() as stack:
        parts = PurePosixPath(path).parts
        directory = root
        for part in parts[:-1]:
            directory = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
            stack.callback(os.close, directory)
            private_dir(directory, uid)
        fd = os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_nlink != 1
                    or info.st_mode & 0o022 or info.st_size > MAX_INPUT):
                raise ValueError("unsupported_workspace_file")
            data = stream.read(MAX_INPUT + 1)
            if len(data) > MAX_INPUT or b"\x00" in data:
                raise ValueError("unsupported_workspace_file")
            data.decode("utf-8")
            return data


def main():
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT, MAX_OUTPUT))
    try:
        tool, fd = sys.argv[1:]
        if tool not in TOOLS or os.getuid() == 0:
            return 1
        args = json.loads(sys.stdin.buffer.read(MAX_OUTPUT))
        if type(args) is not dict or args.keys() != {"path", "expected_sha256"}:
            return 1
        data = read_file(int(fd), args["path"])
        if args["expected_sha256"] is not None and (
                tool != "text-stats" or hashlib.sha256(data).hexdigest() != args["expected_sha256"]):
            return 1
        print(json.dumps(TOOLS[tool](data), separators=(",", ":")))
    except (OSError, ValueError, TypeError):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
