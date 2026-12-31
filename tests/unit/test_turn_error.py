"""Why a turn failed: one reading for every worker, from what its CLI really wrote."""

import json

import pytest

from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.cli_drivers.codex.status import codex_tail
from flow_sdk.builtin.agentic_process.cli_drivers.copilot.status import copilot_error_detail
from flow_sdk.builtin.agentic_process.cli_drivers.deepagents.status import deepagents_error_detail
from flow_sdk.builtin.agentic_process.cli_drivers.opencode.status import opencode_error_detail
from flow_sdk.builtin.agentic_process.turn_error import turn_error_reason
from flow_sdk.transcript_analyzer.worker_status import StatusDetail, tail_status_detail


def _write(tmp_path, *rows):
    path = tmp_path / "t.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def _claude(text, error=None, stop="stop_sequence"):
    message = {"role": "assistant", "stop_reason": stop, "content": [{"type": "text", "text": text}]}
    return {"type": "assistant", "uuid": "u1", "isApiErrorMessage": True, "error": error, "message": message}


def _codex(message, info):
    error = {"message": message, "codex_error_info": info}
    return {"type": "event_msg", "payload": {"type": "task_complete", "turn_id": "t1", "error": error}}


def _opencode(message, status):
    return {"type": "error", "error": {"name": "APIError", "data": {"message": message, "statusCode": status}}}


EXITED = {"type": "flowpad.error", "exitCode": 1, "message": "opencode exited with code 1"}


@pytest.mark.parametrize(
    ("read", "rows", "reason"),
    [
        (tail_status_detail, [_claude("You've hit your Fable limit · resets 2pm", "rate_limit")], "limit"),
        (tail_status_detail, [_claude("You've hit your session limit · resets 7:50pm")], "limit"),
        (tail_status_detail, [_claude("Not logged in · Please run /login")], "signed_out"),
        (tail_status_detail, [_claude("API Error: safeguards flagged this message", stop="refusal")], "refused"),
        (tail_status_detail, [_claude("API Error: Connection refused (ECONNREFUSED)", "server_error")], ""),
        (lambda p: codex_tail(p).error, [_codex("This content was flagged", "cyber_policy")], "refused"),
        (lambda p: codex_tail(p).error, [_codex("You've hit your usage limit", "usage_limit_exceeded")], "limit"),
        (lambda p: codex_tail(p).error, [_codex("failed", {"http_connection_failed": {"http_status_code": 401}})], "signed_out"),
        (lambda p: codex_tail(p).error, [_codex("unexpected status 401 Unauthorized", "other")], "signed_out"),
        (lambda p: codex_tail(p).error, [_codex("stream disconnected", "other")], ""),
        (opencode_error_detail, [_opencode("Too many requests", 429), EXITED], "limit"),
        (deepagents_error_detail, [{"type": "error", "message": "RateLimitError: Error code: 429", "kind": "model"},
                             {"type": "result", "is_error": True}], "limit"),
        (copilot_error_detail, [{"type": "flowpad.error", "message": "Error: Not logged in"}], "signed_out"),
        (opencode_error_detail, [EXITED], ""),
    ],
)
def test_every_worker_s_error_names_the_same_reasons(tmp_path, read, rows, reason):
    detail = read(_write(tmp_path, *rows))
    assert detail is not None
    assert turn_error_reason(detail) == reason
    assert ss.error_turn(reason) == (f"error.turn.{reason}" if reason else "error.turn")


def test_the_vendor_s_own_error_wins_over_the_exit_line_and_keeps_its_id(tmp_path):
    rows = [{"type": "flowpad.user_prompt"}, _opencode("Bad Request: no such model", 400), EXITED]
    path = _write(tmp_path, *rows)
    found = opencode_error_detail(path)
    assert (found.text, found.code) == ("Bad Request: no such model", "400")

    _write(tmp_path, *rows, {"type": "flowpad.result", "exitCode": 1})  # the same failure, read again later
    assert opencode_error_detail(path).entry_id == found.entry_id
    _write(tmp_path, *rows, *rows)  # the same words, a new failure
    assert opencode_error_detail(path).entry_id != found.entry_id


@pytest.mark.parametrize(
    ("read", "prompt"),
    [(copilot_error_detail, "user.message"), (opencode_error_detail, "flowpad.user_prompt"), (deepagents_error_detail, "user")],
)
def test_an_error_before_the_newest_prompt_is_not_this_turn_s(tmp_path, read, prompt):
    assert read(_write(tmp_path, EXITED, {"type": prompt}, {"type": "text"})) is None


def test_nothing_said_is_no_reason():
    assert turn_error_reason(None) == "" and turn_error_reason(StatusDetail("", None)) == ""


@pytest.mark.parametrize("text", [
    "Login expired · Please run /login",
    "Failed to authenticate: this login reached its time limit and cannot be renewed. Run `claude auth login` to sign in again",
])
def test_an_expired_claude_login_reads_signed_out_on_both_paths(text):
    from flow_sdk.builtin.agentic_process.cli_drivers.claude.launch_screen import classify_auth

    assert turn_error_reason(StatusDetail(text, "u1")) == "signed_out"
    assert classify_auth({"type": "result", "is_error": True, "result": text})[0] == "signed_out"
