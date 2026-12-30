"""`flow record search`: only the query is required, any window works, and a search that failed is not "nothing found"."""
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from flow_sdk.cli.commands import record_cmd
from flow_sdk.cli.commands._common import parse_time_window

DAY = 86400


@pytest.fixture
def search(monkeypatch):
    def run(*args, **data):
        sent = {}
        answer = SimpleNamespace(status_code=200, json=lambda: {"status": "SUCCESS", "data": data})
        monkeypatch.setattr(record_cmd, "_discover_port", lambda: 1)
        monkeypatch.setattr(record_cmd, "_local_get", lambda url, params, timeout: sent.update(params) or answer)
        return CliRunner().invoke(record_cmd.record_app, ["search", *args]), sent

    return run


def test_the_query_alone_is_enough_and_a_type_is_passed_on(search):
    assert search("release")[0].exit_code == 0
    assert search("welcome responder", "--type", "agent")[1] == {"q": "welcome responder", "limit": 20, "record_type": "agent"}


def test_a_search_that_did_not_run_is_an_error(search):
    result = search("release OR", indexer_ready=False)[0]
    assert result.exit_code == record_cmd.EXIT_ACTION_FAILED and "SEARCH_FAILED" in result.output


@pytest.mark.parametrize("window, seconds", [("90d", 90 * DAY), ("12H", DAY // 2), ("1m", 30 * DAY), ("1y", 365 * DAY), ("all", None), ("", None)])
def test_any_window(window, seconds):
    assert parse_time_window(window) == seconds


def test_a_window_it_cannot_read_is_refused_and_a_huge_one_is_not_a_crash(search):
    assert search("x", "30m")[0].exit_code == record_cmd.EXIT_INVALID_ARG, "minutes elsewhere, never 30 months here"
    assert search("x", "999999y")[0].exit_code == 0
