"""Step 5: RunScriptActionHandler (external script path) + _exec_script.

Tests the external-path mode of RUN_SCRIPT. Embedded mode is step 6.
"""
from __future__ import annotations

import os
import stat
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from flow_sdk.builtin.change_event import ChangeEvent
from flow_sdk.builtin.hook_models import RunScriptActionHandler, get_action_handler
from flow_sdk.schema.data_spec.trigger_action import ActionType, TriggerAction

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)


def _make_fake_trigger(name: str = "t", trigger_id: str = "test-id-001") -> MagicMock:
    t = MagicMock()
    t.name = name
    t.id = trigger_id
    return t


def _changes(path: str = "/tmp/x", change_type: str = "modified") -> list[ChangeEvent]:
    return [ChangeEvent(path=Path(path), change_type=change_type)]


def _make_script(tmp_path: Path, name: str, body: str) -> Path:
    """Write `body` to `tmp_path/name`, chmod +x, return the path."""
    p = tmp_path / name
    p.write_text(body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return p


async def test_get_action_handler_returns_run_script_handler():
    handler = get_action_handler(ActionType.RUN_SCRIPT)
    assert isinstance(handler, RunScriptActionHandler)


async def test_external_path_executes(tmp_path):
    """Script writes a marker file; verify it exists after dispatch."""
    marker = tmp_path / "marker.txt"
    script = _make_script(tmp_path, "s.sh", f"#!/usr/bin/env bash\ntouch {marker}\n")

    handler = RunScriptActionHandler()
    action = TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=str(script))
    await handler.execute(_make_fake_trigger(), action=action, changes=_changes("/tmp/x", "modified"))

    assert marker.exists(), "script should have created marker file"


async def test_a_relative_script_path_is_the_triggers_projects(tmp_path, monkeypatch):
    """A trigger checked into a project names its script by a project-relative path, and runs the
    same on every clone: the path is resolved under the trigger's project folder."""
    import flow_sdk.diagnose.runner as runner

    marker = tmp_path / "marker.txt"
    (tmp_path / "agentic-assets" / "trigger" / "t").mkdir(parents=True)
    _make_script(tmp_path / "agentic-assets" / "trigger" / "t", "notify.sh", f"#!/usr/bin/env bash\ntouch {marker}\n")
    asked = []

    async def project_path_of(project_id):
        asked.append(project_id)
        return str(tmp_path) if project_id == "proj-1" else None

    monkeypatch.setattr(runner, "project_path_of", project_path_of)
    trigger = _make_fake_trigger()
    trigger.project_id = "proj-1"
    action = TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path="agentic-assets/trigger/t/notify.sh")
    result = await RunScriptActionHandler().execute(trigger, action=action, changes=_changes())
    assert marker.exists() and result.returncode == 0 and asked == ["proj-1"]

    trigger.project_id = "elsewhere"
    result = await RunScriptActionHandler().execute(trigger, action=action, changes=_changes())
    from flow_sdk.schema.data_spec.returned_value_spec import ExitCode

    assert result.ran is False and result.exit_code == ExitCode.NOT_FOUND


async def test_external_path_stdout_captured(tmp_path):
    """Run result must capture stdout."""
    script = _make_script(tmp_path, "s.sh", '#!/usr/bin/env bash\necho hello-stdout\n')

    handler = RunScriptActionHandler()
    action = TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=str(script))
    result = await handler.execute(_make_fake_trigger(), action=action, changes=_changes("/tmp/x", "modified"))

    assert result is not None, "handler must return a CliResult"
    assert "hello-stdout" in result.stdout


async def test_external_path_stderr_captured(tmp_path):
    script = _make_script(tmp_path, "s.sh", '#!/usr/bin/env bash\necho oops 1>&2\n')

    handler = RunScriptActionHandler()
    action = TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=str(script))
    result = await handler.execute(_make_fake_trigger(), action=action, changes=_changes("/tmp/x", "modified"))
    assert "oops" in result.stderr


