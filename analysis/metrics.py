import csv
import os
import threading
import time
from datetime import datetime, timezone

FIELDS = [
    "timestamp", "source", "session", "user", "command",
    "status", "bytes", "duration_s", "throughput_mbps",
    "active_clients", "run_id", "note"
]


def calc_mbps(num_bytes, seconds):
    return round((num_bytes * 8 / 1_000_000) / seconds, 3) if seconds > 0 else 0.0


class MetricsRecorder:
    def __init__(self, out_dir, source="server", run_id=""):
        self.source = source
        self.run_id = run_id
        self.lock = threading.Lock()
        self.active_clients = 0
        os.makedirs(out_dir, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
        name = f"{source}-{stamp}-{run_id}.csv" if run_id else f"{source}-{stamp}.csv"
        self.path = os.path.join(out_dir, name)
        with open(self.path, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(FIELDS)

    def client_connected(self):
        with self.lock:
            self.active_clients += 1
            return self.active_clients

    def client_disconnected(self):
        with self.lock:
            self.active_clients = max(0, self.active_clients - 1)
            return self.active_clients

    def record(self, session, user, command, status, num_bytes, duration_s, active_clients=None, note=""):
        if active_clients is None:
            active_clients = self.active_clients
        row = [
            datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            self.source, session, user, command,
            int(status), int(num_bytes), round(duration_s, 6),
            calc_mbps(num_bytes, duration_s), int(active_clients),
            self.run_id, note
        ]
        with self.lock:
            with open(self.path, "a", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(row)