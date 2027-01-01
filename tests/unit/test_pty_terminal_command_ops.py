"""Unit tests for the ComputeNode ``terminal-command`` read/admin ops and the
``_PTY_CAP`` FIFO eviction backstop.

Drives the ``PtyActionsMixin`` bodies directly (the surface behind
``terminal-command/<op>``) with a mocked provider/registry — the same
mocked-provider tier as ``test_pty_api.py``. No real OS PTY is spawned:

* ``list``  → active sessions enriched with ``agentic_process_id``
* ``rename`` → updates the handle's display name
* ``ping``  → ``{"alive": bool}`` from ``is_pty_alive``
* ``_PTY_CAP`` eviction → the oldest ``_PTY_EVICT_COUNT`` states for this node
  are closed when the cap is hit (cap lowered via the module-constant seam, so
  no 70 real PTYs are needed).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from flow_sdk.builtin.faas import pty_actions
from flow_sdk.builtin.faas.pty_actions import PtyActionsMixin
from flow_sdk.compute.providers.desktop.pty_session_manager import PtyState, pty_registry


class _Node(PtyActionsMixin):
    """Minimal ComputeNode stand-in carrying only what the mixin reads."""

    def __init__(self, provider: MagicMock) -> None:
        self.id = "cn-1"
        self.node_provider_id = "pn-1"
        self.compute_provider = provider
        self.active_pty_sessions: list[str] = []
        self.typeid = "compute_node-cn-1"


def _request_info(message_id: str = "msg-1") -> MagicMock:
    info = MagicMock()
    info.request_message_id = message_id
    return info


@contextmanager
def _patch_request_info(info):
    """Patch the mixin's ``get_current_request_info`` for the block. Pass a
    ``_request_info()`` for a normal caller or ``None`` for the no-context case."""
    with patch(
        "flow_sdk.builtin.faas.pty_actions.get_current_request_info", return_value=info
    ):
        yield


class _StopBeforeSpawn(Exception):
    """Sentinel: abort start_machine_pty_session right after eviction so the
    DB/disk tail never runs — we only assert the eviction decision here."""


LOWERED_CAP = 4
LOWERED_EVICT_COUNT = 2
SEEDED_STATES = 4
RELAUNCH_YIELDS = 5
_SHELL_ID_PART = 2


@pytest.fixture
def eviction_registry(monkeypatch):
    """Lower the FIFO cap to a deterministic 4/evict-2, stub the registry seams so
    no OS PTY spawns, and snapshot/restore the shared ``pty_registry.states``.

    Returns a namespace with ``evicted`` (keys passed to ``teardown_session``) and
    ``drain()`` to await background cap-eviction tasks; the test populates
    ``pty_registry.states`` itself, then asserts against it."""
    monkeypatch.setattr(pty_actions, "_PTY_CAP", LOWERED_CAP)
    monkeypatch.setattr(pty_actions, "_PTY_EVICT_COUNT", LOWERED_EVICT_COUNT)

    original_states = pty_registry.states
    evicted: list = []

    async def _fake_teardown(key, _session, *, compute_provider=None):
        evicted.append(key)

    async def _fake_generate(*_args, **_kwargs):
        # Reached only after eviction ran — stop here so no DB/disk work fires.
        raise _StopBeforeSpawn

    async def _drain():
        if pty_actions._cap_evict_tasks:
            await asyncio.gather(*list(pty_actions._cap_evict_tasks))

    monkeypatch.setattr(pty_registry, "teardown_session", _fake_teardown)
    monkeypatch.setattr(pty_registry, "get_session", AsyncMock(return_value=None))
    monkeypatch.setattr(pty_registry, "generate_session", _fake_generate)
    try:
        yield SimpleNamespace(evicted=evicted, drain=_drain)
    finally:
        pty_registry.states = original_states


# ---------------------------------------------------------------------------
# input — the per-keystroke hot path
# ---------------------------------------------------------------------------

async def test_input_is_not_logged_at_info_and_never_logs_data(caplog):
    """Every keystroke and mouse report is an ``input`` op: logging it at INFO
    flooded the server log (4 lines per input) with what the user typed."""
    sentinel = "SENTINEL-typed-secret-4b1d"
    provider = MagicMock()
    pty = MagicMock()
    pty.write = AsyncMock()
    provider.get_pty_session = MagicMock(return_value=pty)
    node = _Node(provider)
    info = _request_info()
    info.sub_path = "input"
    info.get_post_data = AsyncMock(return_value={"shell_id": "shell-1", "data": sentinel})

    with caplog.at_level(logging.DEBUG), _patch_request_info(info):
        result = await node._pty_terminal_command()

    assert result.status == "SUCCESS"
    pty.write.assert_awaited_once_with(sentinel.encode())
    assert not [r for r in caplog.records if "[PTY]" in r.getMessage() and r.levelno >= logging.INFO]
    assert not [r for r in caplog.records if sentinel in r.getMessage()]


# ---------------------------------------------------------------------------
# list — active sessions enriched with agentic_process_id
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_list_enriches_with_agentic_process_id(initialize_test_db):
    """A session whose shell a process owns gets the process id joined in, off the
    shell's stored row; the others are left untouched."""
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.shell import Shell

    process = AgenticProcess(id=str(uuid.uuid4()))
    owned = Shell(id=str(uuid.uuid4()), name="one", agentic_process_id=process.id)
    plain = Shell(id=str(uuid.uuid4()), name="two")
    for row in (process, owned, plain):
        await row.save(notify=False)
    provider = MagicMock()
    provider.list_pty_sessions = MagicMock(return_value=[
        {"shell_id": owned.id, "name": "one"},
        {"shell_id": plain.id, "name": "two"},
    ])

    with _patch_request_info(_request_info()):
        result = await _Node(provider)._list_pty_sessions()

    assert result.status == "SUCCESS"
    by_id = {s["shell_id"]: s for s in result.data["content"]["sessions"]}
    assert by_id[owned.id]["agentic_process_id"] == process.id
    assert "agentic_process_id" not in by_id[plain.id]


