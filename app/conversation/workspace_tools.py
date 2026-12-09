"""Fixed, read-only worker for approved local artifacts."""
import hashlib
import json
import os
import re
import resource
import stat
import sys
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Callable, TypedDict
from pathlib import PurePosixPath

if __name__ == "__main__":
    # The isolated interpreter imports reviewed application modules from its installation.
    sys.path.insert(0, str(PurePosixPath(__file__).parents[2]))

from app.conversation import artifact_inspection as inspection


MAX_INPUT = 512_000
MAX_OUTPUT = 4096
TOOL_SECONDS = 2
MAX_ADDRESS_SPACE = 256 * 1024 * 1024
READ_PERMISSION = "workspace.read"
INSPECTION_PROFILES = {
    "secure-code-review": "inspect-source",
    "dependency-security-review": "inspect-manifest",
    "configuration-review": "inspect-configuration",
    "web-security-review": "inspect-http",
    "security-log-review": "inspect-security-log",
}
PROFILES = {
    **{skill: (tool,) for skill, tool in INSPECTION_PROFILES.items()},
    "evidence-report": ("file-sha256", "text-stats"),
    "scope-roe": ("text-stats",),
}

PATH_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["path"],
               "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 240}}}


ARTIFACT_NAMES = {
    "inspect-source": r"[^/]+\.py",
    "inspect-manifest": r"(?:package\.json|requirements(?:-[a-zA-Z0-9_-]+)?\.txt)",
    "inspect-configuration": r"[^/]+\.json",
    "inspect-http": r"[^/]+\.har",
    "inspect-security-log": r"[^/]+\.jsonl",
}
TEXT_NAME = r"[^/]+\.(?:txt|md)"


def valid_path(path, tool=None):
    if not isinstance(path, str) or len(path) > 240:
        return False
    name = PurePosixPath(path)
    return (bool(name.parts) and str(name) == path and not name.is_absolute()
            and len(name.parts) <= 8 and re.fullmatch(ARTIFACT_NAMES.get(tool, TEXT_NAME), name.name, re.I) is not None
            and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", part)
                    and not re.search(r"credential|password|secret|token|cookie|session|private[_.-]key",
                                      part, re.I)
                    for part in name.parts))


class HashResult(TypedDict):
    sha256: str
    bytes: int


class StatsResult(TypedDict):
    bytes: int
    lines: int


class ArtifactInput(TypedDict):
    path: str
    expected_sha256: str | None


def file_sha256(data: bytes, _path: str) -> HashResult:
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def text_stats(data: bytes, _path: str) -> StatsResult:
    text = data.decode("utf-8")
    return {"bytes": len(data), "lines": text.count("\n") + int(bool(text) and not text.endswith("\n"))}


@dataclass(frozen=True)
class ToolContract:
    handler: Callable[[bytes, str], dict]
    fields: dict[str, dict]


INTEGER = {"type": "integer", "minimum": 0, "maximum": MAX_INPUT}
HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}


def inspection_contract(handler, summary):
    return ToolContract(handler, {"sha256": HASH, **dict.fromkeys(summary.__annotations__, INTEGER)})


TOOLS = {
    "inspect-source": inspection_contract(inspection.source, inspection.SourceSummary),
    "inspect-manifest": inspection_contract(inspection.dependencies, inspection.DependencySummary),
    "inspect-configuration": inspection_contract(inspection.configuration, inspection.ConfigSummary),
    "inspect-http": inspection_contract(inspection.http, inspection.HttpSummary),
    "inspect-security-log": inspection_contract(inspection.security_log, inspection.LogSummary),
    "file-sha256": ToolContract(file_sha256, {"sha256": HASH, "bytes": INTEGER}),
    "text-stats": ToolContract(text_stats, {"bytes": INTEGER, "lines": INTEGER}),
}


def metadata(tool):
    fields = TOOLS[tool].fields
    schema = PATH_SCHEMA
    if tool in ARTIFACT_NAMES:
        schema = {"type": "object", "additionalProperties": False, "required": ["path", "expected_sha256"],
                  "properties": PATH_SCHEMA["properties"] | {"expected_sha256": HASH}}
    return {"name": tool, "permissions": [READ_PERMISSION], "approval": "exact-plan",
            "input_schema": schema,
            "output_schema": {"type": "object", "additionalProperties": False,
                              "required": sorted(fields), "properties": fields},
            "budget": {"artifact_bytes": MAX_INPUT, "output_bytes": MAX_OUTPUT,
                       "seconds": TOOL_SECONDS, "address_space_bytes": MAX_ADDRESS_SPACE}}


def valid_arguments(tool, args):
    if tool not in TOOLS or type(args) is not dict or args.keys() != ArtifactInput.__required_keys__:
        return False
    expected = args["expected_sha256"]
    if not valid_path(args["path"], tool):
        return False
    if expected is None:
        return tool not in ARTIFACT_NAMES
    return ((tool == "text-stats" or tool in ARTIFACT_NAMES)
            and type(expected) is str and re.fullmatch(HASH["pattern"], expected) is not None)


def valid_output(tool, result):
    if tool not in TOOLS:
        return False
    fields = TOOLS[tool].fields
    if type(result) is not dict or result.keys() != fields.keys():
        return False
    for key, value in result.items():
        spec = fields[key]
        if spec["type"] == "string":
            if type(value) is not str or not re.fullmatch(spec["pattern"], value):
                return False
        elif type(value) is not int or not spec["minimum"] <= value <= spec["maximum"]:
            return False
    return tool != "text-stats" or result["lines"] <= result["bytes"]


def private_dir(fd, uid):
    info = os.fstat(fd)
    if info.st_uid != uid or info.st_mode & 0o077:
        raise ValueError("private_workspace_required")


def read_file(root, path, tool=None):
    if not valid_path(path, tool):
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


def deny_worker_side_effects(event, _args):
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.posix_spawn",
                         "os.fork", "os.system", "ctypes.")):
        raise PermissionError("worker_side_effect_denied")


def main():
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT, MAX_OUTPUT))
    resource.setrlimit(resource.RLIMIT_AS, (MAX_ADDRESS_SPACE, MAX_ADDRESS_SPACE))
    sys.addaudithook(deny_worker_side_effects)
    try:
        tool, fd = sys.argv[1:]
        if tool not in TOOLS or os.getuid() == 0:
            return 1
        raw = sys.stdin.buffer.read(MAX_OUTPUT + 1)
        if len(raw) > MAX_OUTPUT:
            return 1
        args = json.loads(raw)
        if not valid_arguments(tool, args):
            return 1
        data = read_file(int(fd), args["path"], tool)
        expected = args["expected_sha256"]
        if expected is not None and hashlib.sha256(data).hexdigest() != expected:
            return 1
        result = TOOLS[tool].handler(data, args["path"])
        if tool in ARTIFACT_NAMES:
            result["sha256"] = expected
        if not valid_output(tool, result):
            return 1
        print(json.dumps(result, separators=(",", ":")))
    except (OSError, ValueError, TypeError, SyntaxError, RecursionError, MemoryError):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
