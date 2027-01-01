"""A log that cannot be written must not hold the thread that logs: on the server that is the event loop.

A stalled disk, a paused terminal and a pipe nobody reads look the same from here: ``write`` does not return.
"""

import io
import logging
import sys
import threading

import pytest

from flow_sdk import service_log


class StalledLog(io.StringIO):
    """A log file on a disk that stands still until ``disk.set()``."""

    def __init__(self):
        super().__init__()
        self.disk = threading.Event()

    def write(self, text):
        self.disk.wait()
        return super().write(text)

    def close(self):
        """Stays readable."""


@pytest.fixture
def log():
    stalled = StalledLog()
    yield stalled
    stalled.disk.set()  # also after a failed assert: a writer that never returns would hang the exit


@pytest.fixture
def mirror(log, tmp_path, monkeypatch):
    """``log`` as the server's mirror log, and nothing else on the root logger."""
    monkeypatch.setattr(service_log, "is_development", True)
    monkeypatch.setattr(service_log, "console", None)  # as on a desktop install
    monkeypatch.setattr(service_log, "_logs_base", lambda: tmp_path)
    monkeypatch.setattr(service_log, "_log_file", None)
    monkeypatch.setattr(service_log, "_mirror", None, raising=False)
    monkeypatch.setattr(logging.FileHandler, "_open", lambda self: log)
    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    service_log.init_dev_file_logging()
    return log


def _close_mirror():
    """As ``logging`` does at exit."""
    next(h for h in logging.getLogger().handlers if getattr(h, "_flowpad_dev_file", False)).close()


def test_a_stalled_log_does_not_hold_the_thread_that_logs(mirror):
    thread = threading.Thread(target=logging.getLogger("a.module").warning, args=("a line",), daemon=True)
    thread.start()
    thread.join(0.5)
    assert not thread.is_alive(), "the logging thread waited for the disk"

    threading.Timer(0.05, mirror.disk.set).start()
    _close_mirror()
    assert "a line" in mirror.getvalue(), "what waits is written before the log is closed"


def test_a_service_log_line_is_written_to_the_mirror_once(mirror):
    mirror.disk.set()
    service_log.info("said once")
    _close_mirror()
    beside = service_log._log_file.read_text(encoding="utf-8")  # a second writer would open the file itself
    assert (mirror.getvalue() + beside).count("said once") == 1


def test_print_and_logging_keep_their_order_on_a_stalled_stdio(log, monkeypatch):
    from flow_sdk import log_writer

    monkeypatch.setattr(sys, "stdout", log)  # the monitor gives the server one file for both
    monkeypatch.setattr(sys, "stderr", log)
    log_writer.install()
    logger = logging.Logger("like uvicorn's")
    logger.addHandler(logging.StreamHandler())
    for i in range(50):
        print(f"print {i}")
        logger.warning("log %d", i)
    assert log.getvalue() == ""

    log.disk.set()
    log_writer.finish()
    assert log.getvalue().splitlines() == [f"{kind} {i}" for i in range(50) for kind in ("print", "log")]
    print("after finish")
    assert log.getvalue().endswith("after finish\n"), "after finish() a write is there when it returns"


def test_what_does_not_fit_is_dropped_and_the_log_says_so_at_that_place(log):
    from flow_sdk.log_writer import LogWriter

    writer = LogWriter(max_waiting=1000)
    stream = writer.wrap(log)
    for i in range(100):
        stream.write(f"{i}\n")
    log.disk.set()
    writer.finish()
    stream.write("later\n")

    *kept, notice, later = log.getvalue().splitlines()
    assert kept == [str(i) for i in range(len(kept))] and 0 < len(kept) < 20
    assert notice.endswith(f"writes lost here: {100 - len(kept)}") and later == "later"


def test_a_failing_log_raises_nothing_and_names_the_loss_once_it_works_again():
    from flow_sdk.log_writer import LogWriter

    class FullDisk(io.StringIO):
        full, refused = True, threading.Event()

        def write(self, text):
            if self.full:
                self.refused.set()
                raise OSError(28, "No space left on device")
            return super().write(text)

    writer, log = LogWriter(), FullDisk()
    stream = writer.wrap(log)
    stream.write("lost\n")
    log.refused.wait()
    log.full = False
    stream.write("there is space\n")
    writer.finish()

    notice, line = log.getvalue().splitlines()
    assert notice.endswith("writes lost here: 1") and line == "there is space"


def test_an_access_key_in_an_address_is_not_written(log, tmp_path, monkeypatch):
    from flow_sdk import log_writer
    from flow_sdk.cli import cli_log

    key = "k" * 32
    log.disk.set()
    writer = log_writer.LogWriter()
    stream = writer.wrap(log)
    stream.write(f'"WebSocket /api/v1/connect/ws/1?state={key}" [accepted]\n')
    stream.write(f"/dock/shell?viewMode=vibe&stateKey={key}#x /auth/gate%3Fcookie-gate%3D{key} state=waiting_for_an_answer\n")
    writer.finish()

    assert log.getvalue() == (
        '"WebSocket /api/v1/connect/ws/1?state=[key]" [accepted]\n'
        "/dock/shell?viewMode=vibe&stateKey=[key]#x /auth/gate%3Fcookie-gate%3D[key] state=waiting_for_an_answer\n"
    )
    monkeypatch.setattr(cli_log, "_cli_log_dir", lambda: tmp_path)
    cli_log.append_entry({"command": ["flow", "show", f"http://localhost:5099/?state={key}"]})
    assert key not in (tmp_path / "cli.log.jsonl").read_text()
