"""Repeatable client-driven performance experiments.

For every (file size, concurrency level) pair, N client threads each open
their own connection, upload a file, download it back, and delete it. Each
transfer is timed on the client and written to a CSV in the same schema as
the server's metrics, tagged with the configured concurrency level.

Example (server already running and test files generated)::

    export FS_PASSWORD=...           # never pass passwords on the command line
    python scripts/run_experiments.py --host 34.0.0.1 --user tester \
        --files test_files/*.bin --concurrency 1 2 4 8 --repeats 5

Then summarize with ``python -m analysis.report results/raw/client-*.csv``.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.metrics import MetricsRecorder
from client.client import ClientError, FileShareClient
from common.config import load_config
from common.protocol import Status


def worker(args, local: Path, level: int, recorder: MetricsRecorder, barrier: threading.Barrier,
           errors: list) -> None:
    session = uuid.uuid4().hex[:8]
    remote = f"experiment/{session}-{local.name}"
    try:
        with FileShareClient(args.host, args.port, timeout=args.timeout) as client:
            client.login(args.user, args.password)
            barrier.wait()  # start all transfers in a level together
            for command, action in (("UPLOAD", lambda: client.upload(local, remote, overwrite=True)),
                                    ("DOWNLOAD", lambda: client.download(remote, args.scratch / f"{session}.bin"))):
                status, size, start = Status.OK, local.stat().st_size, time.perf_counter()
                try:
                    action()
                except ClientError as exc:
                    status, size = exc.status, 0
                    errors.append(f"{command} {local.name}: {exc}")
                recorder.record(session=session, user=args.user, command=command, status=status,
                                num_bytes=size, duration_s=time.perf_counter() - start,
                                active_clients=level, note=local.name)
            try:
                client.delete(remote)
            except ClientError:
                pass
    except (OSError, ClientError, threading.BrokenBarrierError) as exc:
        errors.append(f"{session}: {exc}")
    finally:
        (args.scratch / f"{session}.bin").unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    central = load_config().server_host
    parser.add_argument("--host", default=central or None, required=not central,
                        help="server address (default: the central server)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("FS_PORT", "5050")))
    parser.add_argument("--user", default=os.environ.get("FS_USERNAME"), required="FS_USERNAME" not in os.environ)
    parser.add_argument("--files", nargs="+", type=Path, required=True)
    parser.add_argument("--concurrency", nargs="+", type=int, default=[1, 2, 4, 8])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--out", type=Path, default=Path("results/raw"))
    parser.add_argument("--run-id", default=time.strftime("exp%H%M%S"))
    args = parser.parse_args()
    args.password = os.environ.get("FS_PASSWORD")
    if not args.password:
        parser.error("set FS_PASSWORD in the environment")

    args.scratch = Path(tempfile.mkdtemp(prefix="fs-exp-"))
    recorder = MetricsRecorder(args.out, source="client", run_id=args.run_id)

    # Ensure the experiment folder exists.
    with FileShareClient(args.host, args.port, timeout=args.timeout) as setup:
        setup.login(args.user, args.password)
        try:
            setup.mkdir("experiment")
        except ClientError as exc:
            if exc.status != Status.CONFLICT:
                raise

    errors: list[str] = []
    for local in args.files:
        for level in args.concurrency:
            for rep in range(1, args.repeats + 1):
                print(f"{local.name}: {level} client(s), repeat {rep}/{args.repeats}", flush=True)
                barrier = threading.Barrier(level, timeout=args.timeout)
                threads = [threading.Thread(target=worker, args=(args, local, level, recorder, barrier, errors))
                           for _ in range(level)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
    args.scratch.rmdir()
    print(f"\nmeasurements written to {recorder.path}")
    if errors:
        print(f"{len(errors)} error(s):", *errors[:20], sep="\n  ")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
