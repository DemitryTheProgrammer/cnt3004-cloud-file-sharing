"""Command-line client and reusable connection API.

Interactive shell::

    python -m client.client --host 34.0.0.1 --user alice

One-shot command (useful in scripts)::

    python -m client.client --user alice upload report.pdf docs/report.pdf

The password is read from ``FS_PASSWORD`` if set, otherwise prompted for.
"""

from __future__ import annotations

import argparse
import cmd
import getpass
import os
import shlex
import socket
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from typing_extensions import Self

from analysis.metrics import MetricsRecorder
from analysis.report import main as generate_report
from client.transfers import ProgressBar, ProgressCallback, format_bytes, receive_file, send_file, sha256_file
from common.config import load_config
from common.protocol import (
    DEFAULT_CHUNK_SIZE,
    Command,
    ProtocolError,
    Status,
    SubfolderAction,
    recv_message,
    request,
    send_message,
)


class ClientError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"[{status}] {message}")
        self.status = status
        self.message = message


class FileShareClient:
    """Blocking client for one server connection. Usable as a context manager."""

    def __init__(self, host: str, port: int, timeout: float = 60.0, show_progress: bool = False):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.show_progress = show_progress
        self.sock: socket.socket | None = None
        self.chunk_size = DEFAULT_CHUNK_SIZE
        self.user: str | None = None
        self.recorder = MetricsRecorder("results/raw", source="client")

    # ------------------------------------------------------------ connection
    def connect(self) -> FileShareClient:
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        welcome = self._expect_ok(recv_message(self.sock))
        self.chunk_size = int(welcome.get("chunk_size", DEFAULT_CHUNK_SIZE))
        return self

    def close(self) -> None:
        if self.sock is None:
            return
        try:
            send_message(self.sock, request(Command.QUIT))
            recv_message(self.sock)
        except (OSError, ProtocolError):
            pass
        finally:
            self.sock.close()
            self.sock = None

    def __enter__(self) -> Self:
        return self.connect() if self.sock is None else self

    def __exit__(self, *exc) -> None:
        self.close()

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _expect_ok(msg: dict[str, Any], *allowed: Status) -> dict[str, Any]:
        ok = {Status.OK, *allowed}
        if msg.get("status") not in ok:
            raise ClientError(msg.get("status", 0), msg.get("message", "unknown error"))
        return msg

    def _call(self, message: dict[str, Any]) -> dict[str, Any]:
        if self.sock is None:
            raise ClientError(0, "not connected")
        send_message(self.sock, message)
        return self._expect_ok(recv_message(self.sock))

    def _progress(self, label: str):
        return ProgressBar(label) if self.show_progress else None

    # -------------------------------------------------------------- commands
    def login(self, username: str, password: str) -> None:
        self._call(request(Command.AUTH, username=username, password=password))
        self.user = username

    def register(self, username: str, password: str, code: str = "") -> None:
        """Create a new account and log in as it.

        ``code`` is the server's invite code, if it requires one.
        """
        self._call(request(Command.REGISTER, username=username, password=password, code=code))
        self.user = username

    def upload(
        self,
        local: str | Path,
        remote: str | None = None,
        overwrite: bool = False,
        progress: ProgressCallback | None = None,
    ) -> dict:
        """Upload ``local``; ``progress(done, total)`` overrides the terminal progress bar."""
        local = Path(local)
        if not local.is_file():
            raise ClientError(Status.NOT_FOUND, f"local file not found: {local}")
        remote = remote or local.name
        size = local.stat().st_size
        digest = sha256_file(local, self.chunk_size)
        send_message(
            self.sock,
            request(Command.UPLOAD, path=remote, size=size, sha256=digest, overwrite=overwrite),
        )
        self._expect_ok(recv_message(self.sock), Status.READY)
        start = time.perf_counter()
        send_file(self.sock, local, size, self.chunk_size, progress or self._progress(f"up   {local.name}"))
        result = self._expect_ok(recv_message(self.sock))
        result["elapsed"] = time.perf_counter() - start
        self.recorder.record(
            session=f"{self.host}:{self.port}",
            user=self.user or "",
            command="UPLOAD",
            status=200,
            num_bytes=size,
            duration_s=result["elapsed"],
            active_clients=1,
            note=remote,
        )
        return result

    def download(
        self,
        remote: str,
        local: str | Path | None = None,
        progress: ProgressCallback | None = None,
    ) -> dict:
        """Download ``remote``; ``progress(done, total)`` overrides the terminal progress bar."""
        local = Path(local) if local else Path(Path(remote).name)
        if local.is_dir():
            local = local / Path(remote).name
        start = time.perf_counter()
        header = self._call(request(Command.DOWNLOAD, path=remote))
        size = int(header["size"])
        digest = receive_file(self.sock, local, size, self.chunk_size,
                              progress or self._progress(f"down {Path(remote).name}"))
        trailer = self._expect_ok(recv_message(self.sock))
        if trailer.get("sha256") != digest:
            local.unlink(missing_ok=True)
            raise ClientError(Status.CHECKSUM_MISMATCH, "downloaded file failed SHA-256 check")
        elapsed = time.perf_counter() - start
        self.recorder.record(
            session=f"{self.host}:{self.port}",
            user=self.user or "",
            command="DOWNLOAD",
            status=200,
            num_bytes=size,
            duration_s=elapsed,
            active_clients=1,
            note=remote,
        )
        return {"size": size, "sha256": digest, "path": str(local),
                "elapsed": elapsed}

    def delete(self, remote: str) -> None:
        self._call(request(Command.DELETE, path=remote))

    def send(self, remote: str, to: str) -> dict:
        """Send one of your files to another user.

        The server copies it into their ``Received/from-<you>/`` folder; you keep
        the original. Returns the server's reply, including ``saved_as`` (the
        copy's path in the recipient's files).
        """
        return self._call(request(Command.SEND, path=remote, to=to))

    def list_dir(self, remote: str = "") -> list[dict]:
        return self._call(request(Command.DIR, path=remote))["entries"]

    def mkdir(self, remote: str) -> None:
        self._call(request(Command.SUBFOLDER, action=SubfolderAction.CREATE.value, path=remote))

    def rmdir(self, remote: str, recursive: bool = False) -> None:
        self._call(request(Command.SUBFOLDER, action=SubfolderAction.DELETE.value,
                           path=remote, recursive=recursive))


