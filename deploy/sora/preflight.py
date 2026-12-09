"""Validate the dedicated service environment without invoking the provider."""
import os
import shutil
import sqlite3
from pathlib import Path

from app.conversation.auth import OwnerAuth, auth_path, private_directory, private_file
from app.conversation.providers import configured_provider
from app.conversation.store import Problem
from app.conversation.server import Limits, parse_https_origin


def check():
    if os.getuid() == 0:
        return "service_must_run_unprivileged"
    origin = os.environ.get("SORA_HTTPS_ORIGIN", "")
    database = Path(os.environ.get("MY_AGENT_DB", ""))
    sock = Path(os.environ.get("SORA_PROXY_SOCKET", ""))
    try:
        parse_https_origin(origin)
    except ValueError:
        return "private_proxy_configuration_required"
    if (not database.is_absolute()
            or not sock.is_absolute() or sock.suffix != ".sock"
            or ".." in database.parts or ".." in sock.parts):
        return "private_proxy_configuration_required"
    provider = configured_provider()
    # A missing Gemini key disables inference, not the local service.
    if provider.name != "Gemini":
        return "gemini_configuration_required"
    try:
        Limits.load()
    except ValueError:
        return "invalid_resource_limits"
    try:
        minimum = int(os.environ.get("SORA_MIN_FREE_MIB", "512"))
        if not 1 <= minimum <= 1_048_576:
            return "invalid_disk_threshold"
    except ValueError:
        return "invalid_disk_threshold"
    try:
        private_directory(database.parent)
        for path in (database, Path(str(database) + ".lock")):
            if path.exists() or path.is_symlink():
                private_file(path)
        private_directory(sock.parent)
        if shutil.disk_usage(database.parent).free < minimum * 1024**2:
            return "insufficient_state_disk_space"
        if not OwnerAuth(auth_path(database)).ready():
            return "owner_initialization_required"
    except (OSError, ValueError, TypeError, sqlite3.Error, Problem):
        return "private_state_unavailable"
    return None


if __name__ == "__main__":
    if reason := check():
        raise SystemExit(reason)
