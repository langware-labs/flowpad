"""A Claude session nobody uses gives its worker back, stays what it was, and comes back when it is asked for.

2026-12-28: nineteen idle sessions held 7 GB."""

import time
import uuid
from unittest.mock import AsyncMock, Mock

import pytest

from flow_sdk.app.actions.watch_registry import add_watch, remove_watch
from flow_sdk.builtin.agentic_process import AgenticProcess, idle_rest
from flow_sdk.builtin.shell import Shell
from flow_sdk.compute.providers.desktop.pty_session_manager import PtyState
from flow_sdk.server import pty_recovery
from flow_sdk.server.routes import websocket


@pytest.fixture
def idle(monkeypatch) -> AgenticProcess:
    """A session whose turn is over, in a tab that no window shows, last used three hours ago."""
    process = AgenticProcess(
        id=str(uuid.uuid4()), shell_id=str(uuid.uuid4()), session_id=str(uuid.uuid4()), worker_type="claude_code",
        status="ready.done", pty_mode=True, visible=True, context_data={idle_rest.SCHEDULES_KEY: 0},
    )
    used_at = time.monotonic() - 3 * 3600  # below zero on a machine that booted a moment ago
    monkeypatch.setattr(idle_rest, "_used_at", {process.id: used_at})
    key = ("node", "@local", process.shell_id)
    monkeypatch.setattr(idle_rest.pty_registry, "states", {key: PtyState(pty_key=key, last_input_at=used_at)})
    return process


def _terminal(process: AgenticProcess) -> PtyState:
    return idle_rest.pty_registry.unpinned()[process.shell_id]


def _shown(process: AgenticProcess, monkeypatch) -> None:
    window = Mock(browser_context={"CurrentPathname": f"/dock/shell/agentic_process-{process.id}"})
    monkeypatch.setattr(websocket, "_active_connections", {"w": window})


@pytest.mark.parametrize(
    "but",
    [
        *(pytest.param(lambda p, m, s=s: setattr(p, "status", s), id=s)
          for s in ("working", "waiting.question", "ready.background", "error.turn.limit", "closed")),
        pytest.param(lambda p, m: p.context_data.update({idle_rest.SCHEDULES_KEY: 1}), id="a /loop runs in it"),
        pytest.param(lambda p, m: p.context_data.clear(), id="it never said whether one does"),
        pytest.param(lambda p, m: _terminal(p).note_input(b"hel"), id="text typed and not sent"),
        pytest.param(lambda p, m: p.queue.enqueue("next"), id="a prompt in its queue"),
        pytest.param(_shown, id="a window shows it"),
        pytest.param(lambda p, m: setattr(p, "session_id", None), id="nothing to resume"),
        pytest.param(lambda p, m: setattr(p, "worker_type", "codex"), id="another harness"),
    ],
)
def test_it_stays_when_something_would_be_lost(idle, monkeypatch, but) -> None:
    assert not idle_rest.keeps(idle)
    but(idle, monkeypatch)
    assert idle_rest.keeps(idle)


@pytest.mark.parametrize(
    "keys, unsent",
    [
        ([b"h", b"i"], True), ([b"h", b"\r"], False), ([b"h", b"\x1b\r"], True), ([b"h", b"\x03"], False),
        ([b"\x1b[200~pasted\x1b[201~"], True), ([b"\x1b[I", b"\x1b[A", b"\x7f"], False),
    ],
)
def test_text_is_unsent_until_enter(idle, keys, unsent) -> None:
    for key in keys:
        _terminal(idle).note_input(key)
    assert _terminal(idle).has_unsent_text == unsent


@pytest.mark.asyncio
async def test_it_rests_keeps_its_status_and_comes_back_only_when_asked(idle, monkeypatch, caplog) -> None:
    await Shell(id=idle.shell_id).save()
    await idle.save()
    running, start = [], AsyncMock()

    async def stop(_shell) -> None:
        running.append(await idle.is_running())

    monkeypatch.setattr(Shell, "stop", stop)
    monkeypatch.setattr(Shell, "worker_alive", AsyncMock(return_value=True))
    monkeypatch.setattr(AgenticProcess, "start_pty", start)

    with caplog.at_level("INFO"):
        await idle_rest.rest_idle_sessions()
        await idle_rest._resting

    rested = await AgenticProcess.get_by_id(idle.id)
    assert running == [False]  # a prompt meanwhile starts it, and is not typed into the dying worker
    assert (rested.status, rested.resting, rested.is_idle) == ("ready.done", True, True)
    assert "rests after 3.0 unused hours" in caplog.text

    add_watch("w", f"shell:{idle.shell_id}")  # its panel is still mounted behind another tab
    try:
        await pty_recovery.run_pty_recovery()
        start.assert_not_awaited()
        await pty_recovery.recover_on_screen(idle.shell_id)
        start.assert_awaited_once()
    finally:
        remove_watch("w", f"shell:{idle.shell_id}")


@pytest.mark.asyncio
async def test_a_session_in_use_starts_its_two_hours_again(idle, monkeypatch) -> None:
    await idle.save()
    rest = AsyncMock()
    monkeypatch.setattr(idle_rest, "_rest", rest)
    with monkeypatch.context() as shown:
        _shown(idle, shown)
        await idle_rest.rest_idle_sessions()
    await idle_rest.rest_idle_sessions()
    rest.assert_not_called()
