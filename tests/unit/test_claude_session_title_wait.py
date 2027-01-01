"""A headless first turn ends with its answer, and its process stays until the CLI has made the session title.

``claude -p`` makes the title beside the turn and drops it when its stdin closes. So the worker is parked for
the title: not a turn, not background work, and its process ends with the title's answer.
"""

from __future__ import annotations

import asyncio
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path

import psutil
import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.assets.types.claude_project_path import encode_claude_project_dir
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.agentic_process import (
    _PROMPT_TASKS,
    _PROMPT_WORKERS,
    any_prompt_in_flight,
    prompt_worker_parked,
)
from flow_sdk.builtin.agentic_process.cli_drivers import api_auth
from flow_sdk.builtin.agentic_process.cli_drivers.claude import ClaudeCLIStreamWorker
from flow_sdk.builtin.agentic_process.cli_drivers.claude import driver as claude_driver
from flow_sdk.builtin.tab import Tab
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.instance_settings import get_instance_settings, reset_instance_settings
from tests.utils.fake_cli import make_fake_cli_bin, seed_harness_capability

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

PROMPT = "why is the sea blue"
TITLE = "Colour of the sea"

# Answers every message at once. The title request waits for the file ``title``, which says how it goes.
FAKE_CLAUDE = textwrap.dedent(
    """
    import json, os, subprocess, sys, threading, time
    from pathlib import Path

    transcript, title, sid = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    out = threading.Lock()

    def emit(event):
        with out:
            print(json.dumps({"session_id": sid, **event}), flush=True)

    def record(row):
        with transcript.open("a", encoding="utf-8") as file:
            file.write(json.dumps({"sessionId": sid, **row}) + "\\n")

    def make_title(request_id):
        while not title.exists():
            time.sleep(0.02)
        how = title.read_text()
        if how == "die":
            os._exit(3)
        if how == "success":
            record({"type": "ai-title", "aiTitle": "Colour of the sea"})
        emit({"type": "control_response", "response": {"subtype": how, "request_id": request_id}})

    for line in sys.stdin:
        message = json.loads(line)
        if message.get("type") == "user":
            text = message["message"]["content"][0]["text"]
            emit({"type": "system", "subtype": "session_state_changed", "state": "running"})
            record({"type": "user", "uuid": text, "message": {"role": "user", "content": text}})
            answer = {"role": "assistant", "content": [{"type": "text", "text": "done"}], "stop_reason": "end_turn"}
            record({"type": "assistant", "uuid": text + "-answer", "message": answer})
            emit({"type": "assistant", "message": answer})
            if "server" in text:
                quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
                server = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **quiet)
                title.with_name("server").write_text(str(server.pid))
            tasks = [{"task_id": "b1"}] if "in the background" in text else []
            emit({"type": "system", "subtype": "background_tasks_changed", "tasks": tasks})
            emit({"type": "result", "subtype": "success", "is_error": "fail" in text})
        elif message["request"]["subtype"] == "generate_session_title":
            threading.Thread(target=make_title, args=(message["request_id"],), daemon=True).start()
            emit({"type": "system", "subtype": "session_state_changed", "state": "idle"})
            continue
        else:
            continue
        if title.with_name("asked").exists():
            emit({"type": "system", "subtype": "session_state_changed", "state": "idle"})
        title.with_name("asked").touch()
    """
)


async def _until(done: Callable[[], bool]) -> None:
    async with asyncio.timeout(15):
        while not done():
            await asyncio.sleep(0.02)


class _Session:
    """One headless Claude session on the fake CLI, its title held back until :meth:`answer_title`."""

    def __init__(self, process: AgenticProcess, tab: Tab, title: Path) -> None:
        self.process, self.tab, self.title = process, tab, title
        self.frames: list[dict] = []

    async def send(self, text: str) -> None:
        response = await self.process.prompt(text)
        assert response.data["status"] == "started"
        self.worker: ClaudeCLIStreamWorker = _PROMPT_WORKERS[self.process.id]
        self.task: asyncio.Task = _PROMPT_TASKS[self.process.id]

    async def turn_ends(self) -> None:
        await _until(lambda: prompt_worker_parked(self.process.id) or self.task.done())
        while (await self.stored()).status == ss.WORKING:
            await asyncio.sleep(0.02)

    async def answer_title(self, how: str) -> None:
        self.title.write_text(how)
        async with asyncio.timeout(15):
            await self.task

    async def stored(self) -> AgenticProcess:
        return await AgenticProcess.get_by_id(self.process.id)

    async def tab_name(self) -> str | None:
        return (await Tab.get_by_id(self.tab.id)).name

    def status_subtypes(self) -> set[str]:
        return {str(frame["attributes"].get("subtype")) for frame in self.frames}


