"""Chunked file transfer helpers with a terminal progress bar."""

from __future__ import annotations

import hashlib
import os
import socket
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from common.protocol import DEFAULT_CHUNK_SIZE, ConnectionClosed

ProgressCallback = Callable[[int, int], None]


def sha256_file(path: Path, chunk_size: int = DEFAULT_CHUNK_SIZE) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest()


def format_bytes(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if abs(n) < 1024 or unit == "GiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} GiB"


class ProgressBar:
    """Callable ``(done, total)`` progress renderer, redrawn at most ~10x/second."""

    def __init__(self, label: str, stream: TextIO = sys.stderr, width: int = 30, enabled: bool = True):
        self.label = label
        self.stream = stream
        self.width = width
        self.enabled = enabled and stream.isatty() if hasattr(stream, "isatty") else enabled
        self.start = time.perf_counter()
        self._last_draw = 0.0

    def __call__(self, done: int, total: int) -> None:
        if not self.enabled:
            return
        now = time.perf_counter()
        if done < total and now - self._last_draw < 0.1:
            return
        self._last_draw = now
        frac = done / total if total else 1.0
        filled = int(self.width * frac)
        rate = done / max(now - self.start, 1e-9)
        bar = "#" * filled + "-" * (self.width - filled)
        self.stream.write(
            f"\r{self.label} [{bar}] {frac:6.1%} {format_bytes(done)}/{format_bytes(total)} "
            f"{format_bytes(rate)}/s"
        )
        if done >= total:
            self.stream.write("\n")
        self.stream.flush()


def send_file(
    sock: socket.socket,
    path: Path,
    size: int,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    progress: ProgressCallback | None = None,
) -> int:
    """Stream exactly ``size`` bytes of ``path`` to ``sock``; returns bytes sent."""
    sent = 0
    with open(path, "rb") as fh:
        while sent < size:
            chunk = fh.read(min(chunk_size, size - sent))
            if not chunk:
                raise OSError(f"{path} shrank during upload ({sent}/{size} bytes)")
            sock.sendall(chunk)
            sent += len(chunk)
            if progress:
                progress(sent, size)
    if progress and size == 0:
        progress(0, 0)
    return sent


def receive_file(
    sock: socket.socket,
    dest: Path,
    size: int,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    progress: ProgressCallback | None = None,
) -> str:
    """Receive ``size`` bytes into ``dest`` (atomically); returns the SHA-256."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.part")
    hasher = hashlib.sha256()
    received = 0
    try:
        with open(tmp, "wb") as fh:
            while received < size:
                chunk = sock.recv(min(chunk_size, size - received))
                if not chunk:
                    raise ConnectionClosed(f"connection closed after {received}/{size} bytes")
                fh.write(chunk)
                hasher.update(chunk)
                received += len(chunk)
                if progress:
                    progress(received, size)
        if progress and size == 0:
            progress(0, 0)
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return hasher.hexdigest()
