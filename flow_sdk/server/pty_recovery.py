"""PTY recovery watchdog + the distinct ``recovered`` event.

A PTY worker is a child of the backend; on restart the previous process's
children die (SIGHUP) and the new process starts with an empty in-memory PTY
registry, leaving entities in a split-brain (``status=running`` + dead
``worker_pid``). This watchdog reconciles a dead visible session's worker and
respawns it through the existing ``AgenticProcess._perform_open`` path (drops
the stale shell, relaunches with scrollback replay + resume — see
agentic_process.py).

Recovery is **on-demand, never a global sweep.** A session is respawned only
while a live connection is *watching* it (its process/shell is open in a UI);
an unopened session stays dead until the user loads it. Respawning every dead
PTY at startup mass-allocated ptys and exhausted the OS pty device pool
(``OSError: out of pty devices`` — the crash-loop this guards against). The
one exception is ``resume_cut_sessions``: a turn the restart cut goes on. The
sweep runs periodically (``start_recovery_task``), so a worker that dies
*mid-session* (a claude crash while an open UI keeps watching) is also
respawned; at boot nothing is watched yet, so restart recovery lands on the
first tick after a client re-watches, not before — except the terminal on
screen, which its own attach respawns at once (``recover_on_screen``).
Connection membership (attach/detach on WS connect/disconnect) is a separate,
fully backend-owned FSM in ``pty_session_manager.PtyRegistry``; this module only
handles a dead *worker*.

Recovered process ids are recorded for as long as the respawned worker is the
process's current one, so the distinct ``recovered`` event is delivered when a
client (re)watches a recovered process ("recovered AND a UI is connected", per
design) — the SDK then re-attaches its PTY stream. The id is forgotten with the
process's other per-process state (close, delete, self-exit).
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from uuid import uuid4

from flow_sdk import toplog
from flow_sdk.builtin.agentic_process import worker_identity

logger = logging.getLogger(__name__)

# Processes whose worker was respawned and is still the current one. A client
# that watches one of these gets a ``recovered`` event (the watchdog itself runs
# before clients reconnect, so emission is gated on the (re)watch, not on
# recovery time). The id is dropped when the process goes away
# (``forget_recovered``, called from the per-process release): there is no
# respawned worker left to re-attach to, and the set would otherwise grow by
# one per recovered process for the life of the backend.
_RECOVERED_IDS: set[str] = set()


def mark_recovered(process_id: str) -> None:
    _RECOVERED_IDS.add(process_id)


def forget_recovered(process_id: str) -> None:
    _RECOVERED_IDS.discard(process_id)


def was_recovered(process_id: str) -> bool:
    return process_id in _RECOVERED_IDS


def _recovered_message(process_id: str | None, shell_id: str | None, worker_pid: int | None) -> str:
    return json.dumps(
        {
            "message_type": "recovered_msg",
            "message_id": str(uuid4()),
            "to_entity": f"agentic_process-{process_id}" if process_id else f"shell-{shell_id}",
            "process_id": process_id,
            "shell_id": shell_id,
            "worker_pid": worker_pid,
            "t": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
    )


async def emit_recovered_to_connection(
    connection_id: str, process_id: str | None, shell_id: str | None, worker_pid: int | None
) -> None:
    from flow_sdk.core.network.connections import get_connection

    ws = get_connection(connection_id)
    if ws is None:
        return
    try:
        await ws.send_text(_recovered_message(process_id, shell_id, worker_pid))
    except Exception:
        logger.exception("pty-recovery: failed to send recovered_msg to %s", connection_id)


async def notify_watchers_recovered(process_id: str | None, shell_id: str | None, worker_pid: int | None) -> None:
    """Push ``recovered`` to every connection currently watching the process
    (or its shell). Called both at recovery time (covers already-connected
    clients) and from the watch path (covers clients that connect later).
    ``process_id`` is None for bare shells — the shell watch key still routes
    the event, and the client re-attach hook keys on ``shell_id``."""
    from flow_sdk.app.actions.watch_registry import get_watched_by

    keys = [f"agentic_process:{process_id}"] if process_id else []
    if shell_id:
        keys.append(f"shell:{shell_id}")
    seen: set[str] = set()
    for key in keys:
        for conn_id in get_watched_by(key):
            if conn_id in seen:
                continue
            seen.add(conn_id)
            await emit_recovered_to_connection(conn_id, process_id, shell_id, worker_pid)


async def maybe_emit_recovered_on_watch(connection_id: str, entity_type: str, entity_id: str) -> None:
    """Watch-path hook: when a client watches a process that recovered this
    backend lifetime, deliver the ``recovered`` event to that connection.

    Also fires for a shell watch by resolving its owning process.
    """
    process_id: str | None = None
    if entity_type == "agentic_process":
        process_id = entity_id
    elif entity_type == "shell":
        from flow_sdk.builtin.agentic_process import AgenticProcess

        try:
            owner = await AgenticProcess.get_one({"shell_id": entity_id})
            process_id = owner.id if owner else None
        except Exception:
            process_id = None
    if not process_id or not was_recovered(process_id):
        return
    # The client matches the event on process_id and re-attaches via the full
    # onConnected handshake (it ignores worker_pid and only uses shell_id as a
    # secondary match key), so emit with just process_id — no extra entity reads.
    await emit_recovered_to_connection(connection_id, process_id, None, None)


async def reconcile_orphaned_workers() -> None:
    """Write down what the restart cut, before serving: ``StatusEvent.BACKEND_RESTARTED``.

    The previous backend's terminal workers died with it (SIGHUP); a chat worker that outlived it is
    ended here, by the identity its row saved (``worker_identity``). A turn in flight reads ``ready.interrupted``
    and an exit under way ``closed``; a terminal otherwise keeps its status, because
    ``run_pty_recovery`` respawns the watched ones (with ``--resume``). Pure DB writes, no spawn, so the
    first bootstrap is already right; ``save()`` emits the data_op for connected clients.
    """
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.session_status import (
        CLOSING,
        STARTING,
        WAITING_PLAN,
        WAITING_QUESTION,
        WORKING,
        StatusEvent,
    )
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp

    try:
        # Only a status a restart can change (``StatusEvent.BACKEND_RESTARTED``); a route row's worker
        # lives elsewhere.
        procs = await AgenticProcess.local_rows(entities_filter=QueryFilter(
            match=ExpressionNode(op=QueryOp.IN, operands=["status", [WORKING, STARTING, CLOSING, WAITING_QUESTION, WAITING_PLAN]])
        ))
    except Exception:
        logger.exception("reconcile: failed to enumerate processes")
        return

    running_elsewhere = await _deployments_running_their_own_process()
    for proc in procs:
        try:
            if str(getattr(proc, "deployment_id", "") or "") in running_elsewhere:
                continue  # a running deployment's loop process owns it, and outlived this restart
            if proc.worker_proc:
                # The worker this row names outlived the backend (a chat worker is not its child's
                # child any more): it runs unsupervised. End it; its turn reads interrupted below.
                await worker_identity.end(proc)
            if proc.apply_status(StatusEvent.BACKEND_RESTARTED):
                await proc.save()  # emits data_op → reactive correction in connected UIs
                logger.info("reconcile: session %s is now %s after the restart", proc.id, proc.status)
        except Exception:
            logger.exception("reconcile: failed on %s", getattr(proc, "id", "?"))


#: What a session cut by a restart is told, so its turn goes on.
RESTART_PROMPT = "Flowpad restart took place, Continue"
RESTART_SOURCE = "restart"


async def resume_cut_sessions() -> None:
    """Send ``RESTART_PROMPT`` to each of a person's sessions the restart cut and that was not
    dismissed (``deliver_when_idle`` starts a stopped one); a background run is left alone. The one
    boot-time start in this module: bounded to turns that were running, and one by one, as a start
    allocates a pty.
    A live session's host process is left to ``recover_interrupted_sessions``, which re-runs its prompt."""
    from flow_sdk.app.actions.execute_prompt import _sessions_in
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.session_status import CUT_BY_APP, interrupted
    from flow_sdk.builtin.remote_worker_session import ACTIVE_STATUSES
    from flow_sdk.builtin.tab import process_tab
    from flow_sdk.server.routes.bootstrap import ensure_secret_recovery

    try:
        await ensure_secret_recovery()  # a worker's launch reads its secrets
        procs = await AgenticProcess.local_rows({"status": interrupted(CUT_BY_APP)})
        hosting = {str(s.host_process_id) for s in await _sessions_in(ACTIVE_STATUSES)} if procs else set()
    except Exception:
        logger.exception("resume: failed to enumerate the sessions the restart cut")
        return
    for proc in procs:
        try:
            if proc.dismissed or str(proc.id) in hosting:
                continue
            # Someone's session: shown as one, or its tab is open (a chat session is not ``visible``).
            if not proc.is_persons_session() and await process_tab(str(proc.id)) is None:
                continue
            if any(e.get("source") == RESTART_SOURCE for e in proc.queue.read().get("entries") or []):
                continue  # a paused queue still holds the last restart's prompt
            result = await proc.deliver_when_idle(RESTART_PROMPT, source=RESTART_SOURCE)
            logger.info("resume: session %s after the restart: %s", proc.id, result.detail)
        except Exception:
            logger.exception("resume: failed on %s", getattr(proc, "id", "?"))


