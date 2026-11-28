"""Desktop client: log in, browse your files, upload and download.

Run with::

    python -m client.gui

Uses tkinter from the standard library. All network work runs on one
background thread (a FileShareClient connection must only be used by one
thread at a time), and results come back to the window through a queue,
so the window stays responsive during large transfers.
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any

from analysis.report import main as generate_report
from client.client import ClientError, FileShareClient
from client.transfers import format_bytes
from common.config import load_config
from common.protocol import MIN_PASSWORD_LENGTH, USERNAME_RE, ProtocolError

# Remembers the last username (never the password). The server address is not
# remembered: the app always starts on the central server (common/config.py).
SETTINGS_FILE = Path.home() / ".fileshare_client.json"


# ----------------------------------------------------------- pure helpers
def remote_join(folder: str, name: str) -> str:
    """Join a remote folder and a name using '/' (the protocol's separator)."""
    return str(PurePosixPath(folder) / name) if folder else name


def remote_parent(folder: str) -> str:
    """Parent of a remote folder; '' is the user's home folder."""
    parent = str(PurePosixPath(folder).parent)
    return "" if parent == "." else parent


def save_dialog_types(name: str) -> list[tuple[str, str]]:
    """File-type choices for the Save dialog, with the file's own type first.

    Without them, Windows (which hides known extensions by default) shows
    "report.pdf" as "report" and returns a path with no extension.
    """
    suffix = PurePosixPath(name).suffix
    types = [(f"{suffix[1:].upper()} file", f"*{suffix}")] if suffix else []
    return [*types, ("All files", "*.*")]


def keep_extension(chosen: str | Path, name: str) -> Path:
    """Put back the original file's extension if the Save dialog dropped it.

    ``report.pdf`` saved as ``report`` becomes ``report.pdf``, and
    ``backup.tar.gz`` saved as ``backup.tar`` becomes ``backup.tar.gz``. A
    different extension the user typed on purpose (``notes.txt``) is kept.
    """
    dest = Path(chosen)
    suffix = PurePosixPath(name).suffix
    if not suffix or dest.name.lower().endswith(suffix.lower()):
        return dest
    dropped_last = dest.name.lower() == PurePosixPath(name).stem.lower()
    if not dest.suffix or dropped_last:
        return dest.with_name(dest.name + suffix)
    return dest


def registration_problem(username: str, password: str, confirm: str) -> str | None:
    """Check the create-account form before contacting the server; None if it looks fine.

    The server checks the same rules again; this just gives instant feedback.
    """
    if not username:
        return "Choose a username."
    if not USERNAME_RE.fullmatch(username):
        return "Usernames are 1-32 letters, digits, '_', '.' or '-' (no spaces)."
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Passwords need at least {MIN_PASSWORD_LENGTH} characters."
    if password != confirm:
        return "The two passwords don't match."
    return None


def describe_error(exc: BaseException) -> str:
    if isinstance(exc, ClientError):
        return exc.message
    if isinstance(exc, ConnectionRefusedError):
        return "Connection refused. Is the server running, and is the port correct?"
    if isinstance(exc, (TimeoutError, OSError)) and "timed out" in str(exc):
        return "Connection timed out. Check the server address and the firewall rule."
    if isinstance(exc, ProtocolError):
        return f"Lost connection to the server ({exc})."
    return str(exc) or exc.__class__.__name__


def load_settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(settings: dict) -> None:
    try:
        SETTINGS_FILE.write_text(json.dumps(settings), encoding="utf-8")
    except OSError:
        pass


# ----------------------------------------------------------------- worker
class Worker:
    """Runs tasks one at a time on a background thread.

    ``submit(fn, on_done, on_error)``: ``fn`` runs on the worker thread; the
    callbacks run on the Tk thread via :meth:`poll`. ``busy`` is already
    False when a callback runs, so a callback can submit the next task.
    """

    def __init__(self) -> None:
        self._tasks: queue.Queue = queue.Queue()
        self._results: queue.Queue = queue.Queue()
        self._pending = 0  # only touched on the Tk thread
        threading.Thread(target=self._loop, name="gui-worker", daemon=True).start()

    @property
    def busy(self) -> bool:
        return self._pending > 0

    def submit(self, fn: Callable[[], Any], on_done: Callable[[Any], None],
               on_error: Callable[[BaseException], None]) -> None:
        self._pending += 1
        self._tasks.put((fn, on_done, on_error))

    def post(self, callback: Callable[[], None]) -> None:
        """Schedule ``callback`` on the Tk thread (safe to call from the worker)."""
        self._results.put((callback, (), False))

    def _loop(self) -> None:
        while True:
            fn, on_done, on_error = self._tasks.get()
            try:
                result = fn()
            except BaseException as exc:  # noqa: BLE001 - reported to the user
                self._results.put((on_error, (exc,), True))
            else:
                self._results.put((on_done, (result,), True))

    def poll(self) -> None:
        while True:
            try:
                callback, args, finished = self._results.get_nowait()
            except queue.Empty:
                return
            if finished:
                self._pending -= 1
            callback(*args)


# -------------------------------------------------------------------- app
class ClientApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.client: FileShareClient | None = None
        self.cwd = ""
        self.entries: dict[str, dict] = {}  # name -> entry from the server
        self.worker = Worker()
        self._last_progress = 0.0

        root.title("File Share")
        root.geometry("860x500")
        root.minsize(820, 360)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.login_frame = self._build_login()
        self.register_frame = self._build_register()
        self.main_frame = self._build_main()
        self.show_login()
        self._poll()

    # ------------------------------------------------------------- layout
    def _build_login(self) -> ttk.Frame:
        cfg = load_config()
        saved = load_settings()
        frame = ttk.Frame(self.root, padding=24)
        ttk.Label(frame, text="Connect to a file-sharing server", font=("TkDefaultFont", 13, "bold")).grid(
            row=0, column=0, columnspan=2, pady=(0, 16), sticky="w")

        self.host_var = tk.StringVar(value=cfg.server_host)
        self.port_var = tk.StringVar(value=str(cfg.port))
        self.user_var = tk.StringVar(value=saved.get("user") or os.environ.get("FS_USERNAME", ""))
        self.pass_var = tk.StringVar()

        fields = [("Server address", self.host_var, {}), ("Port", self.port_var, {}),
                  ("Username", self.user_var, {}), ("Password", self.pass_var, {"show": "•"})]
        for row, (label, var, opts) in enumerate(fields, start=1):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 12))
            entry = ttk.Entry(frame, textvariable=var, width=32, **opts)
            entry.grid(row=row, column=1, sticky="ew", pady=4)
            entry.bind("<Return>", lambda _e: self.connect())
            if label == "Password":
                self.pass_entry = entry

        buttons = ttk.Frame(frame)
        buttons.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        ttk.Button(buttons, text="Create account…", command=self.show_register).pack(side="left")
        self.connect_btn = ttk.Button(buttons, text="Connect", command=self.connect)
        self.connect_btn.pack(side="right")
        self.login_status = ttk.Label(frame, text="", foreground="#b00020", wraplength=360)
        self.login_status.grid(row=6, column=0, columnspan=2, sticky="w", pady=(12, 0))
        frame.columnconfigure(1, weight=1)
        return frame

    def _build_register(self) -> ttk.Frame:
        frame = ttk.Frame(self.root, padding=24)
        ttk.Label(frame, text="Create an account", font=("TkDefaultFont", 13, "bold")).grid(
            row=0, column=0, columnspan=2, pady=(0, 4), sticky="w")
        ttk.Label(frame, text=f"Usernames use letters, digits, '_', '.' or '-'. "
                              f"Passwords need at least {MIN_PASSWORD_LENGTH} characters.",
                  foreground="#555", wraplength=380).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 12))

        self.reg_user_var = tk.StringVar()
        self.reg_pass_var = tk.StringVar()
        self.reg_confirm_var = tk.StringVar()
        self.reg_code_var = tk.StringVar()
        fields = [("Username", self.reg_user_var, {}), ("Password", self.reg_pass_var, {"show": "•"}),
                  ("Confirm password", self.reg_confirm_var, {"show": "•"}),
                  ("Invite code", self.reg_code_var, {})]
        for row, (label, var, opts) in enumerate(fields, start=2):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 12))
            entry = ttk.Entry(frame, textvariable=var, width=32, **opts)
            entry.grid(row=row, column=1, sticky="ew", pady=4)
            entry.bind("<Return>", lambda _e: self.register())
            if label == "Username":
                self.reg_user_entry = entry
        ttk.Label(frame, text="Leave the invite code empty if you weren't given one.", foreground="#555").grid(
            row=6, column=1, sticky="w")

        buttons = ttk.Frame(frame)
        buttons.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        ttk.Button(buttons, text="Back to sign in", command=self.show_login).pack(side="left")
        self.register_btn = ttk.Button(buttons, text="Create account", command=self.register)
        self.register_btn.pack(side="right")
        self.register_status = ttk.Label(frame, text="", foreground="#b00020", wraplength=380)
        self.register_status.grid(row=8, column=0, columnspan=2, sticky="w", pady=(12, 0))
        frame.columnconfigure(1, weight=1)
        return frame

    def _build_main(self) -> ttk.Frame:
        frame = ttk.Frame(self.root, padding=8)

        bar = ttk.Frame(frame)
        bar.pack(fill="x")
        self.buttons: list[ttk.Button] = []
        for text, cmd in [("⬆ Up", self.go_up), ("⟳ Refresh", self.refresh), ("Upload…", self.upload),
                          ("Download…", self.download), ("Send to…", self.send), ("New folder", self.new_folder),
                          ("Delete", self.delete), ("Report", self.generate_report)]:
            btn = ttk.Button(bar, text=text, command=cmd)
            btn.pack(side="left", padx=(0, 4))
            self.buttons.append(btn)
        ttk.Button(bar, text="Disconnect", command=self.disconnect).pack(side="right")

        self.path_label = ttk.Label(frame, text="", padding=(0, 6))
        self.path_label.pack(fill="x")

        tree_frame = ttk.Frame(frame)
        tree_frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(tree_frame, columns=("size", "modified"), selectmode="browse")
        self.tree.heading("#0", text="Name", anchor="w")
        self.tree.heading("size", text="Size", anchor="e")
        self.tree.heading("modified", text="Modified", anchor="w")
        self.tree.column("#0", width=360, stretch=True)
        self.tree.column("size", width=100, anchor="e", stretch=False)
        self.tree.column("modified", width=150, stretch=False)
        scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self.on_double_click)
        self.tree.bind("<Return>", self.on_double_click)
        self.tree.bind("<Delete>", lambda _e: self.delete())

        bottom = ttk.Frame(frame, padding=(0, 6, 0, 0))
        bottom.pack(fill="x")
        self.progress = ttk.Progressbar(bottom, mode="determinate", maximum=100)
        self.progress.pack(fill="x")
        self.status = ttk.Label(bottom, text="")
        self.status.pack(fill="x", pady=(4, 0))
        return frame

    def show_login(self) -> None:
        self.main_frame.pack_forget()
        self.register_frame.pack_forget()
        self.login_frame.pack(fill="both", expand=True)
        self.root.title("File Share")
        self.pass_var.set("")
        self.connect_btn.state(["!disabled"])
        (self.pass_entry if self.user_var.get() else self.login_frame).focus_set()

    def show_register(self) -> None:
        self.login_frame.pack_forget()
        self.register_frame.pack(fill="both", expand=True)
        self.root.title("File Share — Create account")
        for var in (self.reg_pass_var, self.reg_confirm_var):
            var.set("")
        self.register_status.configure(text="")
        self.register_btn.state(["!disabled"])
        self.reg_user_entry.focus_set()

    def show_main(self) -> None:
        self.login_frame.pack_forget()
        self.register_frame.pack_forget()
        self.main_frame.pack(fill="both", expand=True)
        assert self.client is not None
        self.root.title(f"File Share — {self.client.user}@{self.client.host}")

    # ------------------------------------------------------------ helpers
    def _poll(self) -> None:
        self.worker.poll()
        state = ["disabled"] if self.worker.busy else ["!disabled"]
        for btn in self.buttons:
            btn.state(state)
        self.root.after(50, self._poll)

    def set_status(self, text: str) -> None:
        self.status.configure(text=text)

    def run(self, label: str, fn: Callable[[], Any], on_done: Callable[[Any], None] | None = None) -> None:
        """Run ``fn`` on the worker; show ``label`` while it runs and any error afterwards."""
        if self.worker.busy:
            return
        self.set_status(label)
        self.worker.submit(fn, on_done or (lambda _r: None), self.on_error)

    def on_error(self, exc: BaseException) -> None:
        self.progress["value"] = 0
        if isinstance(exc, (OSError, ProtocolError)) and not isinstance(exc, ClientError):
            self.set_status("Disconnected.")
            messagebox.showerror("Connection lost", describe_error(exc), parent=self.root)
            self._drop_connection()
            self.show_login()
            return
        self.set_status(f"Error: {describe_error(exc)}")
        messagebox.showerror("Error", describe_error(exc), parent=self.root)

    def make_progress(self, verb: str, name: str) -> Callable[[int, int], None]:
        """A transfer progress callback that is safe to call from the worker thread."""
        start = time.perf_counter()

        def update(done: int, total: int) -> None:
            now = time.perf_counter()
            if done < total and now - self._last_progress < 0.05:
                return  # at most ~20 redraws per second
            self._last_progress = now
            pct = 100 * done / total if total else 100
            rate = done / max(now - start, 1e-9)
            text = f"{verb} {name}: {format_bytes(done)} / {format_bytes(total)} ({format_bytes(rate)}/s)"

            def apply() -> None:
                self.progress["value"] = pct
                self.set_status(text)

            self.worker.post(apply)

        return update

    def selected(self) -> dict | None:
        sel = self.tree.selection()
        return self.entries.get(sel[0]) if sel else None

    # ------------------------------------------------------------- actions
    def _server(self, status: ttk.Label) -> tuple[str, int] | None:
        """The server address from the sign-in form, or None (with a message) if it's unusable."""
        host = self.host_var.get().strip()
        try:
            port = int(self.port_var.get())
        except ValueError:
            status.configure(text="Port must be a number.", foreground="#b00020")
            return None
        if not host:
            status.configure(text="No server address. Ask the server admin for it.", foreground="#b00020")
            return None
        return host, port

    def _open_session(self, server: tuple[str, int], user: str, sign_in: Callable[[FileShareClient], None],
                      button: ttk.Button, status: ttk.Label) -> None:
        """Connect, run ``sign_in`` (log in or register) on the worker, then show the files."""
        host, port = server
        button.state(["disabled"])
        status.configure(text=f"Connecting to {host}:{port}…", foreground="")

        def task() -> FileShareClient:
            client = FileShareClient(host, port, timeout=15)
            try:
                client.connect()
                sign_in(client)
            except BaseException:
                if client.sock is not None:
                    client.sock.close()
                raise
            client.sock.settimeout(load_config().socket_timeout)
            return client

        def done(client: FileShareClient) -> None:
            self.client = client
            self.user_var.set(user)
            save_settings({"user": user})
            self.cwd = ""
            self.show_main()
            self.refresh()

        def failed(exc: BaseException) -> None:
            button.state(["!disabled"])
            status.configure(text=describe_error(exc), foreground="#b00020")

        self.worker.submit(task, done, failed)

    def connect(self) -> None:
        server = self._server(self.login_status)
        if server is None:
            return
        user, password = self.user_var.get().strip(), self.pass_var.get()
        if not user or not password:
            self.login_status.configure(text="Enter your username and password.", foreground="#b00020")
            return
        self._open_session(server, user, lambda c: c.login(user, password), self.connect_btn, self.login_status)

    def register(self) -> None:
        if self.worker.busy:
            return
        status = self.register_status
        server = self._server(status)
        if server is None:
            return
        user, password = self.reg_user_var.get().strip(), self.reg_pass_var.get()
        code = self.reg_code_var.get().strip()
        problem = registration_problem(user, password, self.reg_confirm_var.get())
        if problem:
            status.configure(text=problem, foreground="#b00020")
            return
        self._open_session(server, user, lambda c: c.register(user, password, code), self.register_btn, status)

    def disconnect(self) -> None:
        client = self.client
        self.client = None
        if client is not None:
            self.worker.submit(client.close, lambda _r: None, lambda _e: None)
        self.tree.delete(*self.tree.get_children())
        self.show_login()

    def _drop_connection(self) -> None:
        if self.client is not None and self.client.sock is not None:
            try:
                self.client.sock.close()
            except OSError:
                pass
        self.client = None

    def refresh(self) -> None:
        if self.client is None:
            return
        client, folder = self.client, self.cwd
        self.run("Loading…", lambda: client.list_dir(folder), self.show_listing)

    def show_listing(self, entries: list[dict]) -> None:
        self.tree.delete(*self.tree.get_children())
        self.entries = {}
        for e in entries:
            is_dir = e["type"] == "dir"
            iid = self.tree.insert(
                "", "end",
                text=("📁 " if is_dir else "📄 ") + e["name"],
                values=("" if is_dir else format_bytes(e["size"]),
                        time.strftime("%Y-%m-%d %H:%M", time.localtime(e["modified"]))),
            )
            self.entries[iid] = e
        self.path_label.configure(text="Folder: /" + self.cwd)
        files = sum(1 for e in entries if e["type"] == "file")
        self.set_status(f"{len(entries) - files} folder(s), {files} file(s)")
        self.progress["value"] = 0

    def on_double_click(self, _event=None) -> None:
        entry = self.selected()
        if entry is None:
            return
        if entry["type"] == "dir":
            self.cwd = remote_join(self.cwd, entry["name"])
            self.refresh()
        else:
            self.download()

    def go_up(self) -> None:
        if self.cwd:
            self.cwd = remote_parent(self.cwd)
            self.refresh()

    def upload(self) -> None:
        if self.client is None or self.worker.busy:
            return
        paths = filedialog.askopenfilenames(parent=self.root, title="Choose files to upload")
        if not paths:
            return
        existing = {e["name"] for e in self.entries.values()}
        jobs: list[tuple[Path, str, bool]] = []
        for p in map(Path, paths):
            overwrite = False
            if p.name in existing:
                if not messagebox.askyesno("Replace file?", f"{p.name} already exists here. Replace it?",
                                           parent=self.root):
                    continue
                overwrite = True
            jobs.append((p, remote_join(self.cwd, p.name), overwrite))
        if not jobs:
            return
        client = self.client

        def task() -> int:
            for local, remote, overwrite in jobs:
                client.upload(local, remote, overwrite=overwrite,
                              progress=self.make_progress("Uploading", local.name))
            return len(jobs)

        def done(count: int) -> None:
            self.refresh()
            self.root.after(100, lambda: self.set_status(f"Uploaded {count} file(s)."))

        self.run("Starting upload…", task, done)

    def download(self) -> None:
        entry = self.selected()
        if self.client is None or self.worker.busy:
            return
        if entry is None or entry["type"] != "file":
            messagebox.showinfo("Download", "Select a file to download.", parent=self.root)
            return
        name = entry["name"]
        chosen = filedialog.asksaveasfilename(
            parent=self.root, title="Save as", initialfile=name,
            filetypes=save_dialog_types(name), defaultextension=PurePosixPath(name).suffix,
        )
        if not chosen:
            return
        dest = keep_extension(chosen, name)
        client, remote = self.client, remote_join(self.cwd, entry["name"])

        def task() -> dict:
            return client.download(remote, dest, progress=self.make_progress("Downloading", entry["name"]))

        def done(result: dict) -> None:
            self.progress["value"] = 100
            self.set_status(f"Saved {Path(result['path']).name} ({format_bytes(result['size'])}, "
                            f"{result['elapsed']:.2f}s, checksum verified)")

        self.run(f"Downloading {entry['name']}…", task, done)

    def send(self) -> None:
        entry = self.selected()
        if self.client is None or self.worker.busy:
            return
        if entry is None or entry["type"] != "file":
            messagebox.showinfo("Send to…", "Select a file to send.", parent=self.root)
            return
        to = simpledialog.askstring(
            "Send to…", f"Send {entry['name']} to which user? They get their own copy in their "
            f"Received folder; you keep yours.", parent=self.root)
        if not to or not to.strip():
            return
        client, remote, to = self.client, remote_join(self.cwd, entry["name"]), to.strip()

        def done(result: dict) -> None:
            self.set_status(f"Sent {entry['name']} to {result['to']} "
                            f"(saved in their {remote_parent(result['saved_as'])} folder)")

        self.run(f"Sending {entry['name']} to {to}…", lambda: client.send(remote, to), done)

    def new_folder(self) -> None:
        if self.client is None or self.worker.busy:
            return
        name = simpledialog.askstring("New folder", "Folder name:", parent=self.root)
        if not name or not name.strip():
            return
        client, remote = self.client, remote_join(self.cwd, name.strip())
        self.run("Creating folder…", lambda: client.mkdir(remote), lambda _r: self.refresh())

    def delete(self) -> None:
        entry = self.selected()
        if self.client is None or self.worker.busy or entry is None:
            return
        client, remote = self.client, remote_join(self.cwd, entry["name"])
        if entry["type"] == "dir":
            if not messagebox.askyesno("Delete folder",
                                       f"Delete the folder {entry['name']} and everything in it?",
                                       icon="warning", parent=self.root):
                return
            fn = lambda: client.rmdir(remote, recursive=True)
        else:
            if not messagebox.askyesno("Delete file", f"Delete {entry['name']}?", parent=self.root):
                return
            fn = lambda: client.delete(remote)
        self.run(f"Deleting {entry['name']}…", fn, lambda _r: self.refresh())

    def generate_report(self) -> None:
        if self.client is None or self.worker.busy:
            return
        csv_path = getattr(self.client.recorder, "path", None)
        if not csv_path:
            return

        def task() -> None:
            old_argv = sys.argv
            try:
                sys.argv = ["report.py", str(csv_path), "--out", "results", "--source", "client"]
                generate_report()
            finally:
                sys.argv = old_argv

        self.run("Generating report…", task, lambda _r: self.set_status("Report written to results/summary.csv"))

    def on_close(self) -> None:
        if self.worker.busy and not messagebox.askyesno(
                "Transfer in progress", "A transfer is still running. Quit anyway?", parent=self.root):
            return
        if self.client is not None and self.client.sock is not None:
            try:
                self.client.sock.close()
            except OSError:
                pass
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    try:
        ttk.Style(root).theme_use("clam" if os.name != "nt" else "vista")
    except tk.TclError:
        pass
    ClientApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()