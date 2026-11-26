# Architecture

## Components

```
            ┌────────────────────── client machine ──────────────────────┐
            │ client/client.py   CLI shell + FileShareClient API         │
            │ client/transfers.py chunked send/receive, progress, SHA-256│
            │ scripts/run_experiments.py  N concurrent FileShareClients  │
            └──────────────────────────────┬─────────────────────────────┘
                                           │ TCP :5050  (common/protocol.py)
            ┌──────────────── Compute Engine VM ───────┴─────────────────┐
            │ server/server.py                                           │
            │   FileShareServer ── accept loop (main thread)             │
            │       └─ ClientHandler thread per connection               │
            │            ├─ server/auth.py        UserStore (users.json) │
            │            ├─ server/file_manager.py FileManager (storage/)│
            │            └─ analysis/metrics.py   MetricsRecorder (CSV)  │
            └────────────────────────────────────────────────────────────┘
   offline:  analysis/report.py  results/raw/*.csv → summary.csv + charts
```

| Module | Responsibility |
|---|---|
| `common/protocol.py` | Framing (`send_message`/`recv_message`), `Command`, `Status`, error types. Shared verbatim by both sides. |
| `common/config.py` | Reads `.env` + environment into a validated, immutable `Config`. |
| `server/server.py` | Binds the socket, enforces the client limit, spawns one `ClientHandler` thread per connection, dispatches commands, records metrics. |
| `server/auth.py` | PBKDF2-SHA256 password hashing, constant-time verification, account CLI. |
| `server/file_manager.py` | Path sandboxing, atomic uploads, downloads, delete, directory listing, subfolders, per-path locks. |
| `client/client.py` | `FileShareClient` (programmatic API) and an interactive `cmd.Cmd` shell. |
| `client/gui.py` | tkinter client app: login form, file browser, upload/download with a progress bar. |
| `client/transfers.py` | Chunked file I/O over sockets, progress bar, hashing. |
| `analysis/metrics.py` | Thread-safe CSV recorder and active-connection gauge; created at server start. |
| `analysis/report.py` | Groups measurements by command/size/concurrency, computes statistics, plots charts. |

## Threading model

**Thread-per-connection.** The main thread runs `FileShareServer.serve_forever()`,
which blocks in `accept()` (with a 0.5 s timeout so shutdown is responsive). Each
accepted socket is handed to a new daemon `ClientHandler` thread that owns that socket
for its whole lifetime, so no socket is ever touched by two threads.

Why threads rather than `asyncio` or processes:
* File transfer is I/O-bound; CPython releases the GIL during socket and file I/O, so
  threads overlap transfers well.
* Blocking code is simpler to read and reason about for a course project.
* A per-client thread maps directly onto the "concurrent clients" experiments.

**Admission control.** A `BoundedSemaphore(FS_MAX_CLIENTS)` is acquired without
blocking before a handler starts. If none is available the client gets `500 server busy`
and is disconnected, protecting the VM from unbounded thread creation. The handler
releases its slot in a `finally` block.

### Shared state and synchronization

| Shared object | Protection |
|---|---|
| `UserStore._users` | `threading.Lock` around reads/writes; file saved via temp file + `os.replace`. |
| Files on disk | `_PathLocks`: a non-blocking set of "busy" paths. Upload and delete of the same path are mutually exclusive; the loser gets `409`. |
| Sending to another user | `SEND` claims a free name in the recipient's `Received/from-<sender>/` folder under the same per-path lock (`report.pdf`, else `report (2).pdf`, ...), copies to a hidden temp file, then renames atomically. Concurrent sends of one name all arrive under distinct names; none overwrites another. |
| Upload visibility | Data is written to `.upload-<uuid>` then atomically renamed, so concurrent downloads see either the old or the new complete file, never a partial one. |
| `MetricsRecorder` | One lock guards the active-client counter and CSV appends. |

Downloads take no lock: on POSIX an open file handle keeps reading the old inode even if
the path is replaced or unlinked mid-transfer.

## Error handling

* `FileManagerError(status, message)` → turned into a protocol response; the connection stays open.
* `ProtocolError` / `ConnectionClosed` / socket timeout → the handler logs, aborts any in-flight upload (deleting its temp file), and closes the connection.
* Any other exception in a command → logged with traceback, `500` returned, thread keeps serving.

## Security

* Passwords stored only as salted PBKDF2-SHA256 (200 000 iterations); unknown users take the same time as wrong passwords.
* Three failed logins (or wrong invite codes) close the connection.
* Users can create their own accounts (`REGISTER`). Self-registration never replaces an existing account,
  can be turned off (`FS_ALLOW_REGISTRATION=false`), and can require an invite code (`FS_REGISTRATION_CODE`),
  which is recommended because the VM's port is reachable from the internet.
* Each user is confined to `storage/<username>/`; `..` and escapes are rejected after path resolution.
* Traffic is **not encrypted** (plain TCP). On GCP, restrict the firewall rule to known source IPs, or tunnel through SSH. TLS via `ssl.wrap_socket` is a possible extension.

## Client app

The client app is a thin layer over the same code as the command-line client: `client/gui.py` drives a
`FileShareClient`. There is no server app: the server runs only on the Compute Engine VM, as a
systemd service (`scripts/install-server.sh`), and clients default to its address
(`CENTRAL_SERVER_HOST` in `common/config.py`).

Tkinter widgets may only be touched from the thread that created them, and a `FileShareClient`
connection must only be used by one thread at a time. The client app therefore has one background
`Worker` thread that runs every network call in order, and hands results (and transfer progress) back
to the window through a queue that the Tk thread polls every 50 ms. The window never blocks on the
network, so it stays responsive during large transfers.
