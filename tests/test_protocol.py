import socket

import pytest

from common.config import ConfigError, load_config, parse_env_file
from common.protocol import (
    HEADER_PREFIX,
    MAX_HEADER_BYTES,
    Command,
    ConnectionClosed,
    ProtocolError,
    Status,
    encode_message,
    is_ok,
    recv_message,
    request,
    response,
    send_message,
)


def test_encode_has_length_prefix():
    frame = encode_message({"cmd": "DIR"})
    (length,) = HEADER_PREFIX.unpack(frame[:4])
    assert length == len(frame) - 4


def test_round_trip_over_socketpair():
    a, b = socket.socketpair()
    with a, b:
        send_message(a, request(Command.UPLOAD, path="x.txt", size=3))
        assert recv_message(b) == {"cmd": "UPLOAD", "path": "x.txt", "size": 3}


def test_response_helpers():
    msg = response(Status.NOT_FOUND)
    assert msg == {"status": 404, "message": "NOT_FOUND"}
    assert not is_ok(msg)
    assert is_ok(response(Status.OK, "fine"))


def test_truncated_message_raises_connection_closed():
    a, b = socket.socketpair()
    with b:
        a.sendall(encode_message({"cmd": "DIR"})[:-2])
        a.close()
        with pytest.raises(ConnectionClosed):
            recv_message(b)


def test_oversized_and_malformed_headers_rejected():
    a, b = socket.socketpair()
    with a, b:
        a.sendall(HEADER_PREFIX.pack(MAX_HEADER_BYTES + 1))
        with pytest.raises(ProtocolError):
            recv_message(b)
    a, b = socket.socketpair()
    with a, b:
        a.sendall(HEADER_PREFIX.pack(5) + b"[1,2]")
        with pytest.raises(ProtocolError):
            recv_message(b)


def test_unknown_command_gets_bad_request(client):
    send_message(client.sock, {"cmd": "FORMAT_DISK"})
    assert recv_message(client.sock)["status"] == Status.BAD_REQUEST


def test_env_file_parsing(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# comment\nFS_PORT=6000\nFS_HOST='127.0.0.1'\n\n")
    assert parse_env_file(env) == {"FS_PORT": "6000", "FS_HOST": "127.0.0.1"}
    cfg = load_config(env, environ={"FS_PORT": "7000"})
    assert cfg.port == 7000 and cfg.host == "127.0.0.1"


@pytest.mark.parametrize("key,value", [("FS_PORT", "70000"), ("FS_PORT", "abc"), ("FS_CHUNK_SIZE", "10"),
                                       ("FS_LOG_LEVEL", "LOUD"), ("FS_ALLOW_REGISTRATION", "maybe")])
def test_invalid_config_rejected(tmp_path, key, value):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.env", environ={key: value})


def test_env_example_loads():
    from common.config import PROJECT_ROOT

    values = parse_env_file(PROJECT_ROOT / ".env.example")
    assert values["FS_PORT"] == "5050"
    assert values["FS_STORAGE_DIR"] == "storage"
    assert values["FS_REGISTRATION_CODE"] == ""  # empty value followed only by a comment
    load_config(PROJECT_ROOT / ".env.example", environ={})


def test_quoted_value_keeps_hash(tmp_path):
    env = tmp_path / ".env"
    env.write_text('FS_HOST="a # b"  # comment\n')
    assert parse_env_file(env)["FS_HOST"] == "a # b"


def test_clients_default_to_the_central_server(tmp_path, monkeypatch):
    from common import config

    monkeypatch.setattr(config, "CENTRAL_SERVER_HOST", "203.0.113.10")  # stands in for the VM's IP
    assert load_config(tmp_path / "missing.env", environ={}).server_host == "203.0.113.10"
    override = load_config(tmp_path / "missing.env", environ={"FS_SERVER_HOST": "127.0.0.1"})
    assert override.server_host == "127.0.0.1"


def test_cli_client_explains_a_missing_server_address(tmp_path, monkeypatch, capsys):
    from client import client as cli
    from common import config

    monkeypatch.setattr(config, "CENTRAL_SERVER_HOST", "")
    monkeypatch.setattr(cli, "load_config", lambda: load_config(tmp_path / "missing.env", environ={}))
    with pytest.raises(SystemExit):
        cli.main(["--user", "alice"])
    assert "no server address" in capsys.readouterr().err


def test_empty_value_with_comment_is_empty(tmp_path):
    env = tmp_path / ".env"
    env.write_text("FS_REGISTRATION_CODE=        # optional invite code\nFS_HOST=   0.0.0.0  # all\n")
    assert parse_env_file(env) == {"FS_REGISTRATION_CODE": "", "FS_HOST": "0.0.0.0"}