# ---------------------------------------------------------------------- CLI
class Shell(cmd.Cmd):
    intro = "Connected. Type 'help' for commands, 'quit' to exit."

    def __init__(self, client: FileShareClient):
        super().__init__()
        self.client = client
        self.prompt = f"{client.user}@{client.host}> "

    def _run(self, fn, *args):
        """Run a client call; returns its result (True if it returns None) or None on error."""
        try:
            result = fn(*args)
            return True if result is None else result
        except ClientError as exc:
            print(f"error: {exc}")
        except (OSError, ProtocolError) as exc:
            print(f"connection error: {exc}")
        return None

    @staticmethod
    def _args(line: str) -> list[str]:
        return shlex.split(line)

    def do_upload(self, line):
        """upload <local> [remote] [--overwrite]  Upload a file."""
        args = self._args(line)
        overwrite = "--overwrite" in args
        args = [a for a in args if a != "--overwrite"]
        if not args:
            return print("usage: upload <local> [remote] [--overwrite]")
        res = self._run(self.client.upload, args[0], args[1] if len(args) > 1 else None, overwrite)
        if res:
            print(f"uploaded {format_bytes(res['size'])} in {res['elapsed']:.2f}s")

    def do_download(self, line):
        """download <remote> [local]  Download a file."""
        args = self._args(line)
        if not args:
            return print("usage: download <remote> [local]")
        res = self._run(self.client.download, args[0], args[1] if len(args) > 1 else None)
        if res:
            print(f"saved {res['path']} ({format_bytes(res['size'])}, {res['elapsed']:.2f}s)")

    def do_delete(self, line):
        """delete <remote>  Delete a file."""
        args = self._args(line)
        if args and self._run(self.client.delete, args[0]):
            print("deleted")

    def do_send(self, line):
        """send <remote> <username>  Send one of your files to another user."""
        args = self._args(line)
        if len(args) != 2:
            return print("usage: send <remote> <username>")
        res = self._run(self.client.send, args[0], args[1])
        if res:
            print(f"sent to {res['to']}; they'll find it at {res['saved_as']}")

    def do_dir(self, line):
        """dir [folder]  List a folder (default: your home)."""
        args = self._args(line)
        entries = self._run(self.client.list_dir, args[0] if args else "")
        if entries is None:
            return
        if not entries:
            print("(empty)")
        for e in entries:
            kind = "<DIR>" if e["type"] == "dir" else format_bytes(e["size"])
            print(f"{kind:>12}  {time.strftime('%Y-%m-%d %H:%M', time.localtime(e['modified']))}  {e['name']}")

    do_ls = do_dir

    def do_mkdir(self, line):
        """mkdir <folder>  Create a subfolder."""
        args = self._args(line)
        if args and self._run(self.client.mkdir, args[0]):
            print("created")

    def do_rmdir(self, line):
        """rmdir <folder> [-r]  Delete a subfolder (-r for non-empty)."""
        args = self._args(line)
        recursive = "-r" in args
        args = [a for a in args if a != "-r"]
        if args and self._run(self.client.rmdir, args[0], recursive):
            print("deleted")

    def do_report(self, line):
        """report  Generate summary CSV and charts from collected client metrics."""
        old_argv = sys.argv
        try:
            sys.argv = ["report.py", self.client.recorder.path, "--out", "results", "--source", "client"]
            generate_report()
        finally:
            sys.argv = old_argv

    def do_quit(self, line):
        """quit  Disconnect and exit."""
        return True

    do_exit = do_quit
    do_EOF = do_quit

    def emptyline(self):
        pass


