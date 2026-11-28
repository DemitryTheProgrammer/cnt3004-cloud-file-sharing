# cnt3004-cloud-file-sharing

A multithreaded Python file-sharing system. One central server runs on a Google Cloud Compute Engine
VM; users connect from their own computers with a desktop app or a command-line client to upload,
download, organize and share files, and every transfer is measured for network performance analysis.

## Team

| Name | GitHub | Role |
|---|---|---|
| Demitry Box-Louine | `DemitryTheProgrammer` | Server Designer |
| Evan Owens | `EGO18` | Client Designer |
| Magdalene Symanski | | Network Analysis Designer |
| Luke Vitta | | Data Reporter |

Individual contributions: [docs/contributions.md](docs/contributions.md).

## Features

- **One central server** on the Compute Engine VM (`34.59.142.228`, TCP port `5050`). It runs as a
  system service, starts at boot, restarts if it crashes, and stores every user's files. Clients
  connect to it automatically.
- **Multithreaded:** one thread per connected client, with a configurable limit on simultaneous clients.
- **Accounts:** users create their own account from the client (**Create account…**). Passwords are
  stored only as salted PBKDF2-SHA256 hashes; three wrong passwords close the connection.
- **Private storage:** each user has their own folder on the server, and nobody can see another
  user's files.
- **File operations:** upload (several files at once), download, delete, list folders, create and
  delete subfolders.
- **Sharing:** **Send to…** gives another user their own copy of a file, in their
  `Received/from-<sender>` folder.
- **Safe transfers:**
  - Files move in chunks, with a progress bar and the transfer speed.
  - Every upload and download is checked end to end with SHA-256.
  - An upload only appears once it is complete, so an interrupted transfer never leaves a partial file.
  - Concurrent clients never overwrite each other's work.
- **Performance analysis:** the server and the experiment script record every transfer to CSV, and a
  report script turns them into summary statistics and charts.

## How it fits together

```
  Your computer                                   Google Cloud (Compute Engine VM)
  ─────────────                                   ────────────────────────────────
  python -m client.gui     ─┐                     server/server.py  (systemd service "fileshare")
  python -m client.client  ─┼── TCP 34.59.142.228:5050 ──►  one thread per client
  scripts/run_experiments  ─┘                       ├─ server/auth.py          accounts (users.json)
                                                    ├─ server/file_manager.py  storage/<username>/
                                                    └─ analysis/metrics.py     results/raw/*.csv
```

The client and server speak a small protocol: length-prefixed JSON messages, with file bytes sent raw
after the header. See [docs/protocol.md](docs/protocol.md).

## Getting started (users)

