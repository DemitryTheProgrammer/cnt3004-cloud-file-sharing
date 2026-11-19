"""File operations performed on behalf of authenticated users.

Each user gets an isolated home directory under ``storage_dir``. All client
paths are relative to that home and are resolved so that ``..`` or absolute
paths can never escape it.

Concurrency rules:
* Uploads stream into a hidden temporary file and are moved into place with
  an atomic ``os.replace`` only after size and SHA-256 are verified, so
  readers never observe a half-written file.
* A per-path lock prevents two clients from uploading or deleting the same
  path at once; the loser receives ``CONFLICT`` instead of blocking.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from common.protocol import Status

TEMP_PREFIX = ".upload-"


class FileManagerError(Exception):
    def __init__(self, status: Status, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class _PathLocks:
    """Registry of non-blocking locks keyed by absolute path."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._held: set[Path] = set()

    def try_acquire(self, path: Path) -> bool:
        with self._guard:
            if path in self._held:
                return False
            self._held.add(path)
            return True

    def release(self, path: Path) -> None:
        with self._guard:
            self._held.discard(path)


@dataclass
class UploadHandle:
    """An in-progress upload. Call :meth:`write` per chunk, then :meth:`commit` or :meth:`abort`."""

    manager: FileManager
    target: Path
    expected_size: int
    temp: Path
    _fh: object = field(default=None, repr=False)
    _hasher: object = field(default_factory=hashlib.sha256, repr=False)
    received: int = 0
    _closed: bool = False

    def __post_init__(self) -> None:
        # Closed in commit()/abort(); the handle must outlive this method.
        self._fh = open(self.temp, "wb")  # noqa: SIM115

    def write(self, chunk: bytes) -> None:
        if self.received + len(chunk) > self.expected_size:
            raise FileManagerError(Status.BAD_REQUEST, "received more bytes than announced")
        self._fh.write(chunk)
        self._hasher.update(chunk)
        self.received += len(chunk)

    def commit(self, expected_sha256: str | None = None) -> str:
        """Verify and atomically publish the file; returns its SHA-256."""
        try:
            self._fh.close()
            if self.received != self.expected_size:
                raise FileManagerError(
                    Status.BAD_REQUEST, f"expected {self.expected_size} bytes, got {self.received}"
                )
            digest = self._hasher.hexdigest()
            if expected_sha256 and expected_sha256.lower() != digest:
                raise FileManagerError(Status.CHECKSUM_MISMATCH, "SHA-256 mismatch; upload discarded")
            os.replace(self.temp, self.target)
            return digest
        except BaseException:
            self.temp.unlink(missing_ok=True)
            raise
        finally:
            self._finish()

    def abort(self) -> None:
        if self._closed:
            return
        try:
            self._fh.close()
        finally:
            self.temp.unlink(missing_ok=True)
            self._finish()

    def _finish(self) -> None:
        if not self._closed:
            self._closed = True
            self.manager._locks.release(self.target)


