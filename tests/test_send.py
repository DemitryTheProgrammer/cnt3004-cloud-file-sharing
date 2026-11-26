"""Sending a file from one user to another (the SEND command)."""

import hashlib
import os
import threading

import pytest

from client.client import ClientError
from common.protocol import Status
from server.file_manager import FileManager, FileManagerError

BOB = ("bob", "another-password")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def alice_file(client, tmp_path):
    src = tmp_path / "report.pdf"
    src.write_bytes(os.urandom(200_000))
    client.upload(src)
    return src


def test_recipient_gets_an_identical_copy_and_sender_keeps_the_original(client, make_client, alice_file, tmp_path):
    result = client.send("report.pdf", "bob")
    assert result["saved_as"] == "Received/from-alice/report.pdf"
    assert result["size"] == alice_file.stat().st_size

    bob = make_client(user=BOB[0], password=BOB[1])
    assert [e["name"] for e in bob.list_dir()] == ["Received"]
    assert [e["name"] for e in bob.list_dir("Received/from-alice")] == ["report.pdf"]
    out = tmp_path / "bob-copy.pdf"
    bob.download("Received/from-alice/report.pdf", out)
    assert sha(out) == sha(alice_file)
    assert [e["name"] for e in client.list_dir()] == ["report.pdf"]  # alice still has hers


def test_the_copy_is_independent(client, make_client, alice_file):
    client.send("report.pdf", "bob")
    client.delete("report.pdf")  # alice deleting hers doesn't touch bob's
    bob = make_client(user=BOB[0], password=BOB[1])
    assert [e["name"] for e in bob.list_dir("Received/from-alice")] == ["report.pdf"]
    bob.delete("Received/from-alice/report.pdf")  # and bob can delete his
    assert bob.list_dir("Received/from-alice") == []


def test_nobody_else_can_see_a_sent_file(client, make_client, server, alice_file):
    server.users.add_user("carol", "carol-password")
    client.send("report.pdf", "bob")
    carol = make_client(user="carol", password="carol-password")
    assert carol.list_dir() == []
    with pytest.raises(ClientError) as info:
        carol.list_dir("../bob/Received")
    assert info.value.status == Status.BAD_REQUEST


def test_sending_the_same_name_again_never_overwrites(client, make_client, tmp_path):
    for version, name in enumerate(["notes.txt", "notes.txt", "notes.txt", "README", "README"]):
        src = tmp_path / name
        src.write_text(f"version {version}")
        client.upload(src, overwrite=True)
        client.send(name, "bob")
    bob = make_client(user=BOB[0], password=BOB[1])
    names = sorted(e["name"] for e in bob.list_dir("Received/from-alice"))
    assert names == ["README", "README (2)", "notes (2).txt", "notes (3).txt", "notes.txt"]


def test_files_in_subfolders_can_be_sent(client, make_client, tmp_path):
    client.mkdir("docs")
    src = tmp_path / "plan.txt"
    src.write_text("plan")
    client.upload(src, "docs/plan.txt")
    assert client.send("docs/plan.txt", "bob")["saved_as"] == "Received/from-alice/plan.txt"


@pytest.mark.parametrize("path,to,status", [
    ("report.pdf", "nobody", Status.NOT_FOUND),        # no such user
    ("report.pdf", "Bob", Status.NOT_FOUND),           # usernames are exact
    ("report.pdf", "alice", Status.BAD_REQUEST),       # yourself
    ("report.pdf", "", Status.BAD_REQUEST),            # no recipient
    ("missing.txt", "bob", Status.NOT_FOUND),          # no such file
    ("../bob/secret.txt", "bob", Status.BAD_REQUEST),  # path escape
])
def test_bad_sends_are_refused(client, alice_file, path, to, status):
    with pytest.raises(ClientError) as info:
        client.send(path, to)
    assert info.value.status == status


def test_folders_cannot_be_sent(client):
    client.mkdir("docs")
    with pytest.raises(ClientError) as info:
        client.send("docs", "bob")
    assert info.value.status == Status.NOT_FOUND


def test_send_requires_login(make_client):
    with pytest.raises(ClientError) as info:
        make_client(login=False).send("report.pdf", "bob")
    assert info.value.status == Status.AUTH_REQUIRED


def test_concurrent_sends_of_one_name_all_arrive(make_client, server, tmp_path):
    """Several senders racing to drop 'data.bin' on bob: every copy arrives, none is lost."""
    n = 6
    senders = []
    for i in range(n):
        name = f"user{i}"
        server.users.add_user(name, "sender-password")
        c = make_client(user=name, password="sender-password")
        src = tmp_path / f"{name}.bin"
        src.write_bytes(os.urandom(50_000))
        c.upload(src, "data.bin")
        senders.append(c)
    # Also make one sender send the same name several times at once from separate connections.
    extra = [make_client(user="user0", password="sender-password") for _ in range(3)]
    barrier, errors = threading.Barrier(n + len(extra)), []

    def work(c):
        try:
            barrier.wait()
            c.send("data.bin", "bob")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(c,)) for c in senders + extra]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert not errors
    bob = make_client(user=BOB[0], password=BOB[1])
    assert len(bob.list_dir("Received/from-user0")) == 4  # data.bin, (2), (3), (4)
    for i in range(1, n):
        assert [e["name"] for e in bob.list_dir(f"Received/from-user{i}")] == ["data.bin"]


def test_send_is_recorded_in_metrics(client, alice_file, server):
    import time

    client.send("report.pdf", "bob")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        rows = server.metrics.path.read_text().splitlines()
        if any(f",SEND,200,{alice_file.stat().st_size}," in r for r in rows):
            break
        time.sleep(0.01)
    assert any(f",SEND,200,{alice_file.stat().st_size}," in r for r in rows)


def test_a_file_named_received_gives_a_clear_error(tmp_path):
    fm = FileManager(tmp_path, max_file_size=1000)
    (fm.home("alice") / "a.txt").write_text("hi")
    (fm.home("bob") / "Received").write_text("not a folder")
    with pytest.raises(FileManagerError) as info:
        fm.send_file("alice", "a.txt", "bob")
    assert info.value.status == Status.CONFLICT


def test_no_temporary_files_are_left_behind(tmp_path):
    fm = FileManager(tmp_path, max_file_size=1000)
    (fm.home("alice") / "a.txt").write_text("hi")
    for _ in range(3):
        fm.send_file("alice", "a.txt", "bob")
    inbox = fm.home("bob") / "Received" / "from-alice"
    assert sorted(p.name for p in inbox.iterdir()) == ["a (2).txt", "a (3).txt", "a.txt"]