def main(argv: list[str] | None = None) -> int:
    cfg = load_config()
    parser = argparse.ArgumentParser(description="File-sharing client")
    parser.add_argument("--host", default=cfg.server_host or None,
                        help="server address (default: the central server, %(default)s)")
    parser.add_argument("--port", type=int, default=cfg.port)
    parser.add_argument("--user", "-u", default=os.environ.get("FS_USERNAME"))
    parser.add_argument("--register", action="store_true",
                        help="create a new account (asks for the password twice, and an invite code if needed)")
    parser.add_argument("command", nargs=argparse.REMAINDER,
                        help="optional one-shot command, e.g. 'upload file.txt'")
    args = parser.parse_args(argv)
    if not args.host:
        parser.error("no server address: pass --host, or set CENTRAL_SERVER_HOST in common/config.py")

    user = args.user or input("Username: ")
    if args.register:
        password = getpass.getpass("Choose a password: ")
        if getpass.getpass("Type it again: ") != password:
            print("the passwords don't match", file=sys.stderr)
            return 1
        code = os.environ.get("FS_INVITE_CODE") or input("Invite code (press Enter if you weren't given one): ")
    else:
        password = os.environ.get("FS_PASSWORD") or getpass.getpass("Password: ")
    client = FileShareClient(args.host, args.port, timeout=cfg.socket_timeout, show_progress=True)
    try:
        client.connect()
        if args.register:
            client.register(user, password, code)
            print(f"account {user!r} created")
        else:
            client.login(user, password)
    except (OSError, ProtocolError, ClientError) as exc:
        action = "could not create the account" if args.register else "could not connect"
        print(f"{action}: {exc}", file=sys.stderr)
        return 1
    shell = Shell(client)
    try:
        if args.command:
            shell.onecmd(shlex.join(args.command))
        else:
            shell.cmdloop()
    except KeyboardInterrupt:
        print()
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
