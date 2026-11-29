"""Multithreaded file-sharing server.

The main thread accepts TCP connections; each accepted client is served by
its own daemon thread (thread-per-connection). A bounded semaphore caps the
number of simultaneous clients at ``FS_MAX_CLIENTS``.

Run with::

    python -m server.server            # uses .env / environment
    python -m server.server --port 6000
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import logging
import socket
import sys
import threading
import time
import uuid
from typing import Any

from analysis.metrics import MetricsRecorder
from analysis.report import main as generate_report
from common.config import Config, load_config
from common.protocol import (
    PROTOCOL_VERSION,
    Command,
    ConnectionClosed,
    ProtocolError,
    Status,
    SubfolderAction,
    recv_message,
    response,
    send_message,
)
from server.auth import UserExistsError, UserStore
from server.file_manager import FileManager, FileManagerError

log = logging.getLogger("fileshare.server")

MAX_AUTH_ATTEMPTS = 3


class ClientHandler(threading.Thread):
    """Serves one connected client until it quits or disconnects."""

    def __init__(self, server: FileShareServer, conn: socket.socket, addr: tuple):
        super().__init__(daemon=True, name=f"client-{addr[0]}:{addr[1]}")
        self.server = server
        self.conn = conn
        self.addr = addr
        self.session = uuid.uuid4().hex[:8]
        self.user: str | None = None
        self.failed_auth = 0
        self.registered = False

    # ------------------------------------------------------------------ loop
    def run(self) -> None:
        cfg = self.server.config
        metrics = self.server.metrics
        metrics.client_connected()
        log.info("[%s] connected from %s:%s", self.session, *self.addr)
        try:
            self.conn.settimeout(cfg.socket_timeout)
            send_message(
                self.conn,
                response(Status.OK, "welcome", version=PROTOCOL_VERSION, chunk_size=cfg.chunk_size),
            )
            while True:
                msg = recv_message(self.conn)
                if not self.dispatch(msg):
                    break
        except ConnectionClosed:
            log.info("[%s] client disconnected", self.session)
        except (socket.timeout, TimeoutError):
            log.info("[%s] idle timeout", self.session)
        except (ProtocolError, OSError) as exc:
            log.warning("[%s] connection error: %s", self.session, exc)
        finally:
            metrics.client_disconnected()
            try:
                self.conn.close()
            finally:
                self.server.release_slot()
            log.info("[%s] closed (user=%s)", self.session, self.user)

    def dispatch(self, msg: dict[str, Any]) -> bool:
        """Handle one request. Returns ``False`` when the connection should close."""
        raw_cmd = msg.get("cmd")
        try:
            cmd = Command(raw_cmd)
        except ValueError:
            send_message(self.conn, response(Status.BAD_REQUEST, f"unknown command {raw_cmd!r}"))
            return True

        if cmd is Command.QUIT:
            send_message(self.conn, response(Status.OK, "goodbye"))
            return False
        if cmd is Command.AUTH:
            return self.handle_auth(msg)
        if cmd is Command.REGISTER:
            return self.handle_register(msg)
        if self.user is None:
            send_message(self.conn, response(Status.AUTH_REQUIRED, "log in first"))
            return True

        handler = {
            Command.UPLOAD: self.handle_upload,
            Command.DOWNLOAD: self.handle_download,
            Command.DELETE: self.handle_delete,
            Command.SEND: self.handle_send,
            Command.DIR: self.handle_dir,
            Command.SUBFOLDER: self.handle_subfolder,
        }[cmd]
        num_bytes, status = 0, Status.SERVER_ERROR
        start = time.perf_counter()
        try:
            num_bytes, status = handler(msg)
        except FileManagerError as exc:
            status = exc.status
            send_message(self.conn, response(exc.status, exc.message))
        except (ProtocolError, OSError):
            raise
        except Exception:  # keep the thread alive on unexpected bugs
            log.exception("[%s] error handling %s", self.session, cmd.value)
            send_message(self.conn, response(Status.SERVER_ERROR, "internal server error"))
        elapsed = time.perf_counter() - start
        self.server.metrics.record(
            self.session,
            self.user,
            cmd.value,
            int(status),
            num_bytes,
            elapsed,
        )
        log.info("[%s] %s %s -> %s (%d bytes, %.3fs)", self.session, self.user, cmd.value,
                 int(status), num_bytes, elapsed)
        return True

    # -------------------------------------------------------------- commands
    def handle_auth(self, msg: dict) -> bool:
        username, password = str(msg.get("username", "")), str(msg.get("password", ""))
        if self.server.users.authenticate(username, password):
            self.user = username
            self.server.files.home(username)
            send_message(self.conn, response(Status.OK, f"logged in as {username}"))
            log.info("[%s] authenticated as %s", self.session, username)
            return True
        self.failed_auth += 1
        log.warning("[%s] failed login for %r (%d/%d)", self.session, username,
                    self.failed_auth, MAX_AUTH_ATTEMPTS)
        send_message(self.conn, response(Status.AUTH_FAILED, "invalid username or password"))
        return self.failed_auth < MAX_AUTH_ATTEMPTS

    def handle_register(self, msg: dict) -> bool:
        """Create an account and log in as it. Allowed once per connection, before logging in."""
        cfg = self.server.config
        username, password = str(msg.get("username", "")).strip(), str(msg.get("password", ""))
        if not cfg.allow_registration:
            send_message(self.conn, response(Status.REGISTRATION_CLOSED,
                                             "this server does not allow creating accounts; ask the admin"))
            return True
        if self.user is not None or self.registered:
            send_message(self.conn, response(Status.BAD_REQUEST, "log out before creating another account"))
            return True
        if cfg.registration_code and not hmac.compare_digest(
                str(msg.get("code", "")).encode(), cfg.registration_code.encode()):
            # A wrong invite code counts as a failed login attempt, to limit guessing.
            self.failed_auth += 1
            log.warning("[%s] registration with wrong invite code for %r (%d/%d)", self.session, username,
                        self.failed_auth, MAX_AUTH_ATTEMPTS)
            send_message(self.conn, response(Status.AUTH_FAILED, "invalid invite code"))
            return self.failed_auth < MAX_AUTH_ATTEMPTS
        try:
            self.server.users.create_user(username, password)
        except UserExistsError as exc:
            send_message(self.conn, response(Status.CONFLICT, str(exc)))
            return True
        except ValueError as exc:
            send_message(self.conn, response(Status.BAD_REQUEST, str(exc)))
            return True
        self.registered = True
        self.user = username
        self.server.files.home(username)
        log.info("[%s] created account %s", self.session, username)
        send_message(self.conn, response(Status.OK, f"account created; logged in as {username}"))
        return True

    def handle_upload(self, msg: dict) -> tuple[int, Status]:
        size = msg.get("size")
        upload = self.server.files.begin_upload(
            self.user, msg.get("path", ""), size, overwrite=bool(msg.get("overwrite"))
        )
        chunk_size = self.server.config.chunk_size
        try:
            send_message(self.conn, response(Status.READY, "send data"))
            remaining = size
            while remaining:
                chunk = self.conn.recv(min(chunk_size, remaining))
                if not chunk:
                    raise ConnectionClosed("client closed connection during upload")
                upload.write(chunk)
                remaining -= len(chunk)
            digest = upload.commit(msg.get("sha256"))
        except BaseException:
            upload.abort()
            raise
        send_message(self.conn, response(Status.OK, "upload complete", size=size, sha256=digest))
        return size, Status.OK

    def handle_download(self, msg: dict) -> tuple[int, Status]:
        path, size = self.server.files.open_download(self.user, msg.get("path", ""))
        chunk_size = self.server.config.chunk_size
        hasher = hashlib.sha256()
        sent = 0
        with open(path, "rb") as fh:
            # Header first so the client knows how many raw bytes follow.
            send_message(self.conn, response(Status.OK, "sending", size=size))
            while sent < size:
                chunk = fh.read(min(chunk_size, size - sent))
                if not chunk:
                    raise ConnectionClosed("file shrank during download")
                self.conn.sendall(chunk)
                hasher.update(chunk)
                sent += len(chunk)
        # Trailer carries the checksum so the file is only read once.
        send_message(self.conn, response(Status.OK, "download complete", sha256=hasher.hexdigest()))
        return sent, Status.OK

    def handle_delete(self, msg: dict) -> tuple[int, Status]:
        self.server.files.delete_file(self.user, msg.get("path", ""))
        send_message(self.conn, response(Status.OK, "deleted"))
        return 0, Status.OK

    def handle_send(self, msg: dict) -> tuple[int, Status]:
        recipient = str(msg.get("to", "")).strip()
        if not recipient:
            send_message(self.conn, response(Status.BAD_REQUEST, "say who to send the file to"))
            return 0, Status.BAD_REQUEST
        if recipient == self.user:
            send_message(self.conn, response(Status.BAD_REQUEST, "you can't send a file to yourself"))
            return 0, Status.BAD_REQUEST
        if not self.server.users.exists(recipient):
            send_message(self.conn, response(Status.NOT_FOUND, f"there is no user named {recipient!r}"))
            return 0, Status.NOT_FOUND
        saved_as, size = self.server.files.send_file(self.user, msg.get("path", ""), recipient)
        log.info("[%s] %s sent %s to %s", self.session, self.user, saved_as, recipient)
        send_message(self.conn, response(Status.OK, f"sent to {recipient}", to=recipient, saved_as=saved_as,
                                         size=size))
        return size, Status.OK

    def handle_dir(self, msg: dict) -> tuple[int, Status]:
        entries = self.server.files.list_dir(self.user, msg.get("path", ""))
        send_message(self.conn, response(Status.OK, f"{len(entries)} entries", entries=entries))
        return 0, Status.OK

    def handle_subfolder(self, msg: dict) -> tuple[int, Status]:
        try:
            action = SubfolderAction(msg.get("action"))
        except ValueError:
            send_message(self.conn, response(Status.BAD_REQUEST, "action must be 'create' or 'delete'"))
            return 0, Status.BAD_REQUEST
        if action is SubfolderAction.CREATE:
            self.server.files.create_subfolder(self.user, msg.get("path", ""))
            send_message(self.conn, response(Status.OK, "folder created"))
        else:
            self.server.files.delete_subfolder(self.user, msg.get("path", ""), bool(msg.get("recursive")))
            send_message(self.conn, response(Status.OK, "folder deleted"))
        return 0, Status.OK


class FileShareServer:
    def __init__(self, config: Config, metrics: MetricsRecorder | None = None):
        self.config = config
        self.users = UserStore(config.users_file)
        self.files = FileManager(config.storage_dir, config.max_file_size)
        self.metrics = metrics if metrics is not None else MetricsRecorder("results/raw", source="server")
        self._slots = threading.BoundedSemaphore(config.max_clients)
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self.address: tuple[str, int] | None = None

    def bind(self) -> tuple[str, int]:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.config.host, self.config.port))
        sock.listen(self.config.max_clients * 2)
        sock.settimeout(0.5)  # lets serve_forever notice shutdown()
        self._sock = sock
        self.address = sock.getsockname()[:2]
        return self.address

    def release_slot(self) -> None:
        self._slots.release()

    def serve_forever(self) -> None:
        if self._sock is None:
            self.bind()
        log.info("listening on %s:%s (max %d clients); metrics -> %s",
                 *self.address, self.config.max_clients, self.metrics.path)
        while not self._stop.is_set():
            try:
                conn, addr = self._sock.accept()
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                if self._stop.is_set():
                    break
                raise
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if not self._slots.acquire(blocking=False):
                log.warning("rejecting %s:%s: server full", *addr)
                try:
                    send_message(conn, response(Status.SERVER_ERROR, "server busy, try again later"))
                finally:
                    conn.close()
                continue
            ClientHandler(self, conn, addr).start()

    def start_background(self) -> threading.Thread:
        """Bind and serve on a background thread (used by tests and scripts)."""
        self.bind()
        thread = threading.Thread(target=self.serve_forever, name="acceptor", daemon=True)
        thread.start()
        return thread

    def shutdown(self) -> None:
        self._stop.set()
        if self._sock is not None:
            self._sock.close()


def run_report(csv_path: str, out_dir: str = "results", source: str = "server") -> None:
    old_argv = sys.argv
    try:
        sys.argv = ["report.py", csv_path, "--out", out_dir, "--source", source]
        generate_report()
    finally:
        sys.argv = old_argv


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the file-sharing server")
    parser.add_argument("--host", help="override FS_HOST")
    parser.add_argument("--port", type=int, help="override FS_PORT")
    args = parser.parse_args(argv)

    config = load_config()
    overrides = {k: v for k, v in (("host", args.host), ("port", args.port)) if v is not None}
    if overrides:
        config = Config(**{**config.__dict__, **overrides}).validate()

    logging.basicConfig(
        level=config.log_level,
        format="%(asctime)s %(levelname)-7s %(threadName)s %(message)s",
    )
    server = FileShareServer(config)
    if not server.users.usernames():
        log.warning("no users defined in %s; add one with: python -m server.auth add <name>",
                    config.users_file)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("shutting down")
    finally:
        server.shutdown()
        run_report(server.metrics.path, out_dir="results", source="server")


if __name__ == "__main__":
    main()
