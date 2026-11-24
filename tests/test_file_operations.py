import os
import time

import pytest

from client.client import ClientError
from common.protocol import Status
from server.file_manager import FileManager, FileManagerError


@pytest.fixture
def payload(tmp_path):
    def make(name="data.bin", size=50_000):
        path = tmp_path / name
        path.write_bytes(os.urandom(size))
        return path
    return make


@pytest.mark.parametrize("size", [0, 1, 4096, 4097, 200_000])
def test_upload_download_round_trip(client, payload, tmp_path, size):
    src = payload(size=size)
    up = client.upload(src, "copy.bin")
    assert up["size"] == size
    out = tmp_path / "downloaded.bin"
    down = client.download("copy.bin", out)
    assert out.read_bytes() == src.read_bytes()
    assert down["sha256"] == up["sha256"]


def test_upload_conflict_and_overwrite(client, payload):
    src = payload()
    client.upload(src, "f.bin")
    with pytest.raises(ClientError) as info:
        client.upload(src, "f.bin")
    assert info.value.status == Status.CONFLICT
    client.upload(src, "f.bin", overwrite=True)


def test_upload_too_large(client, payload, server):
    big = payload(size=server.config.max_file_size + 1)
    with pytest.raises(ClientError) as info:
        client.upload(big)
    assert info.value.status == Status.TOO_LARGE
    client.list_dir()  # connection still usable


def test_delete(client, payload):
    client.upload(payload(), "gone.bin")
    client.delete("gone.bin")
    assert client.list_dir() == []
    with pytest.raises(ClientError) as info:
        client.delete("gone.bin")
    assert info.value.status == Status.NOT_FOUND


def test_download_missing(client, tmp_path):
    with pytest.raises(ClientError) as info:
        client.download("nope.txt", tmp_path / "x")
    assert info.value.status == Status.NOT_FOUND
    assert not (tmp_path / "x").exists()


def test_subfolders_and_listing(client, payload):
    client.mkdir("docs")
    client.mkdir("docs/2026")
    client.upload(payload(size=10), "docs/2026/a.bin")
    assert [e["name"] for e in client.list_dir()] == ["docs"]
    listing = client.list_dir("docs/2026")
    assert listing[0]["name"] == "a.bin" and listing[0]["size"] == 10
    with pytest.raises(ClientError) as info:
        client.rmdir("docs")
    assert info.value.status == Status.CONFLICT
    client.rmdir("docs", recursive=True)
    assert client.list_dir() == []


def test_mkdir_missing_parent_and_duplicate(client):
    with pytest.raises(ClientError):
        client.mkdir("a/b")
    client.mkdir("a")
    with pytest.raises(ClientError) as info:
        client.mkdir("a")
    assert info.value.status == Status.CONFLICT


@pytest.mark.parametrize("bad", ["../escape.txt", "a/../../x", "", "/", ".upload-x"])
def test_path_traversal_rejected(tmp_path, bad):
    fm = FileManager(tmp_path / "root", max_file_size=100)
    with pytest.raises(FileManagerError) as info:
        fm.resolve("alice", bad)
    assert info.value.status == Status.BAD_REQUEST


def test_absolute_path_stays_in_home(tmp_path):
    fm = FileManager(tmp_path / "root", max_file_size=100)
    assert fm.resolve("alice", "/etc/passwd") == (tmp_path / "root" / "alice" / "etc" / "passwd").resolve()


def test_checksum_mismatch_discards_upload(tmp_path):
    fm = FileManager(tmp_path / "root", max_file_size=100)
    handle = fm.begin_upload("alice", "f.txt", 3)
    handle.write(b"abc")
    with pytest.raises(FileManagerError) as info:
        handle.commit("0" * 64)
    assert info.value.status == Status.CHECKSUM_MISMATCH
    assert fm.list_dir("alice") == []


def test_metrics_recorded(client, payload, server):
    client.upload(payload(size=1000), "m.bin")
    # The server writes the row after sending its final reply (so the timing
    # includes that reply), so the row can appear slightly after upload() returns.
    deadline = time.monotonic() + 5
    while True:
        rows = server.metrics.path.read_text().splitlines()
        if any(",UPLOAD,200,1000," in r for r in rows[1:]) or time.monotonic() > deadline:
            break
        time.sleep(0.01)
    assert rows[0].startswith("timestamp,source")
    assert any(",UPLOAD,200,1000," in r for r in rows[1:])
