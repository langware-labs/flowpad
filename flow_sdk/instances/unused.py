"""An instance that nobody needs any more ends itself.

Sessions launch side instances (``scripts/instance_ctl.sh launch``) and are closed without a ``kill``; each
instance then holds more than a gigabyte for days. Whether it is in use only the instance itself can tell, so
it decides, for itself alone. It ends when ALL of this holds:

* its launcher record names the session that launched it (``owner_session``) and this very backend. A person's
  instance, one launched with ``--keep``, prod and a backend started by hand have no such record;
* nobody used it for :data:`UNUSED_HOURS`: no request, no open connection (a page holds one) and no lasting
  child process (a worker, a deployed agent and a web app are one each). A terminal is one only while something
  runs in it: an agent whose turn is over keeps its worker for days, and six of those kept a whole instance up;
* no worker of that session ran in that time either, in whatever instance (``worker_identity.running``). For a
  moment there is none whenever Flowpad restarts.

The data stays; the record says when it ended, and ``launch`` brings it back.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import time
from dataclasses import replace

import psutil
from starlette.types import ASGIApp, Receive, Scope, Send

from flow_sdk.builtin.agentic_process import AgenticProcess, worker_identity
from flow_sdk.builtin.agentic_process.idle_rest import has_nothing_to_do
from flow_sdk.compute.providers import get_compute_provider
from flow_sdk.compute.providers.desktop.pty_session_manager import pty_registry
from flow_sdk.discovery.flowpad_discovery import DEFAULT_WEBHOOK_PATH
from flow_sdk.instance_settings import ENV_FLOW_INSTANCE, get_instance_settings
from flow_sdk.instances import registry
from flow_sdk.instances.errors import NameInvalid
from flow_sdk.instances.model import LauncherRecord, ProcRef, utc_now_iso
from flow_sdk.instances.procs import terminate_tree
from flow_sdk.server.system_heartbeat import register_heartbeat_task

logger = logging.getLogger(__name__)

#: Awake hours: the monotonic clock stands still while the machine sleeps.
UNUSED_HOURS = 8.0

_connected = 0
_last_used = time.monotonic()
_children: set[psutil.Process] = set()


class ClientMiddleware:
    """Knows who is connected: every request, stream and WebSocket, for as long as it is open. Hook reports do
    not count: each session on the machine sends its own to every instance."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        global _connected, _last_used
        if scope["type"] == "lifespan" or scope["path"] == DEFAULT_WEBHOOK_PATH:
            await self.app(scope, receive, send)
            return
        _connected += 1
        try:
            await self.app(scope, receive, send)
        finally:
            _connected -= 1
            _last_used = time.monotonic()


async def _resting_terminals() -> set[int]:
    """The pids of the terminals nothing runs in: an agent with nothing to do, a shell at its prompt. Not told by
    their output: a resting Claude still repaints now and then. A deployed agent's never rests."""
    terminals = pty_registry.unpinned()
    agents = {row.shell_id: has_nothing_to_do(row) for row in await AgenticProcess.of_shells(terminals)}
    provider = get_compute_provider("local_machine")
    resting = set()
    for shell, state in terminals.items():
        node = state.pty_key[1]
        pid = provider.get_pty_shell_pid(node, shell)
        if agents[shell] if shell in agents else provider.get_pty_foreground_pgid(node, shell) == pid:
            resting.add(pid)
    return resting


def _has_child(resting: set[int]) -> bool:
    """One that was there at the last check already, terminals at rest aside. What the backend starts for itself,
    such as the transcript scan of every minute, is gone by then."""
    global _children
    before, _children = _children, set()
    for child in psutil.Process().children():
        with contextlib.suppress(psutil.NoSuchProcess):
            if child.status() != psutil.STATUS_ZOMBIE:
                _children.add(child)
    return any(child.pid not in resting for child in before & _children)


@register_heartbeat_task("unused_instance")
async def end_if_unused() -> None:
    global _last_used
    try:
        rec = registry.read(get_instance_settings().instance_name)
    except NameInvalid:  # started by hand, under a name no launcher record can have
        return
    # The launcher records its ``uv run``, the parent of this process.
    if rec is None or not rec.owner_session or rec.backend.pid not in (os.getpid(), os.getppid()):
        return
    busy = await asyncio.to_thread(_has_child, await _resting_terminals())
    if busy or await asyncio.to_thread(worker_identity.running, rec.owner_session):
        _last_used = time.monotonic()
    if not _connected and time.monotonic() - _last_used >= UNUSED_HOURS * 3600:
        await asyncio.to_thread(_end, rec)


def _end(rec: LauncherRecord) -> None:
    logger.warning("instance %s ends itself: unused, and session %s is over", rec.name, rec.owner_session)
    # Without pids and ports: they go to others now, and a later ``kill`` would take those down.
    gone = {"backend": ProcRef(log=rec.backend.log), "frontend": ProcRef(log=rec.frontend.log)}
    registry.write(replace(rec, **gone, ended_at=utc_now_iso()))
    try:
        if rec.frontend.pid:
            frontend = psutil.Process(rec.frontend.pid)
            # npm renames its process, which wipes the environment it shows; the vite below it keeps its own.
            tree = (frontend, *frontend.children(recursive=True))
            if any(worker_identity._env(p).get(ENV_FLOW_INSTANCE) == rec.name for p in tree):
                terminate_tree([frontend])
    except psutil.Error as e:
        logger.warning("instance %s: its frontend, pid %s, did not end: %r", rec.name, rec.frontend.pid, e)
    finally:
        os.kill(os.getpid(), signal.SIGTERM)
