"""``AgenticProcess.prompt()`` types the prompt for a vendor whose PTY launch drops it.

Copilot and codex read the prompt from stdin, which a PTY launch never feeds:
``prompt()`` used to hand it over as ``start_pty(instruction=...)`` and copilot
booted to a ready composer with nothing typed, so the turn never started. Those
vendors now launch blank and type through ``_typed_pty_delivery``; a vendor whose
launch argument works (claude) keeps it.
"""

import asyncio
import re
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.cli_drivers.copilot.driver import CopilotDriver

pytestmark = pytest.mark.timeout(5)

MESSAGE = "Rebuild the index.\nROOT_PATH=/tmp/docs"


class _GatedShell:
    def __init__(self):
        self._composer = asyncio.Event()
        self.submitted: list[str] = []
        self.glued: list[str] = []

    def release_composer(self):
        self._composer.set()

    async def wait_for_composer_ready(self, pattern) -> bool:
        assert isinstance(pattern, re.Pattern)
        await self._composer.wait()
        return True

    async def paste_then_submit(self, text: str) -> None:
        self.submitted.append(text)

    async def write(self, text: str) -> None:
        self.glued.append(text)


class _LaunchArgDriver:
    """A driver whose launch argument carries the prompt (claude-shaped)."""

    name = "claude"
    pty_submits_on_paste = True

    def __init__(self, pattern):
        self.pty_composer_ready_pattern = pattern


def _fake_process(shell, *, driver, running: bool):
    starts: list[str | None] = []

    async def _shell():
        return shell

    async def _is_running():
        return running

    async def _start_pty(instruction=None, **_kw):
        starts.append(instruction)
        return SimpleNamespace(status="SUCCESS")

    async def _reconcile_name(**_kw):
        return None

    fake = SimpleNamespace(
        id="proc-gated-prompt",
        status="ready",
        driver=driver,
        pty_mode=True,
        context_data={},  # prompt() drops a saved question before it routes
        exist_in_db=True,
        shell=_shell,
        is_running=_is_running,
        start_pty=_start_pty,
        reconcile_name=_reconcile_name,
    )
    fake.send = AgenticProcess.send.__get__(fake)
    fake._typed_pty_delivery = AgenticProcess._typed_pty_delivery.__get__(fake)
    fake._schedule_gated_pty_delivery = AgenticProcess._schedule_gated_pty_delivery.__get__(fake)
    fake._note_transcript_size_at_prompt = lambda: (
        None
    )  # the turn baseline has its own tests (stream_transcript_idle_turn_end)
    return fake, starts


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)


async def test_cold_launch_dropping_vendor_launches_blank_and_types_after_the_composer():
    shell = _GatedShell()
    proc, starts = _fake_process(shell, driver=CopilotDriver(), running=False)

    await AgenticProcess.prompt.__get__(proc)(MESSAGE)
    await _settle()

    assert starts == [None], "the launch must not carry a prompt the vendor drops"
    assert shell.submitted == [], "nothing may be typed before the composer is ready"

    shell.release_composer()
    await _settle()

    assert shell.submitted == [MESSAGE], "the prompt is typed exactly once, verbatim"
    assert shell.glued == []


async def test_a_message_whose_terminal_closes_first_goes_with_the_next_start():
    """The "Trust folder" button restarts a session that waits on its launch question, with the message unsent."""
    from flow_sdk.builtin.agentic_process import AgenticProcess as Process

    process = Process(worker_type="codex")
    process.queue.enqueue("sent after it")

    async def _closes(message, *, landed):
        return False

    process.__dict__["_typed_pty_delivery"] = _closes
    process._schedule_gated_pty_delivery(MESSAGE)
    await _settle()

    assert process.queue.prompts == [MESSAGE, "sent after it"]


async def test_hot_launch_dropping_vendor_types_through_the_gate_not_a_raw_paste():
    shell = _GatedShell()
    shell.release_composer()
    proc, starts = _fake_process(shell, driver=CopilotDriver(), running=True)

    await AgenticProcess.prompt.__get__(proc)(MESSAGE)
    await _settle()

    assert starts == []
    assert shell.glued == [], "a raw paste with a trailing CR is literal text to copilot"
    assert shell.submitted == [MESSAGE]


@pytest.mark.parametrize("pattern", [None, re.compile(r"READY")], ids=["no-marker", "composer-marker"])
async def test_a_working_launch_argument_is_kept(pattern):
    shell = _GatedShell()
    proc, starts = _fake_process(shell, driver=_LaunchArgDriver(pattern), running=False)

    await AgenticProcess.prompt.__get__(proc)(MESSAGE)
    await _settle()

    assert starts == [MESSAGE]
    assert shell.submitted == [] and shell.glued == []


@pytest.mark.parametrize("queued", [True, False], ids=["queue-head", "start-argument"])
@pytest.mark.parametrize("worker_type,typed", [("copilot", True), ("claude_code", False)])
async def test_a_launch_prompt_is_typed_for_a_vendor_that_drops_it(monkeypatch, tmp_path, worker_type, typed, queued):
    """createProcess seeds the queue and the start takes its head; a workflow node hands it to the start."""
    from flow_sdk.api.api_types.identifier import mint_uuid
    from flow_sdk.builtin.agentic_process import agentic_process as ap
    from flow_sdk.builtin.agentic_process.cli_drivers import api_auth, cli_worker_base_driver

    argv: list[str] = []
    delivered: list[str] = []

    async def no_op(*_args, **_kwargs):
        return None

    class _Shell:
        id, pty_pid, worker_pid, compute_node = mint_uuid(), "pty", 123, None

        async def start_pty(self, *, spawn_args, **_):
            argv.extend(spawn_args)
            return False

        async def worker_alive(self):
            return True

        def model_dump(self, **_):
            return {"id": self.id}

    async def get_shell(_self):
        return _Shell()

    for name in ("get_project", "save", "notify_updated", "reap_if_orphaned"):
        monkeypatch.setattr(AgenticProcess, name, no_op)
    monkeypatch.setattr(AgenticProcess, "_get_or_create_shell", get_shell)
    monkeypatch.setattr(AgenticProcess, "_schedule_gated_pty_delivery", lambda _self, text: delivered.append(text))
    monkeypatch.setattr(api_auth, "apply_api_model_to_options", no_op)
    monkeypatch.setattr(ap, "apply_worker_secret_env", no_op)
    monkeypatch.setattr(cli_worker_base_driver, "worker_path_env", lambda _worker: {"PATH": "/bin"})
    monkeypatch.setattr(cli_worker_base_driver, "worker_bin_folder", lambda _worker: None)

    proc = AgenticProcess(id=mint_uuid(), worker_type=worker_type, workdir=str(tmp_path), load_flowpad_assistant=False)
    if queued:
        proc.queue.enqueue(MESSAGE, source="ui")
    await proc._perform_open(None if queued else MESSAGE, visible=True)

    assert delivered == ([MESSAGE] if typed else [])
    assert any(MESSAGE in arg for arg in argv) is not typed
