"""GUI logic that runs without a display (no Tk window is created)."""

import threading
import time

import pytest

pytest.importorskip("tkinter")

from client.client import ClientError
from client.gui import Worker, describe_error, keep_extension, remote_join, remote_parent, save_dialog_types
from common.protocol import Status


def test_remote_paths():
    assert remote_join("", "a.txt") == "a.txt"
    assert remote_join("docs/2026", "a.txt") == "docs/2026/a.txt"
    assert remote_parent("docs/2026") == "docs"
    assert remote_parent("docs") == ""


def test_error_messages_are_readable():
    assert describe_error(ClientError(Status.AUTH_FAILED, "invalid username or password")) == \
        "invalid username or password"
    assert "refused" in describe_error(ConnectionRefusedError()).lower()


def drain(worker, until, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        worker.poll()
        if until():
            return
        time.sleep(0.01)
    raise AssertionError("worker did not finish")


def test_worker_is_idle_when_callback_runs_so_it_can_chain_tasks():
    """Regression: after login, the done-callback must be able to start the file listing."""
    worker = Worker()
    seen = []

    def first_done(_):
        seen.append(("busy in callback", worker.busy))
        worker.submit(lambda: "listing", seen.append, seen.append)

    worker.submit(lambda: "login", first_done, seen.append)
    drain(worker, lambda: "listing" in seen)
    assert seen == [("busy in callback", False), "listing"]
    assert not worker.busy


def test_worker_reports_errors_and_runs_off_the_calling_thread():
    worker = Worker()
    seen = []
    worker.submit(lambda: threading.current_thread().name, seen.append, seen.append)
    worker.submit(lambda: 1 / 0, seen.append, seen.append)
    drain(worker, lambda: len(seen) == 2)
    assert seen[0] == "gui-worker"
    assert isinstance(seen[1], ZeroDivisionError)
    assert not worker.busy


def test_download_keeps_the_file_extension(tmp_path):
    """Regression: Windows' Save dialog returned "report" for "report.pdf"."""
    assert keep_extension(tmp_path / "report", "report.pdf") == tmp_path / "report.pdf"
    assert keep_extension(tmp_path / "renamed", "report.pdf") == tmp_path / "renamed.pdf"
    assert keep_extension(tmp_path / "report.pdf", "report.pdf") == tmp_path / "report.pdf"
    assert keep_extension(tmp_path / "REPORT.PDF", "report.pdf") == tmp_path / "REPORT.PDF"
    assert keep_extension(tmp_path / "backup.tar", "backup.tar.gz") == tmp_path / "backup.tar.gz"
    assert keep_extension(tmp_path / "notes.txt", "report.pdf") == tmp_path / "notes.txt"  # chosen on purpose
    assert keep_extension(tmp_path / "Makefile", "Makefile") == tmp_path / "Makefile"  # no extension at all


def test_save_dialog_offers_the_files_own_type_first():
    assert save_dialog_types("photo.jpg") == [("JPG file", "*.jpg"), ("All files", "*.*")]
    assert save_dialog_types("Makefile") == [("All files", "*.*")]


def test_create_account_form_checks():
    from client.gui import registration_problem

    assert registration_problem("", "long-password", "long-password") == "Choose a username."
    assert "no spaces" in registration_problem("two words", "long-password", "long-password")
    assert "at least 8" in registration_problem("newuser", "short", "short")
    assert "don't match" in registration_problem("newuser", "long-password", "long-passw0rd")
    assert registration_problem("newuser", "long-password", "long-password") is None