@pytest.mark.asyncio
async def test_list_requires_request_context():
    """No request context (REST caller with no message id) → FAIL, not a crash."""
    node = _Node(MagicMock())
    with _patch_request_info(None):
        result = await node._list_pty_sessions()
    assert result.status == "FAIL"


@pytest.mark.asyncio
async def test_list_fails_without_provider_node_id():
    """A node with no provider id cannot list — guarded FAIL."""
    node = _Node(MagicMock())
    node.node_provider_id = None
    with _patch_request_info(_request_info()):
        result = await node._list_pty_sessions()
    assert result.status == "FAIL"


# ---------------------------------------------------------------------------
# rename — updates the handle's display name
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_rename_sets_handle_name():
    """rename writes ``name`` onto the live Pty handle and echoes it back."""
    pty = MagicMock()
    pty.name = "old"
    provider = MagicMock()
    provider.get_pty_session = MagicMock(return_value=pty)
    node = _Node(provider)

    with _patch_request_info(_request_info()):
        result = await node._rename_pty_session({"shell_id": "s1", "name": "renamed"})

    assert result.status == "SUCCESS"
    assert pty.name == "renamed"
    assert result.data["content"] == {"shell_id": "s1", "name": "renamed"}


@pytest.mark.asyncio
async def test_rename_missing_name_fails():
    """rename without a name is rejected before touching any handle."""
    node = _Node(MagicMock())
    with _patch_request_info(_request_info()):
        result = await node._rename_pty_session({"shell_id": "s1"})
    assert result.status == "FAIL"


@pytest.mark.asyncio
async def test_rename_unknown_session_fails():
    """rename on a shell with no live PTY handle → FAIL (session not found)."""
    provider = MagicMock()
    provider.get_pty_session = MagicMock(return_value=None)
    node = _Node(provider)
    with _patch_request_info(_request_info()):
        result = await node._rename_pty_session({"shell_id": "ghost", "name": "x"})
    assert result.status == "FAIL"