You need **Python 3.10 or newer**. On Windows, install it from [python.org](https://www.python.org/)
(the installer includes tkinter, which the app needs).

### 1. Get the code

The repository is private, so git has to be signed in to GitHub as someone with access. The owner adds
teammates under **Settings → Collaborators**.

- **Easiest:** on the repository's GitHub page, click **Code → Download ZIP** and extract it. Download a
  fresh ZIP to get updates.
- **With git** (then `git pull` gets updates). On Windows, sign in once with the GitHub CLI:
  ```powershell
  winget install --id GitHub.cli
  ```
  ```powershell
  gh auth login
  ```
  ```powershell
  gh repo clone DemitryTheProgrammer/cnt3004-cloud-file-sharing
  ```

### 2. Start the client app

Open a terminal in the **top-level** project folder, the one that contains `README.md`, `client` and
`common`. Not inside `client`, and with a ZIP download, the *inner* `cnt3004-cloud-file-sharing-main`
folder:

```powershell
python -m client.gui
```

The app opens already pointed at the central server. The client needs no extra packages.

### 3. Create an account and sign in

Click **Create account…**, choose a username (letters, digits, `_`, `.` or `-`) and a password of at
least 8 characters, then **Create account**. You go straight to your (empty) file list. Next time,
just enter your username and password and click **Connect**.

## Using the client app

| Button | What it does |
|---|---|
| **⬆ Up** / double-click a folder | Move between folders |
| **⟳ Refresh** | Reload the list |
| **Upload…** | Upload one or more files to the current folder. It asks before replacing a file with the same name. |
| **Download…** | Save the selected file; its file type is kept, and the copy is checked against the server's SHA-256 |
| **Send to…** | Give another user their own copy of the selected file (see below) |
| **New folder** | Create a subfolder |
| **Delete** | Delete the selected file, or a folder and everything in it (asks first) |
| **Disconnect** | Sign out |

The progress bar and status line show transfer progress and speed, and the window stays usable during
large transfers. Your username is remembered in `~/.fileshare_client.json`; your password is never saved.

**Sharing with another user:** select a file, click **Send to…** and type their username. They find their
own copy in `Received/from-<your username>`; you keep yours, and nobody else can see it. Sending the same
name again never overwrites what they already have: the new copy is saved as `name (2).ext`.

## Command-line client

The same features work from a terminal (run from the top-level project folder):

```bash
python -m client.client --register --user <username>    # create an account
python -m client.client --user <username>               # interactive shell
python -m client.client --user <username> upload notes.txt   # one command, then exit
```

Shell commands:

| Command | Action |
|---|---|
| `upload <local> [remote] [--overwrite]` | Upload a file |
| `download <remote> [local]` | Download a file |
| `send <remote> <username>` | Send a file to another user |
| `dir [folder]` (or `ls`) | List a folder |
| `mkdir <folder>` | Create a subfolder |
| `rmdir <folder> [-r]` | Delete a subfolder (`-r` if it isn't empty) |
| `delete <remote>` | Delete a file |
| `help`, `quit` | |

Set `FS_PASSWORD` in your shell to skip the password prompt in scripts. `--host` (or `FS_SERVER_HOST`)
connects somewhere other than the central server, e.g. `127.0.0.1` from a shell on the VM.

## Testing through a client

Work through these in order, from your own computer, and note each result (a screenshot is fine) for
the report. The full plan, with measurement definitions, is in
[docs/testing-plan.md](docs/testing-plan.md).

**Before you start:** make test files of known sizes, from the top-level folder:

```powershell
python scripts\generate_test_files.py --sizes 1KiB 1MiB 10MiB 100MiB
```

### 1. Connect and create accounts

| Test | Do this | Expected |
|---|---|---|
| Reach the server | `Test-NetConnection 34.59.142.228 -Port 5050` (PowerShell) | `TcpTestSucceeded : True` |
| Create an account | **Create account…** → new username and password | Straight into an empty file list |
| Mistakes are caught | Passwords that don't match; a 5-character password; a name with a space | A clear message each time; nothing is created |
| Name already taken | Create `Tester1` when `tester1` exists | "the username 'Tester1' is already taken" |
| Sign in | **Disconnect**, then sign in with the new account | Your file list |
| Wrong password | Sign in with a wrong password | "invalid username or password" |

### 2. Upload and download

| Test | Do this | Expected |
|---|---|---|
| Upload | **Upload…** `test_files\test_1MiB.bin` | Listed as 1.0 MiB |
| Download | Select it → **Download…** → save as `copy.bin` | "Saved copy.bin … checksum verified" |
| Identical copy | `Get-FileHash test_files\test_1MiB.bin, copy.bin` | The two hashes are identical |
| Real file types | Upload a PDF, a photo, a Word file and a `.zip`; download each one and open it | Each keeps its extension and opens normally |
| Replace prompt | Upload the same file again; answer **No**, then do it again and answer **Yes** | No change; then replaced (Modified time updates) |
| Large file | Upload and download `test_100MiB.bin` | Progress bar moves smoothly, the window stays usable, and the hashes match |
| Empty file | Upload a 0-byte `.txt` | Listed as `0 B`, downloads fine |

To compare a whole folder of originals with their downloaded copies (saved in a `downloaded` subfolder):

```powershell
Get-ChildItem -File | ForEach-Object { $d = "downloaded\$($_.Name)"; [pscustomobject]@{ File = $_.Name; Same = (Test-Path $d) -and ((Get-FileHash $_).Hash -eq (Get-FileHash $d).Hash) } }
```

Every row should say `True`.

### 3. Folders and deleting

| Test | Do this | Expected |
|---|---|---|
| Subfolders | **New folder** `docs`, double-click it, upload a file inside, **⬆ Up** | You move in and back out; the file stays in `docs` |
| Delete a folder | Select `docs` → **Delete** | Asks first, then removes the folder and its contents |
| Delete a file | Select a file → **Delete** | Removed from the list |

### 4. Sharing between users

Use two accounts (two people, or two app windows: run `python -m client.gui` in two terminals).

| Test | Do this | Expected |
|---|---|---|
| Send | As user A, select a file → **Send to…** → user B | "Sent … to B (saved in their Received/from-A folder)" |
| Receive | As B, open `Received` → `from-A` and download the file | Identical to A's original (compare hashes) |
| Independent copies | A deletes their copy | B still has theirs |
| No overwriting | A sends the same name again | B now has `name.ext` and `name (2).ext` |
| Bad recipient | Send to a username that doesn't exist, or to yourself | A clear error; nothing is sent |
| Privacy | Sign in as a third user C | C's list doesn't show A's or B's files |

### 5. Several clients at once (multithreading)

Open two or more app windows (or have teammates connect from their computers), sign in, and start a
100 MiB upload in each at the same time, using different file names. Everything should finish. On the
VM, watch the server handle them in parallel:

```bash
sudo journalctl -u fileshare -f
```

Each connection has its own 8-character session ID in `[…]`; several being active at once shows the
thread-per-client design working. That log is a good screenshot for the report.

### 6. Failures and recovery

| Test | Do this | Expected |
|---|---|---|
| Interrupted upload | Start uploading `test_100MiB.bin`, close the window partway, answer **Yes** to "Quit anyway?", sign in again | The file is **not** listed; on the VM `ls -a ~/cnt3004-cloud-file-sharing/storage/<user>` shows no leftover `.upload-…` file |
| Server restart | On the VM: `sudo systemctl restart fileshare`, then reconnect | All your files are still there |
| VM reboot | On the VM: `sudo reboot`, wait about a minute, connect without touching the VM | The server came back on its own |

### 7. Performance measurements

The experiment script connects to the central server and runs every combination of file size and
number of simultaneous clients:

```powershell
$env:FS_PASSWORD = "<your password>"
```

```powershell
python scripts\run_experiments.py --user <username> --files (Get-ChildItem test_files\*.bin) --concurrency 1 2 4 8 --repeats 3
```

Leave `test_100MiB.bin` out of the first run; at 8 clients it takes a long time. Then make the summary
table and charts (this needs `pip install matplotlib`):

```powershell
python -m analysis.report (Get-ChildItem results\raw\client-*.csv) --out results
```

`results\summary.csv` and the `.png` charts show throughput against file size and against the number
of clients. For the report, also record your connection (Wi-Fi or wired), the time of day, and the VM's
machine type. The server's own timings are in `results/raw/` on the VM; copy them back with
`gcloud compute scp` (see [docs/gcp-deployment.md](docs/gcp-deployment.md)).

### If something goes wrong

| What you see | Cause and fix |
|---|---|
| "Connection timed out" | The firewall is blocking port 5050. **VPC network → Firewall**: a rule allowing TCP `5050` on the VM's network (Targets: *All instances in the network*) |
| "Connection refused" | The server isn't running. On the VM: `sudo systemctl status fileshare` (install it with `bash scripts/install-server.sh`) |
| "invalid username or password" | Wrong password, or the account doesn't exist yet; use **Create account…** |
| "No server address" | `CENTRAL_SERVER_HOST` in `common/config.py` is empty; it should be the VM's IP |
| `ModuleNotFoundError: No module named 'client.transfers'; 'client' is not a package` | You're inside the `client` folder. Run from the top-level folder |
| `Relative module names not supported` | Use `python -m client.gui` (a module name), not `python -m .\client.py` |
| `git clone` says "Repository not found" | The repo is private and git isn't signed in: `gh auth login`, or use **Download ZIP** |
| `No module named 'tkinter'` | Install Python from python.org (Windows), or `sudo apt-get install python3-tk` (Debian/Ubuntu) |

Anything else: send the app's status message and the server log
(`sudo journalctl -u fileshare -n 50 --no-pager` on the VM).

## Running the server (admin)

The server runs only on the VM; the full setup (VM, firewall, static IP) is in
[docs/gcp-deployment.md](docs/gcp-deployment.md). On the VM, from `~/cnt3004-cloud-file-sharing`:

| Task | Command |
|---|---|
| Install as a service (once; starts at boot, restarts on failure) | `bash scripts/install-server.sh` |
| Update to the latest `main` and restart | `bash scripts/update-server.sh` |
| Is it running? | `sudo systemctl status fileshare` |
| Follow the live log | `sudo journalctl -u fileshare -f` |
| Add a user, or reset a password | `.venv/bin/python -m server.auth add <username>` |
| List / remove users | `.venv/bin/python -m server.auth list` · `.venv/bin/python -m server.auth remove <username>` |
| Run in the foreground (debugging; stop the service first) | `.venv/bin/python -m server.server` |

Accounts added or removed take effect immediately, without a restart. `.env`, `users.json` and
`storage/` are not in git, so updates never touch accounts or files.

Settings live in `.env` (copied from [.env.example](.env.example)); restart the service after changing them:

| Setting | Default | Meaning |
|---|---|---|
| `FS_HOST` | `0.0.0.0` | Interface to listen on (`0.0.0.0` = all; required for remote clients) |
| `FS_PORT` | `5050` | TCP port (must match the firewall rule) |
| `FS_ALLOW_REGISTRATION` | `true` | Let users create their own accounts |
| `FS_MAX_CLIENTS` | `32` | Simultaneous clients; extra connections get "server busy" |
| `FS_MAX_FILE_SIZE` | `1073741824` | Largest upload, in bytes (1 GiB) |
| `FS_CHUNK_SIZE` | `65536` | Transfer chunk size, in bytes |
| `FS_SOCKET_TIMEOUT` | `60` | Seconds of inactivity before a client is disconnected |
| `FS_STORAGE_DIR`, `FS_USERS_FILE`, `FS_METRICS_DIR` | `storage`, `users.json`, `results/raw` | Where files, accounts and measurements are kept |
| `FS_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |

**Security:** traffic is not encrypted, and anyone who can reach port 5050 can create an account. To
limit who can connect, narrow the firewall rule's source ranges to the team's IP addresses; to stop
new sign-ups, set `FS_ALLOW_REGISTRATION=false`.

## Development

```bash
scripts/setup.sh --dev          # creates .venv, installs dependencies, copies .env.example -> .env
source .venv/bin/activate
pytest                          # the whole test suite
ruff check .                    # lint
```

The tests start real servers on temporary ports, so they need no VM or network. They cover the
protocol, accounts and sign-up, file operations, sharing, concurrency (including races between
clients) and the client app's logic. The client-app tests are skipped if tkinter isn't installed.
GitHub Actions runs the linter and the tests on Python 3.10 and 3.12 for every push and pull request.
Branching, commit and review conventions: [CONTRIBUTING.md](CONTRIBUTING.md).

| Path | Contents |
|---|---|
| `server/` | `server.py` (accept loop, client threads), `auth.py` (accounts), `file_manager.py` (file operations, sharing) |
| `client/` | `gui.py` (desktop app), `client.py` (command-line client and API), `transfers.py` (chunked transfers, progress) |
| `common/` | `protocol.py` (message format, commands, status codes), `config.py` (settings, central server address) |
| `analysis/` | `metrics.py` (measurement collection), `report.py` (summaries and charts) |
| `scripts/` | `setup.sh`, `install-server.sh`, `update-server.sh`, `generate_test_files.py`, `run_experiments.py` |
| `tests/` | pytest suite |
| `docs/` | Architecture, protocol, deployment, testing plan, contributions, problem log |
| `results/`, `report/` | Selected measurements and charts; the written report and presentation |

## Documentation

- [Architecture and threading](docs/architecture.md)
- [Protocol specification](docs/protocol.md)
- [GCP deployment](docs/gcp-deployment.md)
- [Testing plan and measurement definitions](docs/testing-plan.md)
- [Problem log](docs/problem-log.md)
- [Contributions](docs/contributions.md)
- [Contributing](CONTRIBUTING.md)
