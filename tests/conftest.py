"""Shared fixtures: a real server on an ephemeral port with a temporary storage root."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from analysis.metrics import MetricsRecorder
from client.client import FileShareClient
from common.config import Config
from server.server import FileShareServer

USERNAME = "alice"
PASSWORD = "correct-horse"


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(
        host="127.0.0.1",
        port=0,
        storage_dir=tmp_path / "storage",
        users_file=tmp_path / "users.json",
        metrics_dir=tmp_path / "metrics",
        max_clients=16,
        chunk_size=4096,
        max_file_size=10 * 1024 * 1024,
        socket_timeout=10,
    ).validate()


@pytest.fixture
def server(config: Config):
    logging.getLogger("fileshare").setLevel(logging.WARNING)
    srv = FileShareServer(config, metrics=MetricsRecorder(config.metrics_dir, source="server"))
    srv.users.add_user(USERNAME, PASSWORD)
    srv.users.add_user("bob", "another-password")
    srv.start_background()
    yield srv
    srv.shutdown()


@pytest.fixture
def make_client(server):
    clients: list[FileShareClient] = []

    def factory(login: bool = True, user: str = USERNAME, password: str = PASSWORD) -> FileShareClient:
        host, port = server.address
        client = FileShareClient(host, port, timeout=10).connect()
        if login:
            client.login(user, password)
        clients.append(client)
        return client

    yield factory
    for c in clients:
        c.close()


@pytest.fixture
def client(make_client) -> FileShareClient:
    return make_client()
