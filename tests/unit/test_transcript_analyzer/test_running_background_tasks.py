"""``running_background_tasks`` — which background launches still block a switch.

Each start and end below is the row Claude Code writes for it.
"""

import json
from datetime import datetime, timezone

import pytest

from flow_sdk.transcript_analyzer.worker_status import running_background_tasks


def _result(ts: str, result: dict | str) -> dict:
    content = [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "x"}]
    return {"type": "user", "timestamp": ts, "message": {"content": content}, "toolUseResult": result}


def _launch(task_id: str, ts: str) -> dict:
    return _result(ts, {"stdout": "", "backgroundTaskId": task_id})


def _done(task_id: str, ts: str) -> dict:
    text = f"<task-notification><task-id>{task_id}</task-id><status>completed</status></task-notification>"
    return {"type": "user", "timestamp": ts, "message": {"content": text}}


def _write(tmp_path, entries):
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
    return path


def test_unnotified_launch_still_counts(tmp_path):
    path = _write(
        tmp_path,
        [
            _launch("a", "2026-09-18T10:00:00Z"),
            _launch("b", "2026-09-18T10:01:00Z"),
            _done("b", "2026-09-18T10:02:00Z"),
        ],
    )
    assert running_background_tasks(path) == {"a"}


def test_launch_from_an_earlier_worker_does_not_count(tmp_path):
    # Launched in September by a worker that died; the current worker started today.
    path = _write(tmp_path, [_launch("old", "2026-09-18T10:00:00Z"), _launch("new", "2026-10-14T15:30:00Z")])
    started = datetime(2026, 10, 14, 15, 19, tzinfo=timezone.utc)
    assert running_background_tasks(path, launched_since=started) == {"new"}


def test_notification_folded_into_a_turn_ends_the_task(tmp_path):
    # Finished mid-turn: Claude Code records it as a queued_command attachment.
    done = _done("a", "2026-10-14T15:32:00Z")
    folded = {**done, "type": "attachment", "message": None}
    folded["attachment"] = {"type": "queued_command", "prompt": done["message"]["content"]}
    path = _write(tmp_path, [_launch("a", "2026-10-14T15:31:00Z"), folded])
    assert running_background_tasks(path) == set()


def test_task_stop_ends_only_the_shell_it_names(tmp_path):
    # Claude Code writes no notification for a shell the agent stopped.
    stop = {"message": "Successfully stopped task: a", "task_id": "a", "task_type": "local_bash"}
    entries = [_launch("a", "2026-12-23T15:00:00Z"), _launch("b", "2026-12-23T15:01:00Z")]
    path = _write(tmp_path, [*entries, _result("2026-12-23T15:02:00Z", stop)])
    assert running_background_tasks(path) == {"b"}


@pytest.mark.parametrize(
    "started",
    [
        pytest.param({"isAsync": True, "status": "async_launched", "agentId": "t"}, id="subagent"),
        pytest.param({"success": True, "resumedAgentId": "t"}, id="resumed-subagent"),
        pytest.param({"backgroundTaskId": "t", "timedOutAfterMs": 120000}, id="shell-moved-at-its-timeout"),
        pytest.param({"taskId": "t", "timeoutMs": 60000, "persistent": False}, id="monitor"),
    ],
)
def test_work_that_went_to_the_background_unasked_counts_until_it_ends(tmp_path, started):
    launch = _result("2026-12-23T15:00:00Z", started)
    assert running_background_tasks(_write(tmp_path, [launch])) == {"t"}
    assert running_background_tasks(_write(tmp_path, [launch, _done("t", "2026-12-23T15:01:00Z")])) == set()


def test_a_monitor_event_does_not_end_it_and_its_expiry_does(tmp_path):
    def event(text):
        note = f"<task-notification><task-id>m</task-id><event>{text}</event></task-notification>"
        return {"type": "user", "message": {"content": note}}

    entries = [_result("2026-12-23T15:00:00Z", {"taskId": "m", "timeoutMs": 60000, "persistent": False}), event("up")]
    assert running_background_tasks(_write(tmp_path, entries)) == {"m"}
    entries.append(event("[Monitor expired after 1m with 1 events delivered.]"))
    assert running_background_tasks(_write(tmp_path, entries)) == set()


def test_a_finished_subagent_and_a_refused_launch_are_not_running(tmp_path):
    call = {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "x", "run_in_background": True}}
    entries = [
        _result("2026-12-23T15:00:00Z", {"status": "completed", "agentId": "t"}),
        {"type": "assistant", "timestamp": "2026-12-23T15:01:00Z", "message": {"content": [call]}},
        _result("2026-12-23T15:01:01Z", "Error: Dangerous rm operation detected"),
    ]
    assert running_background_tasks(_write(tmp_path, entries)) == set()
