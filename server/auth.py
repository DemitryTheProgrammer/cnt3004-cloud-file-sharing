"""User authentication backed by salted PBKDF2-SHA256 password hashes.

Plaintext passwords are never stored. The users file is JSON::

    {"alice": {"salt": "<hex>", "hash": "<hex>", "iterations": 200000}}

Manage accounts from the command line::

    python -m server.auth add alice
    python -m server.auth remove alice
    python -m server.auth list
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import logging
import os
import sys
import threading
from pathlib import Path

from common.protocol import MIN_PASSWORD_LENGTH, USERNAME_RE

DEFAULT_ITERATIONS = 200_000

log = logging.getLogger("fileshare.auth")


def hash_password(password: str, salt: bytes | None = None, iterations: int = DEFAULT_ITERATIONS) -> dict:
    salt = salt if salt is not None else os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return {"salt": salt.hex(), "hash": digest.hex(), "iterations": iterations}


def verify_password(password: str, record: dict) -> bool:
    """Constant-time check of ``password`` against a stored record."""
    try:
        salt = bytes.fromhex(record["salt"])
        expected = bytes.fromhex(record["hash"])
        iterations = int(record["iterations"])
    except (KeyError, ValueError, TypeError):
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


class UserExistsError(ValueError):
    """Raised by :meth:`UserStore.create_user` when the username is taken."""


class UserStore:
    """Thread-safe access to the users file."""

    # Used when a username is unknown so failed logins take similar time.
    _DUMMY = hash_password("not-a-real-password", salt=b"\x00" * 16)

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._mtime_ns: int | None = self._stat_mtime()
        self._users: dict[str, dict] = self._load()

    def _stat_mtime(self) -> int | None:
        try:
            return self.path.stat().st_mtime_ns
        except FileNotFoundError:
            return None

    def _load(self) -> dict[str, dict]:
        if not self.path.exists():
            return {}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise TypeError(f"{self.path} must contain a JSON object")
        return data

    def _refresh(self) -> None:
        """Reload the users file if it changed on disk (caller holds the lock).

        Accounts added with ``python -m server.auth`` while the server is
        running then work immediately, without a restart.
        """
        mtime = self._stat_mtime()
        if mtime == self._mtime_ns:
            return
        try:
            self._users = self._load()
        except (OSError, ValueError, TypeError) as exc:
            log.warning("could not reload %s, keeping previous accounts: %s", self.path, exc)
            return
        self._mtime_ns = mtime
        log.info("reloaded %d account(s) from %s", len(self._users), self.path)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._users, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        self._mtime_ns = self._stat_mtime()

    @staticmethod
    def _validate(username: str, password: str) -> None:
        if not USERNAME_RE.fullmatch(username):
            raise ValueError("username must be 1-32 chars of letters, digits, '_', '.', '-'")
        if len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")

    def add_user(self, username: str, password: str) -> None:
        """Create a user, or reset the password of an existing one (admin command)."""
        self._validate(username, password)
        with self._lock:
            self._refresh()
            self._users[username] = hash_password(password)
            self._save()

    def create_user(self, username: str, password: str) -> None:
        """Create a new user; raise :class:`UserExistsError` if the name is taken.

        Used for self-registration, so it must never replace an existing
        account. The check and the save happen under one lock, so two clients
        registering the same name at once cannot both succeed.
        """
        self._validate(username, password)
        with self._lock:
            self._refresh()
            if username.lower() in {name.lower() for name in self._users}:
                raise UserExistsError(f"the username {username!r} is already taken")
            self._users[username] = hash_password(password)
            self._save()

    def remove_user(self, username: str) -> bool:
        with self._lock:
            self._refresh()
            if self._users.pop(username, None) is None:
                return False
            self._save()
            return True

    def exists(self, username: str) -> bool:
        with self._lock:
            self._refresh()
            return username in self._users

    def usernames(self) -> list[str]:
        with self._lock:
            self._refresh()
            return sorted(self._users)

    def authenticate(self, username: str, password: str) -> bool:
        with self._lock:
            self._refresh()
            record = self._users.get(username)
        if record is None:
            verify_password(password, self._DUMMY)
            return False
        return verify_password(password, record)


def main(argv: list[str] | None = None) -> int:
    from common.config import load_config

    parser = argparse.ArgumentParser(description="Manage file-sharing server accounts")
    sub = parser.add_subparsers(dest="action", required=True)
    add = sub.add_parser("add", help="create or reset a user")
    add.add_argument("username")
    add.add_argument("--password", help="omit to be prompted (recommended)")
    rm = sub.add_parser("remove", help="delete a user")
    rm.add_argument("username")
    sub.add_parser("list", help="list usernames")
    args = parser.parse_args(argv)

    store = UserStore(load_config().users_file)
    if args.action == "add":
        password = args.password or getpass.getpass(f"Password for {args.username}: ")
        try:
            store.add_user(args.username, password)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"saved user {args.username!r} to {store.path}")
    elif args.action == "remove":
        if not store.remove_user(args.username):
            print(f"no such user {args.username!r}", file=sys.stderr)
            return 1
        print(f"removed {args.username!r}")
    else:
        print("\n".join(store.usernames()) or "(no users)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
