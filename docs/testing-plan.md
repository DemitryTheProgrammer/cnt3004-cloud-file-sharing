# Testing Plan

## 1. Automated tests (`pytest`)

Run locally with `pytest` and automatically on every push/PR (`.github/workflows/tests.yml`).
Tests start a real server on an ephemeral localhost port with a temporary storage directory.

| File | Covers |
|---|---|
| `tests/test_protocol.py` | Framing round-trip, truncated/oversized/malformed headers, unknown command, config parsing and validation |
| `tests/test_auth.py` | Hashing, no plaintext on disk, username/password rules, login success/failure, auth required, lockout after 3 failures, per-user isolation |
| `tests/test_file_operations.py` | Upload/download round-trip at boundary sizes (0, 1, chunk, chunk+1, multi-chunk), overwrite/conflict, size limit, delete, missing files, subfolders, listing, path traversal, checksum mismatch, metrics rows |
| `tests/test_concurrency.py` | 8 clients transferring in parallel, racing uploads to one path never corrupt it, per-path lock exclusivity, server-full rejection, active-client gauge |
| `tests/test_report.py` | Throughput units, percentile, summary statistics from a recorded CSV |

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

## 3. Performance experiments

Generate inputs and run (server on GCP, client on a team member's machine):

```bash
python scripts/generate_test_files.py --sizes 1KiB 100KiB 1MiB 10MiB 100MiB
export FS_PASSWORD=...
python scripts/run_experiments.py --host <VM_IP> --user tester \
  --files test_files/*.bin --concurrency 1 2 4 8 16 --repeats 5
python -m analysis.report results/raw/client-*.csv --out results
```

### Independent variables

| Variable | Levels |
|---|---|
| File size | 1 KiB, 100 KiB, 1 MiB, 10 MiB, 100 MiB (random bytes, so compression cannot help) |
| Concurrent clients | 1, 2, 4, 8, 16 |
| Operation | UPLOAD, DOWNLOAD |
| Repetitions | 5 per combination |

Hold constant and record in the report: VM machine type and region, client location and
network (wired/Wi-Fi), `FS_CHUNK_SIZE`, time of day.

### Measurement definitions

| Metric | Definition |
|---|---|
| **Duration** (client) | Wall-clock time from sending the request header to receiving the final OK (includes hashing for uploads, network, and server disk I/O). `time.perf_counter()`. |
| **Duration** (server) | Time from receiving the request header to sending the final response. Excludes client-side hashing and network latency of the first header. |
| **Throughput** | `bytes × 8 / duration / 10⁶` → **Mbps** (decimal megabits per second). |
| **Per-client throughput** | Throughput of one client's transfer while `active_clients` transfers ran concurrently. |
| **Aggregate throughput** | Sum of per-client throughput at a given concurrency level (≈ per-client × N). |
| **active_clients** | Client CSV: the configured concurrency level. Server CSV: connected clients at the moment the command finished. |
| **Error rate** | Rows with `status ≠ 200` ÷ total rows for a group. |
| **Statistics** | mean, median, p95 duration; mean, median, standard deviation of throughput. Medians are used in charts because they resist outliers from network jitter. |

### Expected observations / hypotheses

1. Small files are dominated by round-trip latency → low Mbps; throughput rises with size and plateaus near the link bandwidth.
2. Per-client throughput falls roughly as 1/N once the VM's network egress or the client's uplink saturates; aggregate throughput plateaus.
3. Uploads are slower than downloads on typical residential links (asymmetric bandwidth).