async def _deployments_running_their_own_process() -> set[str]:
    """Ids of the agent deployments whose loop process is alive — their workers are not orphans."""
    try:
        from flow_sdk.builtin.agent_serve import running_deployments

        return {str(d.id) for d in await running_deployments()}
    except Exception:
        logger.exception("reconcile: could not read the running deployments")
        return set()


def _watched_keys() -> set[str]:
    """Union of the ``type:id`` entity keys any live connection is currently
    watching. A watch is registered when a UI loads the process / terminal view
    (see ``watch_registry.create_watch``), so membership is the "the user has
    this open" signal that makes recovery ON-DEMAND."""
    from flow_sdk.app.actions.watch_registry import get_watched_entities

    watched = get_watched_entities()  # {connection_id: {entity_key, ...}}
    return set().union(*watched.values()) if watched else set()


def _watched_ids(watched: set[str], prefix: str) -> list[str]:
    """The ids of the watched keys of one kind (``agentic_process:<id>`` / ``shell:<id>``)."""
    return sorted(key.partition(":")[2] for key in watched if key.startswith(prefix))


async def run_pty_recovery() -> None:
    """Reconcile + respawn dead PTYs for the processes/terminals a UI currently has
    OPEN — agentic workers (with ``--resume``) and bare terminals (a fresh shell).
    Both kinds are ``Shell``-backed; the only divergence is the liveness signal and
    the respawn entry, handled per-pass below.

    Recovery is **on-demand, never a global sweep.** Only a session whose process
    (or its shell) is actively *watched* by a live connection is respawned; an
    unopened session stays dead until the user loads it. Respawning every dead PTY
    at startup mass-allocated ptys and exhausted the OS pty device pool
    (``OSError: out of pty devices`` — the crash-loop this guards against). When
    nothing is watched (the common idle tick) we skip the DB queries entirely.

    The tick runs every few seconds for as long as ANY watch exists — a finished
    agent, a project, a conversation — so each pass asks the database only for the
    rows it can act on (live PTY-transport processes; watched running shells) and
    never enumerates a table."""
    # Only a watched process or shell can be recovered; a watch on anything else
    # (or none at all — the common idle tick) needs no query.
    watched = {key for key in _watched_keys() if key.startswith(("agentic_process:", "shell:"))}
    if watched:
        await _recover(watched)