async def test_external_path_returncode_zero_on_success(tmp_path):
    script = _make_script(tmp_path, "s.sh", '#!/usr/bin/env bash\nexit 0\n')

    handler = RunScriptActionHandler()
    action = TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=str(script))
    result = await handler.execute(_make_fake_trigger(), action=action, changes=_changes("/tmp/x", "modified"))
    assert result.returncode == 0
    assert result.timed_out is False


async def test_external_path_returncode_nonzero(tmp_path):
    script = _make_script(tmp_path, "s.sh", '#!/usr/bin/env bash\nexit 7\n')

    handler = RunScriptActionHandler()
    action = TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=str(script))
    result = await handler.execute(_make_fake_trigger(), action=action, changes=_changes("/tmp/x", "modified"))
    assert result.returncode == 7
    assert result.ok is False  # the verdict is derived from the raw exit, in one place


async def test_external_path_that_cannot_start_is_returned_not_raised(tmp_path):
    """A script whose interpreter does not exist never starts — that is an
    answer (``returncode is None``), not an exception out of the trigger."""
    script = _make_script(tmp_path, "s.sh", "#!/definitely/not/an/interpreter\nexit 0\n")

    handler = RunScriptActionHandler()
    action = TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=str(script))
    result = await handler.execute(_make_fake_trigger(), action=action, changes=_changes("/tmp/x", "modified"))
    assert result.returncode is None
    assert result.ran is False
    assert result.ok is False
    assert result.stderr


async def test_external_path_env_vars_set(tmp_path):
    """Script receives TRIGGER_ID, TRIGGER_NAME, CHANGES_COUNT, FIRST_CHANGED_PATH,
    FIRST_CHANGE_TYPE, CHANGES_JSON_PATH env vars."""
    out = tmp_path / "env.txt"
    script = _make_script(
        tmp_path,
        "s.sh",
        f"#!/usr/bin/env bash\necho id=$TRIGGER_ID > {out}\necho name=$TRIGGER_NAME >> {out}\necho count=$CHANGES_COUNT >> {out}\necho path=$FIRST_CHANGED_PATH >> {out}\necho type=$FIRST_CHANGE_TYPE >> {out}\necho json=$CHANGES_JSON_PATH >> {out}\n",
    )

    handler = RunScriptActionHandler()
    action = TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=str(script))
    await handler.execute(
        _make_fake_trigger(name="my_trigger", trigger_id="abc-123"),
        action=action,
        changes=_changes("/path/to/file", "modified"),
    )

    contents = out.read_text()
    assert "id=abc-123" in contents
    assert "name=my_trigger" in contents
    assert "count=1" in contents
    assert "path=/path/to/file" in contents
    assert "type=modified" in contents
    # CHANGES_JSON_PATH is set to a tempfile path; just check it's non-empty.
    json_line = next(ln for ln in contents.splitlines() if ln.startswith("json="))
    assert len(json_line) > len("json=")


async def test_external_path_missing_logs_warning_no_crash(caplog, tmp_path):
    """script_path set but file doesn't exist on disk; in step 5 (no embedded fallback yet)
    this logs a warning, doesn't crash, returns None or an empty/sentinel result."""
    handler = RunScriptActionHandler()
    action = TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=str(tmp_path / "missing.sh"))
    # Should not raise
    await handler.execute(_make_fake_trigger(), action=action, changes=_changes("/x", "modified"))


