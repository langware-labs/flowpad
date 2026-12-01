"""The one saved session status: every transition and lookup in the shared truth table."""

import json
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process import session_status as ss

CASES = json.loads((Path(__file__).parents[2] / "test_fixtures" / "session_status_cases.json").read_text())


@pytest.mark.parametrize("case", CASES["transitions"], ids=lambda c: f"{c['from']}--{c['event']}->{c['to']}")
def test_transition(case):
    assert ss.next_status(case["from"], ss.StatusEvent(case["event"]), **case.get("facts", {})) == case["to"]


@pytest.mark.parametrize("row", CASES["lookups"], ids=lambda r: r["status"])
def test_lookups(row):
    status = row["status"]
    assert ss.is_working(status) is row["working"]
    assert ss.needs_you(status) is row["needs_you"]
    assert ss.worker_up(status) is row["worker_up"]
    assert ss.is_startable(status) is row["startable"]
    assert ss.accepts_prompt(status, pty_mode=True) is row["accepts_prompt_pty"]
    # A chat session that has run before keeps its conversation: a closed one takes a prompt.
    assert ss.accepts_prompt(status, pty_mode=False, has_session=True) is row["accepts_prompt_chat"]


def test_a_closed_chat_that_never_ran_takes_no_prompt():
    assert ss.accepts_prompt(ss.CLOSED, pty_mode=False, has_session=False) is False


@pytest.mark.parametrize(
    "sentence, reason",
    [
        ("Not logged in · Please run /login", "signed_out"),
        ("You've hit your session limit · resets 7:50pm", "limit"),
        ("Something unexpected happened", ""),
    ],
)
def test_claude_names_why_a_turn_failed(sentence, reason):
    from flow_sdk.builtin.agentic_process.cli_drivers.claude.driver import claude_turn_error_reason

    assert claude_turn_error_reason(sentence) == reason
    assert ss.error_turn(reason) == (f"error.turn.{reason}" if reason else "error.turn")
