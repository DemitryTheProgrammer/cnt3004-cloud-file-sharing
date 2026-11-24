# cnt3004-cloud-file-sharing

A multithreaded Python file-sharing system deployed on Google Cloud Compute Engine,
with authenticated client access and network performance analysis.

## Team

| Name | GitHub | Role |
|---|---|---|
| `Demitry Box-Louine` | `DemitryTheProgrammer` | `Server Designer` |
| `Evan Owens` | `EGO18` | `Client Designer` |
| `<Name 3>` | `<handle>` | |
| `<Name 4>` | `<handle>` | |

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
| Add / reset a user | `python -m server.auth add <username>` |
| List / remove users | `python -m server.auth list` · `python -m server.auth remove <username>` |
| Start the server | `python -m server.server [--host 0.0.0.0] [--port 5050]` |
| Client app (GUI) | `python -m client.gui` |
| Server control panel (GUI) | `python -m server.gui` |
| Interactive client | `python -m client.client --host <ip> --user <username>` |
| One-shot client command | `python -m client.client --host <ip> --user <username> upload notes.txt` |
| Run tests | `pytest` |
| Lint | `ruff check .` |
| Generate test files | `python scripts/generate_test_files.py` |
| Run experiments | `python scripts/run_experiments.py --host <ip> --user <u> --files test_files/*.bin` |
| Summarize + chart | `python -m analysis.report results/raw/client-*.csv --out results` |

Client shell commands: `upload <local> [remote] [--overwrite]`, `download <remote> [local]`,
`delete <remote>`, `dir [folder]`, `mkdir <folder>`, `rmdir <folder> [-r]`, `help`, `quit`.
Set `FS_PASSWORD` in your shell to skip the password prompt in scripts.

## Desktop apps

Both apps use tkinter, which comes with Python on Windows and macOS. On Debian/Ubuntu install it with
`sudo apt-get install python3-tk`.

**Client** — `python -m client.gui`. Enter the server address, port, username and password, then
**Connect**. The window lists your files and folders: double-click a folder to open it, use
**Upload…** (several files at once) and **Download…**, **New folder**, and **Delete**. A progress bar
shows transfer speed, and downloads are checked with SHA-256. The last server and username are
remembered in `~/.fileshare_client.json` (the password is never saved).

**Server** — `python -m server.gui`. Start/stop the server, see how many clients are connected,
follow the live log, and add or remove users. It reads the same `.env` settings as
`python -m server.server`. A Compute Engine VM has no screen, so run the command-line server there;
the server window is for running a server on a desktop or laptop (local testing and demos).

## Demo

1. **Server (GCP VM)** — see [docs/gcp-deployment.md](docs/gcp-deployment.md):
   ```bash
   python -m server.auth add demo
   python -m server.server
   ```
2. **Client A** (laptop):
   ```bash
   python -m client.client --host <VM_IP> --user demo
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