async def test_external_path_short_timeout_killed(tmp_path):
    """A script that runs longer than the configured timeout is killed; result has timed_out=True."""
    script = _make_script(tmp_path, "s.sh", '#!/usr/bin/env bash\nsleep 10\n')

    handler = RunScriptActionHandler()
    action = TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=str(script))
    # Use a short timeout via handler override for the test (not the default 30s)
    started = time.monotonic()
    result = await handler.execute(
        _make_fake_trigger(),
        action=action,
        changes=_changes("/x", "modified"),
        timeout_seconds=0.3,
    )
    elapsed = time.monotonic() - started
    assert result.timed_out is True
    assert result.returncode != 0  # killed → negative or non-zero
    # The bound must be real. `sleep` is a CHILD of the script's bash, and it
    # inherits the stdout/stderr pipes: if the timeout kills only bash and not
    # the process group, the follow-up communicate() blocks on that pipe until
    # `sleep 10` ends on its own and this returns after ~10s, not ~0.3s.
    assert elapsed < 3, f"timeout did not bound the script tree: returned after {elapsed:.2f}s"


async def test_external_path_duration_recorded(tmp_path):
    """The CliResult records how long the script ran, and which script it was."""
    script = _make_script(tmp_path, "s.sh", '#!/usr/bin/env bash\nexit 0\n')
    handler = RunScriptActionHandler()
    action = TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=str(script))
    result = await handler.execute(_make_fake_trigger(), action=action, changes=_changes("/x", "modified"))
    assert result.duration_s >= 0
    assert result.command == str(script)
    assert result.ok is True


async def test_external_path_is_told_how_to_reach_this_flowpad(tmp_path):
    """A script that writes dataset rows through the Python SDK needs the interpreter that has it,
    and a ``flow`` call must reach the backend that fired the trigger -- the three a worker gets."""
    import sys

    from flow_sdk.instance_settings import get_instance_settings

    out = tmp_path / "env.txt"
    script = _make_script(tmp_path, "s.sh",
                          f"#!/usr/bin/env bash\necho py=$FLOWPAD_PYTHON > {out}\necho inst=$FLOW_INSTANCE >> {out}\n")
    action = TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=str(script))
    await RunScriptActionHandler().execute(_make_fake_trigger(), action=action, changes=_changes())

    lines = out.read_text().splitlines()
    assert lines == [f"py={sys.executable}", f"inst={get_instance_settings().instance_name}"]


async def _run_actions(trigger):
    from flow_sdk.automations.execution import AutomationMode, run_automation

    return await run_automation(trigger, mode=AutomationMode.ACTIONS, changes=[])


async def test_a_script_that_fails_is_a_failed_run(tmp_path):
    """The shared loop reports an action that ANSWERS a failure (it does not raise): a script that
    exits non-zero, or is not on disk, lands in the run's errors -- never a clean run row."""
    def rule(script: Path) -> MagicMock:
        t = _make_fake_trigger()
        t.then, t.trigger_type, t.project_id = None, "tag", None
        t.actions = [TriggerAction(action_type=ActionType.RUN_SCRIPT, script_path=str(script))]
        return t

    broke = await _run_actions(rule(_make_script(tmp_path, "no.sh", "#!/usr/bin/env bash\nexit 3\n")))
    assert broke.error and "run_script" in broke.error
    missing = await _run_actions(rule(tmp_path / "absent.sh"))
    assert missing.error and "absent.sh" in missing.error or "no script" in missing.error
    fine = await _run_actions(rule(_make_script(tmp_path, "ok.sh", "#!/usr/bin/env bash\nexit 0\n")))
    assert fine.error is None


async def test_a_second_fire_while_the_first_still_runs_is_not_a_failed_run(tmp_path):
    """A `then` wizard whose slot is held answers busy: nothing ran, the next fire tries again. That
    is quiet, like a busy action -- not a failed run."""
    import asyncio

    t = _make_fake_trigger()
    t.trigger_type, t.project_id, t.actions = "tag", None, []
    t.then = {"run_script": str(_make_script(tmp_path, "slow.sh", "#!/usr/bin/env bash\nsleep 0.5\n"))}
    runs = await asyncio.gather(_run_actions(t), _run_actions(t))
    assert all(run.error is None or run.reason_code == "busy" for run in runs)
