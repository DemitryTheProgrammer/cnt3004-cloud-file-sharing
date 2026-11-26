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


# ------------------------------------------------------------ self-registration
def test_create_user_never_replaces_an_existing_account(tmp_path):
    from server.auth import UserExistsError

    store = UserStore(tmp_path / "users.json")
    store.create_user("carol", "first-password")
    for taken in ("carol", "CAROL"):  # names differing only in case count as taken
        with pytest.raises(UserExistsError):
            store.create_user(taken, "second-password")
    assert store.authenticate("carol", "first-password")
    assert not store.authenticate("carol", "second-password")


def test_register_creates_account_and_logs_in(make_client, tmp_path):
    client = make_client(login=False)
    client.register("newuser", "brand-new-pw")
    assert client.list_dir() == []  # already logged in
    src = tmp_path / "hello.txt"
    src.write_text("hi")
    client.upload(src)
    # The new account works for a normal login on a fresh connection.
    other = make_client(user="newuser", password="brand-new-pw")
    assert [e["name"] for e in other.list_dir()] == ["hello.txt"]


@pytest.mark.parametrize("name,pw,status", [
    (USERNAME, "some-password", Status.CONFLICT),          # taken
    ("bad name", "long-enough-pw", Status.BAD_REQUEST),    # space in username
    ("shorty", "short", Status.BAD_REQUEST),               # password too short
])
def test_register_rejects_bad_requests(make_client, server, name, pw, status):
    client = make_client(login=False)
    with pytest.raises(ClientError) as info:
        client.register(name, pw)
    assert info.value.status == status
    assert server.users.authenticate(USERNAME, PASSWORD)  # existing account untouched


def test_register_twice_or_while_logged_in_is_refused(make_client):
    client = make_client(login=False)
    client.register("first-acct", "password-one")
    with pytest.raises(ClientError) as info:
        client.register("second-acct", "password-two")
    assert info.value.status == Status.BAD_REQUEST
    with pytest.raises(ClientError):
        make_client().register("third-acct", "password-three")  # logged in as alice


def _server_with(config, **changes):
    from dataclasses import replace

    from analysis.metrics import MetricsRecorder
    from server.server import FileShareServer

    cfg = replace(config, **changes)
    srv = FileShareServer(cfg, metrics=MetricsRecorder(cfg.metrics_dir, enabled=False))
    srv.start_background()
    return srv


def test_registration_can_be_turned_off(config):
    from client.client import FileShareClient

    srv = _server_with(config, allow_registration=False)
    try:
        with FileShareClient(*srv.address) as client, pytest.raises(ClientError) as info:
            client.register("someone", "long-password")
        assert info.value.status == Status.REGISTRATION_CLOSED
        assert srv.users.usernames() == []
    finally:
        srv.shutdown()


def test_invite_code_is_required_when_set(config):
    from client.client import FileShareClient

    srv = _server_with(config, registration_code="class-of-2026")
    try:
        with FileShareClient(*srv.address) as client:
            for wrong in ("", "guess"):
                with pytest.raises(ClientError) as info:
                    client.register("someone", "long-password", code=wrong)
                assert info.value.status == Status.AUTH_FAILED
            client.register("someone", "long-password", code="class-of-2026")
        assert srv.users.usernames() == ["someone"]
    finally:
        srv.shutdown()


def test_wrong_invite_codes_count_as_failed_logins(config):
    from client.client import FileShareClient

    srv = _server_with(config, registration_code="secret-code")
    try:
        client = FileShareClient(*srv.address).connect()
        for _ in range(3):
            send_message(client.sock, request(Command.REGISTER, username="x1", password="long-password", code="no"))
            assert recv_message(client.sock)["status"] == Status.AUTH_FAILED
        assert client.sock.recv(1) == b""  # disconnected after 3 wrong codes
        client.sock.close()
    finally:
        srv.shutdown()


def test_concurrent_registrations_of_one_name_only_one_wins(make_client):
    import threading

    n = 6
    clients = [make_client(login=False) for _ in range(n)]
    barrier, results = threading.Barrier(n), []

    def work(c):
        barrier.wait()
        try:
            c.register("racer", "race-password")
            results.append("ok")
        except ClientError as exc:
            results.append(exc.status)

    threads = [threading.Thread(target=work, args=(c,)) for c in clients]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert results.count("ok") == 1
    assert results.count(Status.CONFLICT) == n - 1
