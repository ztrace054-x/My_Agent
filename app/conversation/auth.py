"""Single-owner credentials and revocable sessions, isolated from application data."""

import getpass
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import tempfile
import threading
import time
import warnings
from contextlib import contextmanager
from http.cookies import CookieError, SimpleCookie

from .store import Problem

SESSION_SECONDS = 8 * 60 * 60
FAILURE_WINDOW = 60
MAX_FAILURES = 5
LOCAL_COOKIE = "sora_session"
HTTPS_COOKIE = "__Host-sora_session"


def private_directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or parent.st_mode & 0o022:
        raise ValueError("Expected an owner-controlled state directory")
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Expected a private owner directory")


def private_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Expected a private owner state file")


def auth_path(database):
    return Path(database).with_name(".sora-auth") / (Path(database).name + ".sqlite3")


def password_bytes(password):
    if not isinstance(password, str):
        raise ValueError("Invalid password")
    encoded = password.encode("utf-8")
    if not 1 <= len(encoded) <= 1024:
        raise ValueError("Invalid password length")
    return encoded


def derive(password, salt):
    return hashlib.scrypt(password, salt=salt, n=2**17, r=8, p=1, maxmem=192 * 1024**2)


def initialize(path, password):
    encoded = password_bytes(password)
    if len(password) < 15:
        raise ValueError("Use at least 15 characters")
    private_directory(path.parent)
    if path.exists() or path.is_symlink():
        raise FileExistsError("Owner already initialized")
    salt = secrets.token_bytes(32)
    verifier = derive(encoded, salt)
    fd, temp = tempfile.mkstemp(dir=path.parent, suffix=".sqlite3")
    os.close(fd)
    try:
        db = sqlite3.connect(temp)
        try:
            with db:
                db.execute("CREATE TABLE owner (id INTEGER PRIMARY KEY CHECK(id=1), salt BLOB NOT NULL, verifier BLOB NOT NULL)")
                db.execute("INSERT INTO owner VALUES (1, ?, ?)", (salt, verifier))
                db.execute("CREATE TABLE sessions (digest BLOB PRIMARY KEY, expires INTEGER NOT NULL)")
                db.execute("CREATE TABLE failures (at INTEGER NOT NULL)")
        finally:
            db.close()
        os.link(temp, path)
    finally:
        os.unlink(temp)


def token_digest(token):
    return hashlib.sha256(token.encode("ascii")).digest()


class OwnerAuth:
    def __init__(self, path):
        self.path = path
        self.login_slot = threading.Lock()
        if path.exists() or path.is_symlink():
            with self.connect() as db:
                if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise ValueError("Invalid authentication database")
                salt, verifier = db.execute("SELECT salt, verifier FROM owner WHERE id=1").fetchone()
                if len(salt) != 32 or len(verifier) != 64:
                    raise ValueError("Invalid owner record")

    @contextmanager
    def connect(self):
        if not self.path.exists() and not self.path.is_symlink():
            raise Problem(503, "owner_not_initialized")
        private_directory(self.path.parent)
        private_file(self.path)
        db = sqlite3.connect(self.path.absolute().as_uri() + "?mode=rw", uri=True, timeout=.25)
        try:
            with db:
                yield db
        finally:
            db.close()

    def ready(self):
        if not self.path.exists():
            return False
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            owner = db.execute("SELECT 1 FROM owner WHERE id=1").fetchone()
            db.execute("SELECT digest FROM sessions LIMIT 1").fetchone()
            db.execute("SELECT at FROM failures LIMIT 1").fetchone()
            return owner is not None

    def login(self, password):
        if not self.login_slot.acquire(blocking=False):
            raise Problem(429, "login_rate_limited")
        try:
            return self.verify_password(password)
        finally:
            self.login_slot.release()

    def verify_password(self, password):
        try:
            encoded = password_bytes(password)
        except ValueError:
            raise Problem(401, "invalid_credentials") from None
        now = int(time.time())
        token = None
        # Serialize expensive verification and persist the shared failure budget.
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM failures WHERE at <= ?", (now - FAILURE_WINDOW,))
            if db.execute("SELECT count(*) FROM failures").fetchone()[0] >= MAX_FAILURES:
                raise Problem(429, "login_rate_limited")
            salt, verifier = db.execute("SELECT salt, verifier FROM owner WHERE id=1").fetchone()
            if hmac.compare_digest(derive(encoded, salt), verifier):
                token = secrets.token_urlsafe(32)
                db.execute("DELETE FROM failures")
                db.execute("DELETE FROM sessions")
                db.execute("INSERT INTO sessions VALUES (?, ?)", (token_digest(token), int(time.time()) + SESSION_SECONDS))
            else:
                db.execute("INSERT INTO failures VALUES (?)", (now,))
        if token is None:
            raise Problem(401, "invalid_credentials")
        return token

    def valid(self, token):
        if token is None or not self.path.exists():
            return False
        with self.connect() as db:
            return db.execute("SELECT 1 FROM sessions WHERE digest=? AND expires>?",
                              (token_digest(token), int(time.time()))).fetchone() is not None

    def revoke(self, token=None):
        with self.connect() as db:
            if token is None:
                db.execute("DELETE FROM sessions")
            else:
                db.execute("DELETE FROM sessions WHERE digest=?", (token_digest(token),))


def session_token(header, secure):
    name = HTTPS_COOKIE if secure else LOCAL_COOKIE
    if len(re.findall(r"(?:^|;)\s*" + re.escape(name) + r"\s*=", header)) != 1:
        return None
    try:
        values = SimpleCookie(header)
        token = values[name].value
    except (CookieError, KeyError):
        return None
    return token if re.fullmatch(r"[A-Za-z0-9_-]{43}", token) else None


def session_cookie(token, secure):
    name = HTTPS_COOKIE if secure else LOCAL_COOKIE
    age = SESSION_SECONDS if token else 0
    return f"{name}={token or ''}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict" + ("; Secure" if secure else "")


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "revoke"))
    parser.add_argument("--db", type=Path, default=Path(os.environ.get(
        "MY_AGENT_DB", Path.home() / ".local/share/my-agent/conversations.sqlite3")))
    args = parser.parse_args()
    path = auth_path(args.db)
    os.umask(0o077)
    try:
        if args.action == "init":
            if not os.isatty(0):
                raise ValueError("Interactive terminal required")
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass("Owner password: ")
                confirmation = getpass.getpass("Confirm owner password: ")
            if password != confirmation:
                raise ValueError("Passwords differ")
            initialize(path, password)
            print("Owner initialized.")
        else:
            OwnerAuth(path).revoke()
            print("All sessions revoked.")
    except (ValueError, OSError, sqlite3.Error, Problem, EOFError, getpass.GetPassWarning):
        raise SystemExit("Owner operation failed. Check initialization, password length and state directory permissions.") from None


if __name__ == "__main__":
    main()