# ---------------------------------------------------------------------------
# ping — {"alive": bool} from is_pty_alive
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("alive", [True, False], ids=["alive", "dead"])
async def test_ping_reports_is_pty_alive(alive):
    provider = MagicMock()
    provider.is_pty_alive = MagicMock(return_value=alive)
    node = _Node(provider)
    result = await node._ping_pty_session({"shell_id": "s1"})
    assert result.status == "SUCCESS"
    assert result.data == {"alive": alive}
    provider.is_pty_alive.assert_called_once_with("pn-1", "s1")


@pytest.mark.asyncio
async def test_ping_missing_shell_id_fails():
    node = _Node(MagicMock())
    result = await node._ping_pty_session({})
    assert result.status == "FAIL"


# ---------------------------------------------------------------------------
# _PTY_CAP FIFO eviction
# ---------------------------------------------------------------------------


def _seed_node_states(node, n: int) -> list:
    """Populate ``pty_registry.states`` with *n* states for *node* (insertion
    order = age, oldest first). Returns the node keys in order."""
    node_keys = [(node.id, node.node_provider_id, f"shell-{i}") for i in range(n)]
    for k in node_keys:
        pty_registry.states[k] = PtyState(pty_key=k, cols=80, rows=24)
    return node_keys


@pytest.mark.asyncio
async def test_pty_cap_evicts_oldest_first(eviction_registry):
    """When the per-node session count reaches ``_PTY_CAP``, opening one more
    closes exactly the oldest ``_PTY_EVICT_COUNT`` states for THIS node —
    other nodes' states are untouched and newer states survive.
    """
    node = _Node(MagicMock())
    pty_registry.states = {}
    # Four states for this node (oldest first) …
    node_keys = _seed_node_states(node, 4)
    # … plus one for a DIFFERENT node that must never be evicted.
    other_key = ("cn-OTHER", "pn-9", "shell-other")
    pty_registry.states[other_key] = PtyState(pty_key=other_key, cols=80, rows=24)

    node.compute_provider.get_or_create_pty_session = AsyncMock(return_value={"pid": 1})

    with pytest.raises(_StopBeforeSpawn):
        await node.start_machine_pty_session(shell_id="shell-new", connection_id="conn-1")

    # Immediately detached before spawn so cap accounting drops synchronously.
    assert node_keys[0] not in pty_registry.states
    assert node_keys[1] not in pty_registry.states
    assert node_keys[2] in pty_registry.states
    assert node_keys[3] in pty_registry.states
    assert other_key in pty_registry.states

    # Background teardown closes the two oldest THIS-node keys, oldest first.
    await eviction_registry.drain()
    assert eviction_registry.evicted == node_keys[:LOWERED_EVICT_COUNT]


@pytest.mark.asyncio
async def test_pty_cap_eviction_does_not_block_spawn(eviction_registry, monkeypatch):
    """Slow OS teardown during cap eviction must not block spawning the new PTY."""
    node = _Node(MagicMock())
    pty_registry.states = {}
    node_keys = _seed_node_states(node, LOWERED_CAP)

    release = asyncio.Event()
    torn_down: list = []

    async def _slow_teardown(key, _session, *, compute_provider=None):
        await release.wait()
        torn_down.append(key)

    monkeypatch.setattr(pty_registry, "teardown_session", _slow_teardown)
    node.compute_provider.get_or_create_pty_session = AsyncMock(return_value={"pid": 1})

    # Reaches spawn while teardown is still blocked on ``release``.
    with pytest.raises(_StopBeforeSpawn):
        await node.start_machine_pty_session(shell_id="shell-new", connection_id="conn-1")

    assert torn_down == []
    assert node_keys[0] not in pty_registry.states
    assert node_keys[1] not in pty_registry.states

    release.set()
    await eviction_registry.drain()
    assert torn_down == node_keys[:LOWERED_EVICT_COUNT]


@pytest.mark.asyncio
async def test_pty_cap_no_eviction_below_cap(eviction_registry):
    """Below the cap, opening a session evicts nothing."""
    node = _Node(MagicMock())
    pty_registry.states = {}
    _seed_node_states(node, 3)  # three < cap of four

    node.compute_provider.get_or_create_pty_session = AsyncMock(return_value={"pid": 1})

    with pytest.raises(_StopBeforeSpawn):
        await node.start_machine_pty_session(shell_id="shell-new", connection_id="conn-1")
    assert eviction_registry.evicted == []


