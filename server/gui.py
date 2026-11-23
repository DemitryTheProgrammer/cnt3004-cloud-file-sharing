"""Desktop control panel for the file-sharing server.

Run with::

    python -m server.gui

Start and stop the server, watch connected clients and the live log, and
add or remove user accounts. Settings come from ``.env`` like the
command-line server; the host and port can be changed before starting.

On a Compute Engine VM there is no screen, so run the command-line server
there (``python -m server.server``). This window is for running a server
on a desktop or laptop, e.g. for demos and local testing.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import queue
import tkinter as tk
from tkinter import messagebox, scrolledtext, simpledialog, ttk

from common.config import Config, ConfigError, load_config
from server.auth import MIN_PASSWORD_LENGTH, UserStore
from server.server import FileShareServer

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(message)s"


class QueueLogHandler(logging.Handler):
    """Collects log records from any thread for the Tk thread to display."""

    def __init__(self, records: queue.Queue):
        super().__init__()
        self.records = records
        self.setFormatter(logging.Formatter(LOG_FORMAT, "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.records.put_nowait(self.format(record))
        except Exception:  # noqa: BLE001 - logging must never raise
            self.handleError(record)


class ServerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.config: Config = load_config()
        self.server: FileShareServer | None = None
        self.users = UserStore(self.config.users_file)
        self.log_records: queue.Queue = queue.Queue()

        handler = QueueLogHandler(self.log_records)
        logger = logging.getLogger("fileshare")
        logger.addHandler(handler)
        logger.setLevel(self.config.log_level)

        root.title("File Share Server")
        root.geometry("820x560")
        root.minsize(640, 420)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build()
        self.refresh_users()
        self._poll()

    # ------------------------------------------------------------- layout
    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)

        # Server controls
        ctl = ttk.LabelFrame(outer, text="Server", padding=10)
        ctl.pack(fill="x")
        self.host_var = tk.StringVar(value=self.config.host)
        self.port_var = tk.StringVar(value=str(self.config.port))
        ttk.Label(ctl, text="Listen on").grid(row=0, column=0, sticky="w")
        self.host_entry = ttk.Entry(ctl, textvariable=self.host_var, width=16)
        self.host_entry.grid(row=0, column=1, padx=(6, 12))
        ttk.Label(ctl, text="Port").grid(row=0, column=2, sticky="w")
        self.port_entry = ttk.Entry(ctl, textvariable=self.port_var, width=7)
        self.port_entry.grid(row=0, column=3, padx=(6, 12))
        self.start_btn = ttk.Button(ctl, text="▶ Start", command=self.toggle)
        self.start_btn.grid(row=0, column=4)
        ctl.columnconfigure(5, weight=1)

        self.state_label = ttk.Label(ctl, text="Stopped", foreground="#b00020",
                                     font=("TkDefaultFont", 10, "bold"))
        self.state_label.grid(row=1, column=0, columnspan=6, sticky="w", pady=(8, 0))
        self.clients_label = ttk.Label(ctl, text="Connected clients: 0")
        self.clients_label.grid(row=2, column=0, columnspan=6, sticky="w")
        ttk.Label(ctl, text=f"Files stored in: {self.config.storage_dir}", foreground="#555").grid(
            row=3, column=0, columnspan=6, sticky="w")

        body = ttk.Panedwindow(outer, orient="horizontal")
        body.pack(fill="both", expand=True, pady=(10, 0))

        # Users
        users = ttk.LabelFrame(body, text="Users", padding=8)
        self.user_list = tk.Listbox(users, height=10, exportselection=False)
        self.user_list.pack(fill="both", expand=True)
        btns = ttk.Frame(users)
        btns.pack(fill="x", pady=(6, 0))
        ttk.Button(btns, text="Add…", command=self.add_user).pack(side="left")
        ttk.Button(btns, text="Remove", command=self.remove_user).pack(side="left", padx=4)
        body.add(users, weight=1)

        # Log
        logs = ttk.LabelFrame(body, text="Log", padding=8)
        self.log = scrolledtext.ScrolledText(logs, height=12, state="disabled", wrap="none",
                                             font=("TkFixedFont", 9))
        self.log.pack(fill="both", expand=True)
        body.add(logs, weight=3)

    # ------------------------------------------------------------ helpers
    def _poll(self) -> None:
        lines = []
        while True:
            try:
                lines.append(self.log_records.get_nowait())
            except queue.Empty:
                break
        if lines:
            self.log.configure(state="normal")
            self.log.insert("end", "\n".join(lines) + "\n")
            if int(self.log.index("end-1c").split(".")[0]) > 2000:  # keep memory bounded
                self.log.delete("1.0", "500.0")
            self.log.see("end")
            self.log.configure(state="disabled")
        if self.server is not None:
            self.clients_label.configure(text=f"Connected clients: {self.server.metrics.active_clients}")
        self.root.after(200, self._poll)

    def refresh_users(self) -> None:
        self.user_list.delete(0, "end")
        for name in self.users.usernames():
            self.user_list.insert("end", name)

    def _set_running(self, running: bool) -> None:
        for entry in (self.host_entry, self.port_entry):
            entry.state(["disabled"] if running else ["!disabled"])
        if running and self.server is not None:
            host, port = self.server.address
            self.start_btn.configure(text="■ Stop")
            self.state_label.configure(text=f"Running on {host}:{port}", foreground="#1b7f3b")
        else:
            self.start_btn.configure(text="▶ Start")
            self.state_label.configure(text="Stopped", foreground="#b00020")
            self.clients_label.configure(text="Connected clients: 0")

    # ------------------------------------------------------------- actions
    def toggle(self) -> None:
        if self.server is None:
            self.start()
        else:
            self.stop()

    def start(self) -> None:
        try:
            config = dataclasses.replace(
                self.config, host=self.host_var.get().strip(), port=int(self.port_var.get())
            ).validate()
        except (ValueError, ConfigError) as exc:
            messagebox.showerror("Invalid setting", str(exc), parent=self.root)
            return
        if not self.users.usernames():
            messagebox.showwarning("No users", "Add at least one user so clients can log in.", parent=self.root)
        try:
            server = FileShareServer(config)
            server.start_background()
        except OSError as exc:
            messagebox.showerror("Could not start", f"Could not listen on {config.host}:{config.port}.\n\n{exc}",
                                 parent=self.root)
            return
        self.server = server
        self._set_running(True)

    def stop(self) -> None:
        if self.server is None:
            return
        self.server.shutdown()
        logging.getLogger("fileshare.server").info(
            "stopped accepting connections; clients already connected finish their current session")
        self.server = None
        self._set_running(False)

    def add_user(self) -> None:
        name = simpledialog.askstring("Add user", "Username:", parent=self.root)
        if not name:
            return
        password = simpledialog.askstring("Add user", f"Password for {name} (at least {MIN_PASSWORD_LENGTH} "
                                          "characters):", show="•", parent=self.root)
        if password is None:
            return
        confirm = simpledialog.askstring("Add user", "Type the password again:", show="•", parent=self.root)
        if confirm != password:
            messagebox.showerror("Add user", "The passwords don't match.", parent=self.root)
            return
        try:
            self.users.add_user(name.strip(), password)
        except ValueError as exc:
            messagebox.showerror("Add user", str(exc), parent=self.root)
            return
        logging.getLogger("fileshare.auth").info("saved user %r", name.strip())
        self.refresh_users()

    def remove_user(self) -> None:
        sel = self.user_list.curselection()
        if not sel:
            messagebox.showinfo("Remove user", "Select a user first.", parent=self.root)
            return
        name = self.user_list.get(sel[0])
        if not messagebox.askyesno("Remove user", f"Remove {name}? Their files stay in storage.",
                                   parent=self.root):
            return
        self.users.remove_user(name)
        logging.getLogger("fileshare.auth").info("removed user %r", name)
        self.refresh_users()

    def on_close(self) -> None:
        if self.server is not None:
            if not messagebox.askyesno("Quit", "The server is running. Stop it and quit?", parent=self.root):
                return
            self.stop()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    try:
        ttk.Style(root).theme_use("clam" if os.name != "nt" else "vista")
    except tk.TclError:
        pass
    ServerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