async def recover_on_screen(shell_id: str) -> None:
    """The same pass for the one terminal a client is attaching to on screen, now: until the
    watchdog's next tick the person would type into a dead terminal. However long it sat idle —
    being on screen is the proof the recency window stands in for."""
    toplog.log("pty", "recover_on_screen shell=%s", shell_id)
    await _recover({f"shell:{shell_id}"}, idle_limit=False)


async def _recover(watched: set[str], *, idle_limit: bool = True) -> None:
    """Respawn the dead PTYs among the ``watched`` process/shell keys, one by one."""
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.agentic_process import NOT_ON_PTY_TRANSPORT
    from flow_sdk.builtin.agentic_process.session_status import LIVE_STATUSES, STARTING
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp
    from flow_sdk.server.routes.websocket import on_screen

    # Only a live (RUNNING/STARTING), watched process can be respawned: query just those rows.
    live = [*LIVE_STATUSES, STARTING]
    by_watch = [
        ExpressionNode(op=QueryOp.IN, operands=[field, ids])
        for field, ids in (("id", _watched_ids(watched, "agentic_process:")), ("shell_id", _watched_ids(watched, "shell:")))
        if ids
    ]
    try:
        # local_rows: a route row is never respawned here
        procs = await AgenticProcess.local_rows(
            entities_filter=QueryFilter(
                match=ExpressionNode(
                    op=QueryOp.AND,
                    operands=[
                        ExpressionNode(op=QueryOp.IN, operands=["status", live]),
                        ExpressionNode(op=QueryOp.OR, operands=by_watch),
                    ],
                )
            )
        )
    except Exception:
        # Skip both passes this tick rather than recover on a partial picture.
        logger.exception("pty-recovery: failed to query live processes")
        return

    for proc in procs:
        try:
            # The transport is read off the hydrated row, not put in the query:
            # ``pty_mode`` defaults to true, and a stored row that predates the
            # field has no value for the query to match.
            if not proc.pty_mode:
                continue  # headless transport → reconcile_orphaned_workers owns it
            if not proc.shell_id:
                continue
            if proc.resting and idle_limit and not on_screen(proc.id, proc.shell_id):
                continue  # its worker was given back; a panel nobody looks at does not bring it back
            # On-demand gate (the query already narrows to watched rows; kept as the backstop).
            if f"agentic_process:{proc.id}" not in watched and f"shell:{proc.shell_id}" not in watched:
                continue
            shell = await proc.shell()
            alive = False
            if shell is not None:
                try:
                    alive = bool(await shell.has_attachable_pty() and await shell.worker_alive())
                except Exception:
                    alive = False
            if alive:
                continue  # genuinely survived (in-process reattach — rare)
            if proc.start_failure or proc.launch_blocked():  # a respawn shows the same prompt (trust-decline loop)
                continue

            logger.info("pty-recovery: recovering %s (worker dead after restart)", proc.id)
            # Go through the LOCKED public entry (start_pty holds the per-process
            # _OPEN_LOCKS) — the SDK's own auto-recovery sweep calls open()
            # concurrently when the client re-watches, and two unserialized
            # _perform_open on one shell race (one drops the PTY the other just
            # created). start_pty → _perform_open emits the ``recovered`` event
            # from its shared recovery branch, so the event fires whether the
            # watchdog or the sweep wins the respawn (no double-emit here).
            from flow_sdk.responses.response import ApiFailResponse

            result = await proc.start_pty(recovering=True)
            if isinstance(result, ApiFailResponse) and result.message == NOT_ON_PTY_TRANSPORT:
                continue  # switched to chat while this pass was deciding: that ended the PTY
            ok = not isinstance(result, ApiFailResponse)
            toplog.log(
                "pty", "recovery process=%s shell=%s ok=%s error=%r",
                proc.id, proc.shell_id, ok, None if ok else result.message,
            )
            if not ok:
                logger.warning("pty-recovery: %s open failed: %s", proc.id, result.message)
            else:
                logger.info("pty-recovery: recovered %s", proc.id)
        except Exception:
            logger.exception("pty-recovery: failed to recover %s", getattr(proc, "id", "?"))

    await _recover_bare_shells(watched, idle_limit=idle_limit)