# ``resize`` with ``repaint`` — a view whose xterm drew output at another size asks for a redraw
# even at an unchanged size (a same-size resize changes no winsize → no SIGWINCH → no redraw).

def _resize_node(cols: int, rows: int):
    from flow_sdk.compute.providers.desktop.local_pty_session import LocalPtySession

    provider = MagicMock()
    provider.resize_pty = AsyncMock()
    state = PtyState(pty_key=("cn-1", "pn-1", "shell-1"), cols=cols, rows=rows)
    mgr = MagicMock()
    mgr.states = {state.pty_key: state}
    provider.get_pty_session = MagicMock(return_value=LocalPtySession("cn-1", "pn-1", "shell-1", provider, mgr))
    return _Node(provider), provider


async def test_resize_to_the_same_size_does_nothing_without_repaint():
    node, provider = _resize_node(122, 40)
    result = await node._resize_pty({"shell_id": "shell-1", "cols": 122, "rows": 40})
    assert result.status == "SUCCESS"
    provider.resize_pty.assert_not_awaited()


async def test_resize_with_repaint_jiggles_at_the_same_size():
    node, provider = _resize_node(122, 40)
    result = await node._resize_pty({"shell_id": "shell-1", "cols": 122, "rows": 40, "repaint": True})
    assert result.status == "SUCCESS"
    assert provider.resize_pty.await_args_list == [(("pn-1", "shell-1", 122, 39),), (("pn-1", "shell-1", 122, 40),)]


async def _evict_with_blocked_teardown(monkeypatch) -> tuple[_Node, list, asyncio.Event, list]:
    """A node at its cap whose eviction is queued and whose OS teardown waits on the returned event."""
    node = _Node(MagicMock())
    pty_registry.states = {}
    node_keys = _seed_node_states(node, SEEDED_STATES)
    release, torn_down = asyncio.Event(), []

    async def _slow_teardown(key, _session, *, compute_provider=None):
        await release.wait()
        torn_down.append(key)

    monkeypatch.setattr(pty_registry, "teardown_session", _slow_teardown)
    node.compute_provider.get_or_create_pty_session = AsyncMock(return_value={"pid": 1})
    with pytest.raises(_StopBeforeSpawn):
        await node.start_machine_pty_session(shell_id="shell-new", connection_id="conn-1")
    return node, node_keys, release, torn_down


@pytest.mark.asyncio
async def test_relaunching_an_evicted_shell_waits_for_its_old_process_to_die(eviction_registry, monkeypatch):
    """The provider keys the OS process by shell id: spawning before the teardown ran would hand
    back the old PTY, which is then killed and its Shell closed."""
    node, node_keys, release, torn_down = await _evict_with_blocked_teardown(monkeypatch)
    _, relaunched, _, newest = node_keys
    closed: list = []
    monkeypatch.setattr(pty_actions, "_close_evicted_shell", AsyncMock(side_effect=closed.append))
    spawned_after: list = []
    node.compute_provider.get_or_create_pty_session = AsyncMock(
        side_effect=lambda *a, **k: spawned_after.append(relaunched in torn_down)
    )
    pty_registry.states.pop(newest)  # below the cap: the relaunch itself evicts nothing

    relaunch = asyncio.create_task(node.start_machine_pty_session(shell_id=relaunched[_SHELL_ID_PART], connection_id="c"))
    for _ in range(RELAUNCH_YIELDS):
        await asyncio.sleep(0)
    assert spawned_after == []
    release.set()
    with pytest.raises(_StopBeforeSpawn):
        await relaunch
    await eviction_registry.drain()

    assert spawned_after == [True]


@pytest.mark.asyncio
async def test_close_all_sessions_finishes_pending_evictions(eviction_registry, monkeypatch):
    """A factory reset must not return while an evicted PTY's process is still to be killed."""
    _node, node_keys, release, torn_down = await _evict_with_blocked_teardown(monkeypatch)

    closing = asyncio.create_task(pty_registry.close_all_sessions())
    release.set()
    await closing

    assert set(node_keys[:LOWERED_EVICT_COUNT]) <= set(torn_down)
    await eviction_registry.drain()