class FileManager:
    def __init__(self, storage_dir: Path, max_file_size: int):
        self.root = Path(storage_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_file_size = max_file_size
        self._locks = _PathLocks()

    # ----------------------------------------------------------------- paths
    def home(self, username: str) -> Path:
        home = self.root / username
        home.mkdir(parents=True, exist_ok=True)
        return home

    def resolve(self, username: str, rel_path: str, allow_root: bool = False) -> Path:
        """Map a client-supplied path to an absolute path inside the user's home."""
        if not isinstance(rel_path, str) or "\x00" in rel_path:
            raise FileManagerError(Status.BAD_REQUEST, "invalid path")
        parts = PurePosixPath(rel_path.replace("\\", "/")).parts
        if parts and parts[0] == "/":
            parts = parts[1:]
        if any(p == ".." for p in parts):
            raise FileManagerError(Status.BAD_REQUEST, "'..' is not allowed in paths")
        if any(p.startswith(TEMP_PREFIX) for p in parts):
            raise FileManagerError(Status.BAD_REQUEST, "reserved file name")
        home = self.home(username)
        target = home.joinpath(*parts).resolve() if parts else home
        if target != home and home not in target.parents:
            raise FileManagerError(Status.BAD_REQUEST, "path escapes user directory")
        if target == home and not allow_root:
            raise FileManagerError(Status.BAD_REQUEST, "a file or folder name is required")
        return target

    # ---------------------------------------------------------------- upload
    def begin_upload(self, username: str, rel_path: str, size: int, overwrite: bool = False) -> UploadHandle:
        if not isinstance(size, int) or size < 0:
            raise FileManagerError(Status.BAD_REQUEST, "size must be a non-negative integer")
        if size > self.max_file_size:
            raise FileManagerError(Status.TOO_LARGE, f"file exceeds limit of {self.max_file_size} bytes")
        target = self.resolve(username, rel_path)
        if not target.parent.is_dir():
            raise FileManagerError(Status.NOT_FOUND, "parent folder does not exist")
        if target.is_dir():
            raise FileManagerError(Status.CONFLICT, "a folder with that name exists")
        if target.exists() and not overwrite:
            raise FileManagerError(Status.CONFLICT, "file already exists (use overwrite)")
        if not self._locks.try_acquire(target):
            raise FileManagerError(Status.CONFLICT, "file is busy with another operation")
        temp = target.parent / f"{TEMP_PREFIX}{uuid.uuid4().hex}"
        try:
            return UploadHandle(self, target, size, temp)
        except OSError as exc:
            self._locks.release(target)
            raise FileManagerError(Status.SERVER_ERROR, f"cannot create file: {exc}") from exc

    # -------------------------------------------------------------- download
    def open_download(self, username: str, rel_path: str) -> tuple[Path, int]:
        target = self.resolve(username, rel_path)
        if not target.is_file():
            raise FileManagerError(Status.NOT_FOUND, "file not found")
        return target, target.stat().st_size

    # ---------------------------------------------------------------- delete
    def delete_file(self, username: str, rel_path: str) -> None:
        target = self.resolve(username, rel_path)
        if not target.is_file():
            raise FileManagerError(Status.NOT_FOUND, "file not found")
        if not self._locks.try_acquire(target):
            raise FileManagerError(Status.CONFLICT, "file is busy with another operation")
        try:
            target.unlink()
        finally:
            self._locks.release(target)

    # ------------------------------------------------------------- directory
    def list_dir(self, username: str, rel_path: str = "") -> list[dict]:
        target = self.resolve(username, rel_path, allow_root=True)
        if not target.is_dir():
            raise FileManagerError(Status.NOT_FOUND, "folder not found")
        entries = []
        for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if entry.name.startswith(TEMP_PREFIX):
                continue
            stat = entry.stat()
            entries.append(
                {
                    "name": entry.name,
                    "type": "dir" if entry.is_dir() else "file",
                    "size": 0 if entry.is_dir() else stat.st_size,
                    "modified": int(stat.st_mtime),
                }
            )
        return entries

    def create_subfolder(self, username: str, rel_path: str) -> None:
        target = self.resolve(username, rel_path)
        if target.exists():
            raise FileManagerError(Status.CONFLICT, "path already exists")
        if not target.parent.is_dir():
            raise FileManagerError(Status.NOT_FOUND, "parent folder does not exist")
        target.mkdir()

    def delete_subfolder(self, username: str, rel_path: str, recursive: bool = False) -> None:
        target = self.resolve(username, rel_path)
        if not target.is_dir():
            raise FileManagerError(Status.NOT_FOUND, "folder not found")
        if recursive:
            shutil.rmtree(target)
        elif any(target.iterdir()):
            raise FileManagerError(Status.CONFLICT, "folder is not empty (use recursive)")
        else:
            target.rmdir()
