import os
import threading

from client.client import ClientError
from common.protocol import Status
from server.file_manager import FileManager, FileManagerError


def test_many_clients_upload_and_download_in_parallel(make_client, tmp_path):
    n = 8
    sources = []
    for i in range(n):
        p = tmp_path / f"src{i}.bin"
        p.write_bytes(os.urandom(100_000 + i))
        sources.append(p)
    clients = [make_client() for _ in range(n)]
    errors: list[Exception] = []
    barrier = threading.Barrier(n)

    def work(i):
        try:
            barrier.wait()
            clients[i].upload(sources[i], f"f{i}.bin")
            out = tmp_path / f"out{i}.bin"
            clients[i].download(f"f{i}.bin", out)
            assert out.read_bytes() == sources[i].read_bytes()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors
    assert len(clients[0].list_dir()) == n


def test_concurrent_uploads_to_same_path_never_corrupt(make_client, tmp_path):
    n = 6
    data = [os.urandom(80_000) for _ in range(n)]
    clients = [make_client() for _ in range(n)]
    results: list[str] = []
    barrier = threading.Barrier(n)

    def work(i):
        src = tmp_path / f"v{i}.bin"
        src.write_bytes(data[i])
        barrier.wait()
        try:
            clients[i].upload(src, "shared.bin", overwrite=True)
            results.append("ok")
        except ClientError as exc:
            assert exc.status == Status.CONFLICT
            results.append("conflict")

    threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert "ok" in results and len(results) == n
    out = tmp_path / "final.bin"
    clients[0].download("shared.bin", out)
    assert out.read_bytes() in data  # always one complete version


def test_path_lock_is_exclusive(tmp_path):
    fm = FileManager(tmp_path, max_file_size=100)
    first = fm.begin_upload("alice", "x.txt", 1)
    try:
        fm.begin_upload("alice", "x.txt", 1, overwrite=True)
        raise AssertionError("second upload should conflict")
    except FileManagerError as exc:
        assert exc.status == Status.CONFLICT
    first.abort()
    fm.begin_upload("alice", "x.txt", 1).abort()


def test_server_rejects_when_full(config, tmp_path):
    from dataclasses import replace

    from analysis.metrics import MetricsRecorder
    from client.client import FileShareClient
    from server.server import FileShareServer

    cfg = replace(config, max_clients=1)
    srv = FileShareServer(cfg, metrics=MetricsRecorder(cfg.metrics_dir, enabled=False))
    srv.start_background()
    try:
        first = FileShareClient(*srv.address).connect()
        try:
            FileShareClient(*srv.address).connect()
            raise AssertionError("second client should be rejected")
        except ClientError as exc:
            assert exc.status == Status.SERVER_ERROR
        first.close()
    finally:
        srv.shutdown()


def test_active_client_gauge(server, make_client):
    import time

    clients = [make_client() for _ in range(3)]
    # Handler threads update the gauge on their own schedule; wait, don't sleep blindly.
    deadline = time.time() + 5
    while server.metrics.active_clients != 3 and time.time() < deadline:
        time.sleep(0.02)
    assert server.metrics.active_clients == 3
    for c in clients:
        c.close()
    deadline = time.time() + 2
    while server.metrics.active_clients and time.time() < deadline:
        time.sleep(0.02)
    assert server.metrics.active_clients == 0
