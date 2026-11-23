import json
import os

import pytest

from client.client import ClientError
from common.protocol import Command, Status, recv_message, request, send_message
from server.auth import UserStore, hash_password, verify_password
from tests.conftest import PASSWORD, USERNAME


def test_hash_and_verify():
    record = hash_password("s3cret-pass")
    assert verify_password("s3cret-pass", record)
    assert not verify_password("wrong", record)
    assert record["salt"] != hash_password("s3cret-pass")["salt"]


def test_users_file_has_no_plaintext(tmp_path):
    store = UserStore(tmp_path / "users.json")
    store.add_user("carol", "plaintext-pw")
    raw = (tmp_path / "users.json").read_text()
    assert "plaintext-pw" not in raw
    assert set(json.loads(raw)["carol"]) == {"salt", "hash", "iterations"}
    assert UserStore(tmp_path / "users.json").authenticate("carol", "plaintext-pw")


@pytest.mark.parametrize("name,pw", [("bad name", "longenough"), ("ok", "short"), ("../x", "longenough")])
def test_add_user_validation(tmp_path, name, pw):
    with pytest.raises(ValueError):
        UserStore(tmp_path / "u.json").add_user(name, pw)


def test_login_success(make_client):
    client = make_client(login=False)
    client.login(USERNAME, PASSWORD)
    assert client.list_dir() == []


@pytest.mark.parametrize("user,pw", [(USERNAME, "wrong-password"), ("mallory", PASSWORD)])
def test_login_failure(make_client, user, pw):
    client = make_client(login=False)
    with pytest.raises(ClientError) as info:
        client.login(user, pw)
    assert info.value.status == Status.AUTH_FAILED


def test_commands_require_auth(make_client):
    client = make_client(login=False)
    with pytest.raises(ClientError) as info:
        client.list_dir()
    assert info.value.status == Status.AUTH_REQUIRED


def test_disconnect_after_too_many_failures(make_client):
    client = make_client(login=False)
    for _ in range(3):
        send_message(client.sock, request(Command.AUTH, username=USERNAME, password="nope"))
        assert recv_message(client.sock)["status"] == Status.AUTH_FAILED
    assert client.sock.recv(1) == b""


def test_users_are_isolated(make_client, tmp_path):
    src = tmp_path / "private.txt"
    src.write_text("alice only")
    make_client().upload(src)
    bob = make_client(user="bob", password="another-password")
    assert bob.list_dir() == []
    with pytest.raises(ClientError):
        bob.download("private.txt", tmp_path / "out.txt")


def test_running_server_sees_accounts_added_later(server, make_client):
    """Accounts added by another process (the CLI) work without a restart."""
    UserStore(server.config.users_file).add_user("newbie", "fresh-password")
    make_client(user="newbie", password="fresh-password")


def test_reload_keeps_accounts_if_file_is_corrupt(tmp_path):
    path = tmp_path / "users.json"
    store = UserStore(path)
    store.add_user("dave", "long-password")
    path.write_text("{not json")
    os.utime(path, ns=(1, 1))  # force a different mtime
    assert store.authenticate("dave", "long-password")
