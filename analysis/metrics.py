"""Thread-safe collection of performance measurements.

The server creates one :class:`MetricsRecorder` at startup; every client
thread records one row per completed command. The client and experiment
scripts use the same recorder so server-side and client-side CSVs share a
schema and can be compared directly by ``analysis/report.py``.
"""

from __future__ import annotations

import csv
import threading
import time
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing_extensions import Self


@dataclass
class Measurement:
    timestamp: str
    source: str  # "server" or "client"
    session: str
    user: str
    command: str
    status: int
    bytes: int
    duration_s: float
    throughput_mbps: float
    active_clients: int
    run_id: str = ""
    note: str = ""


FIELDNAMES = [f.name for f in fields(Measurement)]


def throughput_mbps(num_bytes: int, seconds: float) -> float:
    """Megabits per second (10^6 bits), the unit used throughout the report."""
    return (num_bytes * 8 / 1_000_000) / seconds if seconds > 0 else 0.0


class Timer:
    """``with Timer() as t: ...`` then read ``t.elapsed``."""

    def __enter__(self) -> Self:
        self.start = time.perf_counter()
        self.elapsed = 0.0
        return self

    def __exit__(self, *exc) -> None:
        self.elapsed = time.perf_counter() - self.start


class MetricsRecorder:
    def __init__(self, output_dir: Path, source: str = "server", run_id: str = "", enabled: bool = True):
        self.source = source
        self.run_id = run_id
        self.enabled = enabled
        self._lock = threading.Lock()
        self._active = 0
        self.path: Path | None = None
        if enabled:
            output_dir = Path(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
            self.path = output_dir / f"{source}-{stamp}{'-' + run_id if run_id else ''}.csv"
            with open(self.path, "w", newline="", encoding="utf-8") as fh:
                csv.DictWriter(fh, fieldnames=FIELDNAMES).writeheader()

    # Active-connection gauge so each row records the concurrency level.
    def client_connected(self) -> int:
        with self._lock:
            self._active += 1
            return self._active

    def client_disconnected(self) -> int:
        with self._lock:
            self._active = max(0, self._active - 1)
            return self._active

    @property
    def active_clients(self) -> int:
        with self._lock:
            return self._active

    def record(
        self,
        *,
        session: str,
        user: str,
        command: str,
        status: int,
        num_bytes: int,
        duration_s: float,
        active_clients: int | None = None,
        note: str = "",
    ) -> Measurement:
        row = Measurement(
            timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            source=self.source,
            session=session,
            user=user,
            command=command,
            status=int(status),
            bytes=num_bytes,
            duration_s=round(duration_s, 6),
            throughput_mbps=round(throughput_mbps(num_bytes, duration_s), 3),
            active_clients=self.active_clients if active_clients is None else active_clients,
            run_id=self.run_id,
            note=note,
        )
        if self.enabled and self.path is not None:
            with self._lock, open(self.path, "a", newline="", encoding="utf-8") as fh:
                csv.DictWriter(fh, fieldnames=FIELDNAMES).writerow(asdict(row))
        return row


def init_metrics(config, source: str = "server", run_id: str = "") -> MetricsRecorder:
    """Create the recorder from a :class:`common.config.Config`."""
    return MetricsRecorder(config.metrics_dir, source=source, run_id=run_id)
