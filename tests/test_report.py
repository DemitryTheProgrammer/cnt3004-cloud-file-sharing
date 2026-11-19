from analysis.metrics import MetricsRecorder, throughput_mbps
from analysis.report import load_rows, percentile, summarize, write_summary


def test_throughput_units():
    assert throughput_mbps(1_000_000, 1.0) == 8.0
    assert throughput_mbps(10, 0) == 0.0


def test_percentile():
    assert percentile([1, 2, 3, 4, 5], 50) == 3
    assert percentile([], 95) == 0.0


def test_summary_from_recorded_csv(tmp_path):
    rec = MetricsRecorder(tmp_path, source="client")
    for d in (1.0, 2.0, 4.0):
        rec.record(session="s", user="u", command="UPLOAD", status=200, num_bytes=1_000_000,
                   duration_s=d, active_clients=2)
    rec.record(session="s", user="u", command="UPLOAD", status=409, num_bytes=1_000_000,
               duration_s=0.1, active_clients=2)
    summary = summarize(load_rows([rec.path]))
    assert len(summary) == 1
    row = summary[0]
    assert row["count"] == 4 and row["errors"] == 1
    assert row["median_duration_s"] == 2.0
    assert (tmp_path / "out" / "summary.csv") == write_summary(summary, tmp_path / "out")