@pytest.fixture
async def session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    # ``.claude`` in the path is how a transcript is attributed to its vendor.
    home = str(tmp_path / ".claude")
    monkeypatch.setenv("FLOWPAD_CLAUDE_HOME", home)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", home)
    reset_instance_settings()
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    seed_harness_capability(monkeypatch, "claude", make_fake_cli_bin(tmp_path, "claude")[0])

    process = AgenticProcess(id=mint_uuid(), worker_type=WorkerType.CLAUDE_CODE, pty_mode=False, workdir=str(tmp_path))
    process.session_id = mint_uuid()
    await process.save()
    tab = Tab(id=mint_uuid(), target_type=process.type, target_id=process.id)
    await tab.save()
    projects = get_instance_settings().claude_projects_dir
    transcript = projects / encode_claude_project_dir(tmp_path) / f"{process.session_id}.jsonl"
    transcript.parent.mkdir(parents=True)
    current = _Session(process, tab, tmp_path / "title")
    build_spawn = ClaudeCLIStreamWorker._build_spawn

    def spawn_fake(self, context, prompt):
        _, env, stdin_payload = build_spawn(self, context, prompt)
        argv = [sys.executable, str(script), str(transcript), str(current.title), process.session_id]
        return argv, env, stdin_payload

    async def no_credential(_target, _process):
        """The fake CLI needs none, and the test machine has none."""

    async def keep_frame(_process, frame):
        current.frames.append(frame)

    monkeypatch.setattr(api_auth, "stamp_api_model", no_credential)
    monkeypatch.setattr(claude_driver, "apply_worker_secret_env", no_credential)
    monkeypatch.setattr(ClaudeCLIStreamWorker, "_build_spawn", spawn_fake)
    monkeypatch.setattr(AgenticProcess, "emit_flow_data", keep_frame)
    yield current
    await process.exit()
    reset_instance_settings()


async def test_the_turn_ends_before_its_title_and_the_late_title_names_the_session(session: _Session):
    await session.send(PROMPT)
    await session.turn_ends()

    row = await session.stored()
    assert row.status == ss.READY_DONE and session.worker._proc.returncode is None
    assert row.model_dump()["background_work"] is False
    assert not any_prompt_in_flight()
    assert await session.tab_name() == PROMPT
    assert (await row._http_stop_background()).status_code == 409

    await row._http_cancel_prompt()  # a Stop that comes after the answer
    await row.follow_worker()  # what the title's own transcript write triggers
    assert (await session.stored()).status == ss.READY_DONE

    await session.answer_title("success")

    row = await session.stored()
    assert (row.name, await session.tab_name()) == (TITLE, TITLE)
    assert row.status == ss.READY_DONE and session.worker._proc.returncode == 0
    assert "turn_aborted" not in session.status_subtypes()


@pytest.mark.parametrize("how", ["error", "die"])
async def test_a_title_that_never_comes_leaves_the_finished_turn_as_it_was(session: _Session, how: str):
    await session.send(PROMPT)
    await session.turn_ends()
    await session.answer_title(how)

    assert session.worker._proc.returncode is not None
    assert (await session.stored()).status == ss.READY_DONE
    assert await session.tab_name() == PROMPT
    assert "exit-error" not in session.status_subtypes()


async def test_a_message_sent_meanwhile_goes_to_the_same_process_and_the_title_still_comes(session: _Session):
    await session.send(PROMPT)
    await session.turn_ends()
    first = session.worker

    await session.send("and the sky?")
    assert session.worker is first
    await session.turn_ends()
    await session.answer_title("success")

    assert await session.tab_name() == TITLE


async def test_a_message_in_another_permission_mode_does_not_go_to_the_waiting_process(session: _Session):
    await session.send(PROMPT)
    await session.turn_ends()

    assert not await session.process._deliver_to_parked_worker("plan it", permission_mode="plan")
    assert session.worker._proc.returncode is not None and session.process.id not in _PROMPT_WORKERS


OPTIONS = {
    "model": {"model": "opus"},
    "allowed_tools": {"allowed_tools": ["Read(/tmp/invoice.pdf)"]},
    "disallowed_tools": {"disallowed_tools": ["Write"]},
}


@pytest.mark.parametrize("changed", [*OPTIONS, "instructions"])
async def test_a_message_with_other_launch_options_does_not_go_to_the_waiting_process(session: _Session, changed: str):
    """The options are fixed when the process starts, so the message needs a process of its own."""
    await session.send(PROMPT)
    await session.turn_ends()
    process = await session.stored()  # each request reads its own copy
    if changed == "instructions":
        process.instructions = "Answer in one word."
    else:
        process.cli_config = {**(process.cli_config or {}), **OPTIONS[changed]}

    assert not await process._deliver_to_parked_worker("and the sky?")
    assert session.worker._proc.returncode is not None and process.id not in _PROMPT_WORKERS


async def test_a_message_read_from_the_stored_session_still_goes_to_the_waiting_process(session: _Session):
    await session.send(PROMPT)
    await session.turn_ends()

    assert await (await session.stored())._deliver_to_parked_worker("and the sky?")


async def test_ending_the_waiting_process_leaves_the_server_the_agent_started(session: _Session):
    """A server started with ``nohup ... &`` outlives a CLI that exits by itself, so the CLI is let to do that."""
    await session.send("start a server")
    await session.turn_ends()
    server = psutil.Process(int(session.title.with_name("server").read_text()))
    try:
        assert not await session.process._deliver_to_parked_worker("plan it", permission_mode="plan")
        assert session.worker._proc.returncode == 0
        assert server.is_running()
    finally:
        if server.is_running():
            server.kill()


async def test_real_background_work_still_shows_while_the_title_is_pending(session: _Session):
    await session.send("build it in the background")
    await session.turn_ends()

    assert (await session.stored()).model_dump()["background_work"] is True
    assert any_prompt_in_flight()
    assert (await session.process._http_stop_background()).data == {"stopped": True}


async def test_a_failed_first_turn_does_not_wait_for_a_title(session: _Session):
    await session.send("fail")
    async with asyncio.timeout(15):
        await session.task

    assert session.worker._proc.returncode == 0


async def test_closing_the_session_ends_the_waiting_process(session: _Session):
    await session.send(PROMPT)
    await session.turn_ends()

    await session.process.exit()

    assert session.worker._proc.returncode is not None
    assert (await session.stored()).status == ss.CLOSED
    assert "turn_aborted" not in session.status_subtypes()