# A bare terminal (no agentic worker) is just a Shell with worker_pid=None, so
# the agentic pass above (keyed on worker_alive) never touches it. Liveness for a
# bare shell is solely "is the PTY process attachable"; respawn is a fresh
# Shell.start_pty(). The watched gate (below) is the primary "user has it open"
# signal; the recency window is a secondary guard against reviving a long-dead
# "running" record (an abandoned tab whose disk row was never closed).
_BARE_SHELL_RECOVERY_WINDOW_SECONDS = 3600


async def _recover_bare_shells(watched: set[str], *, idle_limit: bool) -> None:
    from datetime import datetime, timezone

    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.shell import Shell, ShellStatus
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp

    # On-demand gate: only a terminal a UI actually has open, and only a RUNNING
    # one, is a candidate — so those two conditions ARE the query.
    watched_shell_ids = _watched_ids(watched, "shell:")
    if not watched_shell_ids:
        return
    try:
        shells = await Shell.get_all(
            entities_filter=QueryFilter(
                match=ExpressionNode(
                    op=QueryOp.AND,
                    operands=[
                        ExpressionNode(op=QueryOp.IN, operands=["id", watched_shell_ids]),
                        ExpressionNode(op=QueryOp.EQ, operands=["status", ShellStatus.RUNNING.value]),
                    ],
                )
            )
        )
    except Exception:
        logger.exception("pty-recovery: failed to query watched shells")
        return
    if not shells:
        return

    # A shell owned by a process — in ANY lifecycle state — is never recovered as
    # a bare terminal: a fresh shell there would drop the worker's --resume
    # session. The agentic pass above is its only respawn path.
    try:
        owners = await AgenticProcess.of_shells(shell.id for shell in shells)
    except Exception:
        # Can't tell which shells are agentic-owned this tick — skip the pass.
        logger.exception("pty-recovery: failed to resolve shell owners")
        return
    agentic_shell_ids = {owner.shell_id for owner in owners}

    now = datetime.now(timezone.utc)
    for shell in shells:
        try:
            if shell.id in agentic_shell_ids:
                continue
            # Recency gate — skip a long-dead "running" record; only revive a
            # terminal the user plausibly still has open. A missing/unparseable
            # last_active_at (ts is None) falls through and is treated as recent.
            ts = Shell._as_datetime(getattr(shell, "last_active_at", None))
            if idle_limit and ts and (now - ts).total_seconds() > _BARE_SHELL_RECOVERY_WINDOW_SECONDS:
                continue
            try:
                attachable = await shell.has_attachable_pty()
            except Exception:
                attachable = False
            if attachable:
                continue  # PTY survived in-process (rare) — nothing to do

            logger.info("pty-recovery: recovering bare shell %s (PTY dead after restart)", shell.id)
            await shell.start_pty()
            logger.info("pty-recovery: recovered bare shell %s", shell.id)
            toplog.log("pty", "recovery shell=%s bare=True ok=True", shell.id)
            # Tell watching clients their shell is back so an already-open pane
            # re-attaches its output stream (the agentic pass does the same;
            # without this, a pane whose reconnect-time attach raced ahead of
            # recovery stays deaf — frozen-terminal RCA, bug A).
            await notify_watchers_recovered(None, shell.id, None)
        except Exception:
            logger.exception("pty-recovery: failed to recover bare shell %s", getattr(shell, "id", "?"))


