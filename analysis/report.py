"""Summarize saved measurement CSVs and generate charts.

Usage::

    python -m analysis.report results/raw/*.csv --out results

Writes ``summary.csv`` plus PNG charts (requires matplotlib) to ``--out``.
Summary statistics are grouped by (source, command, file size bucket,
concurrency level) so upload/download throughput can be compared across
file sizes and numbers of simultaneous clients.
"""

from __future__ import annotations

import argparse
import csv
import statistics
from collections import defaultdict
from pathlib import Path

SUMMARY_FIELDS = [
    "source", "command", "size_bytes", "active_clients", "count", "errors",
    "mean_duration_s", "median_duration_s", "p95_duration_s",
    "mean_throughput_mbps", "median_throughput_mbps", "stdev_throughput_mbps",
]


def load_rows(paths: list[Path]) -> list[dict]:
    rows: list[dict] = []
    for path in paths:
        with open(path, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                row["status"] = int(row["status"])
                row["bytes"] = int(row["bytes"])
                row["duration_s"] = float(row["duration_s"])
                row["throughput_mbps"] = float(row["throughput_mbps"])
                row["active_clients"] = int(row["active_clients"])
                rows.append(row)
    return rows


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * pct / 100
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def summarize(rows: list[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        key = (row["source"], row["command"], row["bytes"], row["active_clients"])
        groups[key].append(row)
    summary = []
    for (source, command, size, clients), items in sorted(groups.items()):
        ok = [r for r in items if r["status"] == 200]
        durations = [r["duration_s"] for r in ok]
        rates = [r["throughput_mbps"] for r in ok]
        summary.append({
            "source": source,
            "command": command,
            "size_bytes": size,
            "active_clients": clients,
            "count": len(items),
            "errors": len(items) - len(ok),
            "mean_duration_s": round(statistics.fmean(durations), 6) if durations else 0,
            "median_duration_s": round(statistics.median(durations), 6) if durations else 0,
            "p95_duration_s": round(percentile(durations, 95), 6),
            "mean_throughput_mbps": round(statistics.fmean(rates), 3) if rates else 0,
            "median_throughput_mbps": round(statistics.median(rates), 3) if rates else 0,
            "stdev_throughput_mbps": round(statistics.stdev(rates), 3) if len(rates) > 1 else 0,
        })
    return summary


def write_summary(summary: list[dict], out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    path = out / "summary.csv"
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=SUMMARY_FIELDS)
        writer.writeheader()
        writer.writerows(summary)
    return path


def plot(summary: list[dict], out: Path, source: str = "client") -> list[Path]:
    """Throughput vs file size, and throughput vs concurrency, per command."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib not installed; skipping charts (pip install -r requirements.txt)")
        return []

    written: list[Path] = []
    rows = [r for r in summary if r["source"] == source and r["command"] in {"UPLOAD", "DOWNLOAD"}]
    if not rows:
        return written

    # Chart 1: throughput by file size (single client only).
    fig, ax = plt.subplots(figsize=(7, 4.5))
    for command in ("UPLOAD", "DOWNLOAD"):
        pts = sorted((r["size_bytes"], r["median_throughput_mbps"]) for r in rows
                     if r["command"] == command and r["active_clients"] == 1)
        if pts:
            ax.plot([p[0] / 1_048_576 for p in pts], [p[1] for p in pts], marker="o", label=command.title())
    ax.set_xscale("log")
    ax.set_xlabel("File size (MiB, log scale)")
    ax.set_ylabel("Median throughput (Mbps)")
    ax.set_title("Throughput vs. file size (1 client)")
    ax.grid(True, alpha=0.3)
    ax.legend()
    fig.tight_layout()
    path = out / f"{source}-throughput-vs-size.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    written.append(path)

    # Chart 2: per-client throughput by concurrency, one line per file size.
    for command in ("UPLOAD", "DOWNLOAD"):
        cmd_rows = [r for r in rows if r["command"] == command]
        sizes = sorted({r["size_bytes"] for r in cmd_rows})
        if not any(r["active_clients"] > 1 for r in cmd_rows):
            continue
        fig, ax = plt.subplots(figsize=(7, 4.5))
        for size in sizes:
            pts = sorted((r["active_clients"], r["median_throughput_mbps"]) for r in cmd_rows
                         if r["size_bytes"] == size)
            ax.plot([p[0] for p in pts], [p[1] for p in pts], marker="o",
                    label=f"{size / 1_048_576:g} MiB")
        ax.set_xlabel("Concurrent clients")
        ax.set_ylabel("Median per-client throughput (Mbps)")
        ax.set_title(f"{command.title()} throughput vs. concurrency")
        ax.grid(True, alpha=0.3)
        ax.legend(title="File size")
        fig.tight_layout()
        path = out / f"{source}-{command.lower()}-vs-concurrency.png"
        fig.savefig(path, dpi=150)
        plt.close(fig)
        written.append(path)
    return written


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Summarize measurement CSVs")
    parser.add_argument("csv", nargs="+", type=Path, help="measurement CSV files")
    parser.add_argument("--out", type=Path, default=Path("results"))
    parser.add_argument("--source", default="client", help="which source to chart (client/server)")
    args = parser.parse_args(argv)

    summary = summarize(load_rows(args.csv))
    print(f"wrote {write_summary(summary, args.out)}")
    for path in plot(summary, args.out, args.source):
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
