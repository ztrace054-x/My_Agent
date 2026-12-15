"""Load bounded local JSON inputs for the CLI."""
import json
from pathlib import Path

MAX_JSON_BYTES = 64 * 1024


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def reject_constant(value: str) -> None:
    raise ValueError("Nonfinite JSON number")


def read_json(path: Path) -> object:
    if not path.is_file():
        raise ValueError("Expected a regular JSON file")
    with path.open("rb") as source:
        content = source.read(MAX_JSON_BYTES + 1)
    return parse_json(content)


def parse_json(content: bytes) -> object:
    if len(content) > MAX_JSON_BYTES:
        raise ValueError("JSON input exceeds 64 KiB")
    try:
        return json.loads(
            content.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        raise ValueError("Malformed UTF-8 JSON") from None