# Background periodic watchdog (mid-session dead-worker respawn). Mirrors
# PtyRegistry.start_cleanup_task: a single cancellable loop. ``run_pty_recovery``
# is idempotent and re-entrant-safe (start_pty holds the per-process _OPEN_LOCKS),
# so a periodic sweep never double-spawns.
_recovery_task = None


async def start_recovery_task(interval_seconds: int = 5) -> None:
    """Run ``run_pty_recovery`` once now, then every ``interval_seconds``."""

    global _recovery_task
    if _recovery_task is not None and not _recovery_task.done():
        logger.warning("pty-recovery: watchdog already running")
        return

    async def _loop() -> None:
        logger.info("pty-recovery: watchdog started (interval %ss)", interval_seconds)
        while True:
            try:
                await run_pty_recovery()
                await asyncio.to_thread(worker_identity.note_descendants)
                await asyncio.sleep(interval_seconds)
            except asyncio.CancelledError:
                logger.info("pty-recovery: watchdog cancelled")
                break
            except Exception:
                logger.exception("pty-recovery: watchdog tick failed")
                await asyncio.sleep(interval_seconds)

    _recovery_task = asyncio.create_task(_loop(), name="pty-recovery")


async def stop_recovery_task() -> None:
    """Stop the periodic watchdog (best-effort)."""

    global _recovery_task
    if _recovery_task is not None and not _recovery_task.done():
        _recovery_task.cancel()
        try:
            await _recovery_task
        except asyncio.CancelledError:
            pass
    _recovery_task = None
