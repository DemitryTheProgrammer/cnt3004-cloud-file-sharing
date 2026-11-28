import csv
import os
import statistics
import sys

SUMMARY_FIELDS = [
    "source", "command", "size_bytes", "active_clients", "count", "errors",
    "mean_duration_s", "median_duration_s", "p95_duration_s",
    "mean_throughput_mbps", "median_throughput_mbps", "stdev_throughput_mbps"
]


def percentile(vals, pct):
    if not vals:
        return 0.0
    s = sorted(vals)
    k = (len(s) - 1) * pct / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def main():
    out_dir = "results"
    source = "client"
    files = []
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--out":
            out_dir = args[i + 1]
            i += 2
        elif args[i] == "--source":
            source = args[i + 1]
            i += 2
        else:
            files.append(args[i])
            i += 1

    groups = {}
    for path in files:
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                key = (r["source"], r["command"], int(r["bytes"]), int(r["active_clients"]))
                groups.setdefault(key, []).append({
                    "status": int(r["status"]),
                    "duration_s": float(r["duration_s"]),
                    "throughput_mbps": float(r["throughput_mbps"]),
                })

    summary = []
    for (src, cmd, size, clients), items in sorted(groups.items()):
        ok = [x for x in items if x["status"] == 200]
        durs = [x["duration_s"] for x in ok]
        rates = [x["throughput_mbps"] for x in ok]
        summary.append({
            "source": src, "command": cmd, "size_bytes": size, "active_clients": clients,
            "count": len(items), "errors": len(items) - len(ok),
            "mean_duration_s": round(statistics.fmean(durs), 6) if durs else 0,
            "median_duration_s": round(statistics.median(durs), 6) if durs else 0,
            "p95_duration_s": round(percentile(durs, 95), 6),
            "mean_throughput_mbps": round(statistics.fmean(rates), 3) if rates else 0,
            "median_throughput_mbps": round(statistics.median(rates), 3) if rates else 0,
            "stdev_throughput_mbps": round(statistics.stdev(rates), 3) if len(rates) > 1 else 0,
        })

    os.makedirs(out_dir, exist_ok=True)
    out_csv = os.path.join(out_dir, "summary.csv")
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SUMMARY_FIELDS)
        w.writeheader()
        w.writerows(summary)
    print("wrote", out_csv)

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return

    rows = [r for r in summary if r["source"] == source and r["command"] in ("UPLOAD", "DOWNLOAD")]
    if not rows:
        return

    plt.figure(figsize=(7, 4.5))
    for cmd in ("UPLOAD", "DOWNLOAD"):
        pts = sorted((r["size_bytes"], r["median_throughput_mbps"]) for r in rows
                     if r["command"] == cmd and r["active_clients"] == 1)
        if pts:
            plt.plot([p[0] / 1_048_576 for p in pts], [p[1] for p in pts], marker="o", label=cmd.title())
    plt.xscale("log")
    plt.xlabel("File size (MiB, log scale)")
    plt.ylabel("Median throughput (Mbps)")
    plt.title("Throughput vs. file size (1 client)")
    plt.grid(True, alpha=0.3)
    plt.legend()
    plt.tight_layout()
    p1 = os.path.join(out_dir, f"{source}-throughput-vs-size.png")
    plt.savefig(p1, dpi=150)
    plt.close()
    print("wrote", p1)

    for cmd in ("UPLOAD", "DOWNLOAD"):
        cmd_rows = [r for r in rows if r["command"] == cmd]
        if not any(r["active_clients"] > 1 for r in cmd_rows):
            continue
        plt.figure(figsize=(7, 4.5))
        for size in sorted({r["size_bytes"] for r in cmd_rows}):
            pts = sorted((r["active_clients"], r["median_throughput_mbps"]) for r in cmd_rows
                         if r["size_bytes"] == size)
            plt.plot([p[0] for p in pts], [p[1] for p in pts], marker="o", label=f"{size / 1_048_576:g} MiB")
        plt.xlabel("Concurrent clients")
        plt.ylabel("Median per-client throughput (Mbps)")
        plt.title(f"{cmd.title()} throughput vs. concurrency")
        plt.grid(True, alpha=0.3)
        plt.legend(title="File size")
        plt.tight_layout()
        p2 = os.path.join(out_dir, f"{source}-{cmd.lower()}-vs-concurrency.png")
        plt.savefig(p2, dpi=150)
        plt.close()
        print("wrote", p2)


if __name__ == "__main__":
    main()