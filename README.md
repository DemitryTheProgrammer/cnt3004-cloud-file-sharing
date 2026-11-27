# cnt3004-cloud-file-sharing

A multithreaded Python file-sharing system deployed on Google Cloud Compute Engine,
with authenticated client access and network performance analysis.

## Team

| Name | GitHub | Role |
|---|---|---|
| `Demitry Box-Louine` | `DemitryTheProgrammer` | `Server Designer` |
| `Evan Owens` | `EGO18` | `Client Designer` |
| `Magdalene Symanski` | `Network Analysis Designer` | |
| `Luke Vitta` | `Data Reporter` | |

Individual contributions: [docs/contributions.md](docs/contributions.md).

## Features

- TCP server with one thread per client and a configurable connection limit
- Salted PBKDF2-SHA256 password authentication; each user has a private folder
- Upload, download, delete, directory listing, create/delete subfolders
- Chunked transfers with progress bars and end-to-end SHA-256 verification
- Atomic uploads (no partial files) and per-path locking for concurrent clients
- Server- and client-side performance metrics in CSV, with summary statistics and charts

## Repository layout

| Path | Purpose |
|---|---|
| `server/` | `server.py` (accept loop, client threads), `auth.py` (accounts), `file_manager.py` (file ops) |
| `client/` | `client.py` (CLI + API), `transfers.py` (chunked I/O, progress) |
| `common/` | `protocol.py` (wire format, commands, status codes), `config.py` (settings) |
| `analysis/` | `metrics.py` (measurement collection), `report.py` (summaries, charts) |
| `tests/` | pytest suite: protocol, file operations, authentication, concurrency |
| `scripts/` | `setup.sh`, `generate_test_files.py`, `run_experiments.py` |
| `docs/` | Architecture, protocol, deployment, testing plan, contributions, problem log |
| `results/` | Selected measurement CSVs and charts |
| `report/` | Written report and presentation |

## Setup

Requires Python 3.10+.

```bash
git clone https://github.com/<OWNER>/cnt3004-cloud-file-sharing.git
cd cnt3004-cloud-file-sharing
scripts/setup.sh --dev          # creates .venv, installs deps, copies .env.example -> .env
source .venv/bin/activate
```

Edit `.env` as needed (see [.env.example](.env.example) for every setting).

## Commands

| Task | Command |
|---|---|
| Add / reset a user (admin, on the VM) | `python -m server.auth add <username>` |
| Create your own account (command line) | `python -m client.client --register --user <username>` |
| List / remove users | `python -m server.auth list` · `python -m server.auth remove <username>` |
| Install the server on the VM (runs at boot) | `bash scripts/install-server.sh` |
| Update the server on the VM | `bash scripts/update-server.sh` |
| Run the server in the foreground (debugging) | `python -m server.server` |
| Client app (GUI) | `python -m client.gui` |
| Interactive client | `python -m client.client --user <username>` |
| One-shot client command | `python -m client.client --user <username> upload notes.txt` |
| Run tests | `pytest` |
| Lint | `ruff check .` |
| Generate test files | `python scripts/generate_test_files.py` |
| Run experiments | `python scripts/run_experiments.py --user <u> --files test_files/*.bin` |
| Summarize + chart | `python -m analysis.report results/raw/client-*.csv --out results` |

Client shell commands: `upload <local> [remote] [--overwrite]`, `download <remote> [local]`,
`delete <remote>`, `send <remote> <username>`, `dir [folder]`, `mkdir <folder>`, `rmdir <folder> [-r]`,
`help`, `quit`.
Set `FS_PASSWORD` in your shell to skip the password prompt in scripts.

## Central server

There is one server: the Google Cloud Compute Engine VM. It runs as a system service
(`scripts/install-server.sh`), starts at boot, and stores every user's files. Its address is set once
in `common/config.py` (`CENTRAL_SERVER_HOST`), so all clients connect to it automatically; `--host`
or `FS_SERVER_HOST` override it, e.g. `127.0.0.1` from a shell on the VM. Setup:
[docs/gcp-deployment.md](docs/gcp-deployment.md).

## Client app

`python -m client.gui` opens a window already pointed at the central server: enter your username and
password and **Connect**. New users click **Create account…**, choose a username and password, and
enter the invite code if the server admin gave them one; they are logged in straight away. It uses tkinter, which comes with Python on Windows and macOS (on
Debian/Ubuntu: `sudo apt-get install python3-tk`).

The window lists your files and folders: double-click a folder to open it, use **Upload…** (several
files at once) and **Download…**, **New folder**, and **Delete**. A progress bar shows transfer
speed, and downloads are checked with SHA-256. Your username is remembered in
`~/.fileshare_client.json`; the password is never saved.

**Sharing with another user:** select a file, click **Send to…** and type their username. They get their
own copy in their `Received/from-<your username>` folder (you keep yours); nobody else can see it.
Sending the same name again never overwrites what they already have: the new copy is saved as
`name (2).ext`.

## Demo

1. **Server (GCP VM)**: already running as a service (see
   [docs/gcp-deployment.md](docs/gcp-deployment.md)). Add a demo account and follow the log:
   ```bash
   .venv/bin/python -m server.auth add demo
   sudo journalctl -u fileshare -f
   ```
2. **Client A** (laptop), using the app (`python -m client.gui`) or the shell:
   ```bash
   python -m client.client --user demo
   demo@<VM_IP>> mkdir reports
   demo@<VM_IP>> upload test_files/test_10MiB.bin reports/big.bin
   demo@<VM_IP>> dir reports
   ```
3. **Client B** at the same time downloads `reports/big.bin` — show the server log
   with two client threads active.
4. Show a rejected login (wrong password) and a blocked `download ../../etc/passwd`.
5. Run a short experiment and open the generated charts in `results/`.

## Documentation

- [Architecture & threading](docs/architecture.md)
- [Protocol specification](docs/protocol.md)
- [GCP deployment](docs/gcp-deployment.md)
- [Testing plan & measurement definitions](docs/testing-plan.md)
- [Problem log](docs/problem-log.md)
- [Contributing](CONTRIBUTING.md)
