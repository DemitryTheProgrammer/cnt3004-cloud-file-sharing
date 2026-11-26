"""Shared wire protocol for the client and server.

Every control message is a JSON object framed with a 4-byte big-endian
length prefix. File contents are never embedded in JSON: when a message
announces ``size`` bytes of file data, exactly that many raw bytes follow
the header on the same socket. See ``docs/protocol.md`` for the full
specification.
"""

from __future__ import annotations

import json
import re
import socket
import struct
from enum import Enum, IntEnum
from typing import Any

PROTOCOL_VERSION = 1
HEADER_PREFIX = struct.Struct("!I")
MAX_HEADER_BYTES = 64 * 1024
DEFAULT_CHUNK_SIZE = 64 * 1024

# Account rules, checked by the server and (for instant feedback) by clients.
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
MIN_PASSWORD_LENGTH = 8


class Command(str, Enum):
    """Commands a client may send."""

    AUTH = "AUTH"
    REGISTER = "REGISTER"
    UPLOAD = "UPLOAD"
    DOWNLOAD = "DOWNLOAD"
    DELETE = "DELETE"
    SEND = "SEND"
    DIR = "DIR"
    SUBFOLDER = "SUBFOLDER"
    QUIT = "QUIT"


class SubfolderAction(str, Enum):
    CREATE = "create"
    DELETE = "delete"


class Status(IntEnum):
    """Response status codes (loosely modelled on HTTP)."""

    OK = 200
    READY = 100  # server is ready to receive upload bytes
    BAD_REQUEST = 400
    AUTH_FAILED = 401
    AUTH_REQUIRED = 403
    NOT_FOUND = 404
    REGISTRATION_CLOSED = 405
    CONFLICT = 409
    TOO_LARGE = 413
    CHECKSUM_MISMATCH = 422
    SERVER_ERROR = 500


class ProtocolError(Exception):
    """Raised when a peer violates the framing rules or disconnects."""


class ConnectionClosed(ProtocolError):
    """Raised when the peer closes the socket mid-message."""


def encode_message(message: dict[str, Any]) -> bytes:
    """Serialize a message into its framed wire form."""
    body = json.dumps(message, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_HEADER_BYTES:
        raise ProtocolError(f"header too large: {len(body)} bytes")
    return HEADER_PREFIX.pack(len(body)) + body


def decode_body(body: bytes) -> dict[str, Any]:
    try:
        message = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"malformed header: {exc}") from exc
    if not isinstance(message, dict):
        raise ProtocolError("header must be a JSON object")
    return message


def recv_exact(sock: socket.socket, n: int) -> bytes:
    """Read exactly ``n`` bytes or raise :class:`ConnectionClosed`."""
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(min(n - len(buf), DEFAULT_CHUNK_SIZE))
        if not chunk:
            raise ConnectionClosed(f"connection closed after {len(buf)}/{n} bytes")
        buf.extend(chunk)
    return bytes(buf)


def send_message(sock: socket.socket, message: dict[str, Any]) -> None:
    sock.sendall(encode_message(message))


def recv_message(sock: socket.socket) -> dict[str, Any]:
    (length,) = HEADER_PREFIX.unpack(recv_exact(sock, HEADER_PREFIX.size))
    if length > MAX_HEADER_BYTES:
        raise ProtocolError(f"announced header too large: {length} bytes")
    return decode_body(recv_exact(sock, length))


def request(command: Command, **fields: Any) -> dict[str, Any]:
    """Build a client request message."""
    return {"cmd": command.value, **fields}


def response(status: Status, message: str = "", **fields: Any) -> dict[str, Any]:
    """Build a server response message."""
    return {"status": int(status), "message": message or status.name, **fields}


def is_ok(message: dict[str, Any]) -> bool:
    return message.get("status") == Status.OK
