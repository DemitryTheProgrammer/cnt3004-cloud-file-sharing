# Testing Plan

## 1. Automated tests (`pytest`)

Run locally with `pytest` and automatically on every push/PR (`.github/workflows/tests.yml`).
Tests start a real server on an ephemeral localhost port with a temporary storage directory.

| File | Covers |
|---|---|
| `tests/test_protocol.py` | Framing round-trip, truncated/oversized/malformed headers, unknown command, config parsing and validation |
| `tests/test_auth.py` | Hashing, no plaintext on disk, username/password rules, login success/failure, auth required, lockout after 3 failures, per-user isolation |
| `tests/test_file_operations.py` | Upload/download round-trip at boundary sizes (0, 1, chunk, chunk+1, multi-chunk), overwrite/conflict, size limit, delete, missing files, subfolders, listing, path traversal, checksum mismatch |
| `tests/test_concurrency.py` | 8 clients transferring in parallel, racing uploads to one path never corrupt it, per-path lock exclusivity, server-full rejection |
| `tests/test_send.py` | Sending files between users: identical independent copies, privacy, never overwriting, concurrent sends, bad recipients |
| `tests/test_gui.py` | Client app logic: background worker, paths, keeping file extensions, create-account checks (skipped without tkinter) |

## 2. Manual functional checklist (on the GCP VM)

| # | Case | Expected |
|---|---|---|
| F1 | Login with valid credentials | `logged in as …` |
| F2 | Login with wrong password ×3 | `401` ×3 then disconnected |
| F3 | `upload` small text file, `dir` | File listed with correct size |
| F4 | `download` it to a new path; compare with `sha256sum` | Identical |
| F5 | `upload` same name again | `409`; succeeds with `--overwrite` |
| F6 | `mkdir a`, `mkdir a/b`, upload into `a/b`, `dir a/b` | File listed |
| F7 | `rmdir a` | `409 not empty`; `rmdir a -r` succeeds |
| F8 | `download ../../etc/passwd` | `400` |
| F9 | Kill client mid-upload (Ctrl+C) | No partial file appears in `dir` |
| F10 | Two users | Neither sees the other's files |
