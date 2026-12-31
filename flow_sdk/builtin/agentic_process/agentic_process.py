"""AgenticProcess entity — vendor-pure orchestration over a ``WorkerDriver``.

The entity holds a ``WorkerDriver`` (resolved via ``get_driver(worker_type)``)
and never branches on ``worker_type`` itself. Vendor specifics — Claude vs
Codex CLI shape, transcript layout, prompt composition, status interpretation
— live in ``cli_drivers/{claude,codex}/driver.py``. New vendors plug in by
implementing the ``WorkerDriver`` Protocol and registering with ``get_driver``.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import json
import logging
import os
import signal
import time
from collections.abc import Iterable, Iterator
from datetime import datetime, timezone
from enum import Enum
from functools import cached_property, lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, ClassVar, List, NamedTuple
from uuid import uuid4

from pydantic import SerializationInfo, model_serializer, model_validator

from flow_sdk import toplog
from flow_sdk._compat import StrEnum
from flow_sdk.api.api_types.api_field import APIField, Persist, Sharing
from flow_sdk.assets.asset import Asset
from flow_sdk.assets.catalog import (
    AssetDescriptor,
)
from flow_sdk.assets.directory import AssetDir
from flow_sdk.assets.folder import AssetFolder
from flow_sdk.assets.usage import AssetUsage
from flow_sdk.builtin.agent_hook import HookEventType
from flow_sdk.builtin.agentic_process import idle_rest, permission_wait, transcript_cache, turn_cut, worker_identity
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.activity_bridge import (
    end_process_activity,
    sync_process_activity,
)
from flow_sdk.builtin.agentic_process.cli_drivers import (
    AgenticContext as _AgenticContext,
)
from flow_sdk.builtin.agentic_process.cli_drivers import (
    AgenticProcessContextKey,
    AgentOptions,
    WorkerDriver,
    WorkerSpawnError,
    apply_worker_env,
    apply_worker_secret_env,
    clear_spawn_latch,
    get_driver,
    latch_spawn_failure,
    latch_turn_failure,
)
from flow_sdk.builtin.agentic_process.display_context import (
    AUTOMATION_FORM_KEY,
    DISPLAY_CONTEXT_KEY,
    DISPLAY_KEYS,
    ICON_DRAFTS_KEY,
    SHOW_KEYS,
    DisplayContextTooLarge,
    NothingShown,
    describe_display_context,
    same_history_target,
    take_prompt_context,
    with_display_context,
    with_proposed_form,
    without_stale_display_context,
)
from flow_sdk.builtin.agentic_process.launch_health import BLOCKING_CODES, SERVER_FIXES, LaunchError, launch_refusal
from flow_sdk.builtin.agentic_process.naming.state import SessionNameState
from flow_sdk.builtin.agentic_process.process_assets import (
    PreparedProcessAssets,
    ProcessAssets,
    SystemInstructionAssets,
)
from flow_sdk.builtin.agentic_process.process_hooks import clear_process_hook_callbacks
from flow_sdk.builtin.agentic_process.session_status import StatusEvent
from flow_sdk.builtin.agentic_process.status_predicates import is_ready_for_input, is_turn_busy
from flow_sdk.builtin.agentic_process.subagent_substreams import forget_subagents, listed_subagents
from flow_sdk.builtin.agentic_process.switch_mode_spec import (
    SwitchModeBodyError,
    SwitchToCliBody,
    parse_switch_mode_body,
)
from flow_sdk.builtin.agentic_process.turn_error import turn_error_reason
from flow_sdk.builtin.agentic_process.worker_turns import WorkerTurns, worker_turns_for
from flow_sdk.builtin.process_lifecycle import is_recoverable_worker_interruption
from flow_sdk.core import Entity, action
from flow_sdk.core.entity.context_data_schemas import SessionLinkContextData, SessionRelation
from flow_sdk.core.flow.models.webhook_flow_data import AgentHookData
from flow_sdk.core.flow.streaming.response_handler import StreamingResponseHandler
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.flowpad_types.enums import ProcessKind, WorkerType
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.indexer.functions.claude_sessions import get_claude_session
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.request_context.navigation_cause import caused_by, current_cause
from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.mcp_spec import McpSpec
from flow_sdk.stream_inbox._locks import any_keyed_lock_held, keyed_lock_held, keyed_loop_lock, new_registry
from flow_sdk.transcript_analyzer.worker_status import (
    USER_INPUT_TOOLS,
    StatusDetail,
    WorkerStatus,
    is_running,
    is_turn_over,
    running_background_tasks,
    wakes_the_agent,
)
from flow_sdk.transcript_analyzer.worker_status import is_terminal as is_worker_terminal
from flow_sdk.utils.loop_locks import SharedReads
from flow_sdk.utils.process_tree import CAN_KILLPG

if TYPE_CHECKING:
    from starlette.responses import JSONResponse

    from flow_sdk.builtin.agentic_process.cli_drivers.auth_probe import WorkerAuthResult
    from flow_sdk.builtin.agentic_process.prompt_queue import PromptQueue
    from flow_sdk.builtin.hooks.process_manager import ProcessHooksManager
    from flow_sdk.builtin.shell import Shell
    from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData
    from flow_sdk.fs_store.fs_record import FSRecord
    from flow_sdk.responses.response import ApiResponse
    from flow_sdk.schema.data_spec.icon_draft_spec import IconDraftsSpec
    from flow_sdk.schema.data_spec.returned_value_spec import PromptResult
    from flow_sdk.transcript_analyzer import AgentTranscriptFile
    from flow_sdk.transcript_analyzer.counters import FocusedAsset
    from flow_sdk.transcript_analyzer.entries import UserMessageEntry
    from flow_sdk.transcript_streamer.streamer import TranscriptStreamer

logger = logging.getLogger(__name__)


async def _owner_name(owner: str) -> str:
    """What a person calls a tab's owner (a channel, a session); its type when it cannot be read."""
    from flow_sdk.db.db_entity import DBEntity  # noqa: PLC0415

    try:
        row = await DBEntity.get_by_typeid(owner)
    except Exception:  # noqa: BLE001 -- a name is a nicety; the tab is still another's
        row = None
    return str(getattr(row, "name", "") or owner.partition("-")[0].replace("_", " "))



# Detached background tasks that must outlive the request that spawned them
# (e.g. ``self-restart``, which kills the very worker — and therefore the CLI
# child process — that issued the request). ``asyncio`` only holds a weak
# reference to running tasks, so without a strong ref here they could be
# garbage-collected mid-flight. Tasks remove themselves on completion.
_DETACHED_TASKS: set["asyncio.Task"] = set()

_TRANSCRIPT_READS = SharedReads()

#: Why a trigger's prompt did not reach its session: a worker runs it with no terminal attached.
DETACHED_REASON = "The session was still running in the background"

# Grace period before a detached self-restart tears down the worker, giving the
# HTTP response time to flush back to the (about-to-die) caller.
_SELF_RESTART_GRACE_S = 0.5

#: ``switch-mode`` 409 message when background work still runs in the PTY. The
#: frontend matches it to wait for the work instead of reporting a failure.
BACKGROUND_TASKS_RUNNING = "background tasks are running"
# A recovery that found the session moved to the chat transport while it was deciding.
NOT_ON_PTY_TRANSPORT = "the session is not on a PTY"

#: Chunk size for scanning a transcript forward for a pending question's answer.
_PENDING_INPUT_CHUNK_BYTES = 256 * 1024


def _transcript_has_after(path, needle: bytes, offset: int) -> bool:
    """A ``tool_result`` line carrying ``needle`` occurs at or after byte ``offset``.

    Only an answer counts: Claude Code also repeats a call's ``tool_use_id`` on bookkeeping lines
    (``data-flow-records``) written while the question is still open.
    """
    try:
        with path.open("rb") as fh:
            fh.seek(max(0, offset))
            carry = b""
            while chunk := fh.read(_PENDING_INPUT_CHUNK_BYTES):
                lines = (carry + chunk).split(b"\n")
                carry = lines.pop()  # a partial last line waits for the next chunk
                if any(needle in line and b'"tool_result"' in line for line in lines):
                    return True
            return needle in carry and b'"tool_result"' in carry
    except OSError:
        pass
    return False


# Text a FlowData derives from its value, dropped from ``get-history``: the client rebuilds a
# frame from flow_value/attributes/index/created_time/process_entry and never reads these, yet
# they were half of a 10.8 MB history (perf hunt 2026-11-07).
_DERIVED_TEXT = {"to_xml", "content", "start_tag_xml", "end_tag_xml"}

#: ``context_data`` key: the question the worker is blocked on, as its
#: ``PreToolUse`` hook reported it. Claude may keep a pending ``AskUserQuestion``
#: out of its transcript until it is answered, so the transcript alone cannot
#: say a question is waiting. Cleared by the next prompt; ignored once the
#: transcript carries the call's result.
PENDING_USER_INPUT_KEY = "pending_user_input"
#: The background work a worker's last ``Stop`` hook said is still running.
BACKGROUND_TASKS_KEY = "background_tasks"
_LAUNCH_WATCHES: set = set()  # keeps watcher tasks alive
_ANNOUNCEMENT_BYTES = 4096  # an announcement split over two chunks of terminal output is still read whole
# Gap ``submit`` leaves between staged input and Enter for TUIs that don't submit on paste
# (claude/codex/copilot). A vendor that submits on paste gets no gap.
_PTY_SUBMIT_SETTLE_S = 0.4

# Classification threshold (nothing waits on this): a worker that exits less
# than this many seconds after its launch never really started — its exit is
# recorded as ``start_failure`` (status FAILED) instead of a normal STOPPED.
# A latched process is excluded from auto-recovery relaunch until the user
# explicitly retries. A worker that outlives the window and then dies is a
# normal stop and stays recoverable (e.g. crash-healing after a backend
# restart).
INSTANT_EXIT_WINDOW_SECONDS = 5.0

# The exact ``start_failure`` message latched when the @local compute_node
# singleton is missing at launch. Single source of truth: it is both RAISED at
# the launch site and SUBSTRING-MATCHED by ``_latched_failure_recovered`` to
# decide a refresh can self-heal. Keep them sharing this constant — a reword
# would otherwise silently break recovery.
LOCAL_COMPUTE_NODE_MISSING_FAILURE = "Compute node not found for local shell session (@local)"


@lru_cache(maxsize=1)
def live_stream_noise_kinds() -> frozenset:
    """Transcript kinds that are session bookkeeping, not conversation.

    Shared by the two live-streaming paths — the ``prompt`` response stream and
    the ``observe-turn`` stream — so a row can never be noise on one and content
    on the other. Cached rather than a module constant because ``EntryKind`` is
    imported lazily here, as everywhere else in this module.
    """
    from flow_sdk.transcript_analyzer.entry import EntryKind

    return frozenset(
        {
            EntryKind.META,
            EntryKind.SYSTEM,
            EntryKind.SUMMARY,
            EntryKind.TOKEN_USAGE,
        }
    )


def _iter_touched_paths(entries: "Iterable") -> "Iterator[str]":
    """Paths of files a turn wrote/edited, from its transcript entries.

    The single place the "a file's content changed" entry-set is encoded; the
    turn-end reindex collector consumes it. Reads/plan entries are excluded."""
    from flow_sdk.transcript_analyzer.entries.file_edit import FileEditEntry  # noqa: PLC0415
    from flow_sdk.transcript_analyzer.entries.file_write import FileWriteEntry  # noqa: PLC0415

    for e in entries:
        if isinstance(e, (FileWriteEntry, FileEditEntry)):
            p = getattr(e, "path", None)
            if p:
                yield p


def _ran_shell_command(entries: "Iterable") -> bool:
    """Whether a turn ran a shell command — the only way it removes a file unseen
    (``rm``, ``mv``, ``git checkout``); Write/Edit entries name their paths."""
    from flow_sdk.transcript_analyzer.entries.shell_command import ShellCommandEntry  # noqa: PLC0415

    return any(isinstance(e, ShellCommandEntry) for e in entries)


def _shell_compute_is_local(shell: "Shell") -> bool:
    from flow_sdk.config import ComputeProviderType  # noqa: PLC0415

    node = getattr(shell, "compute_node", None)
    provider = getattr(node, "node_provider_type", None)
    return str(provider or "") in {
        ComputeProviderType.LOCAL.value,
        ComputeProviderType.LOCAL_MACHINE.value,
    }


class TranscriptSubpath(StrEnum):
    PLAN = "plan"
    PROMPT = "prompt"
    PROMPTS = "prompts"
    FULL = "full"


# ── prompt-action transient state (per-process locks + live workers) ─────────
# Keyed by agentic_process.id. Lost on hub restart — acceptable, callers retry.
# A headless turn first owns an admission token, then atomically hands that slot
# to its worker.  Keeping setup in the same process-global registry projection is
# important: transcript watchers hydrate a different AgenticProcess object than
# the request object, so an object-local flag cannot serialize those callers.
# Weak-valued (``stream_inbox/_locks``): a process's lock exists only while a
# turn holds or awaits it. A strong ``defaultdict(asyncio.Lock)`` here kept one
# lock per process id ever SERIALIZED — the ``busy`` read minted on lookup — for
# the backend's life, and ``any_prompt_in_flight`` scanned all of them.
_PROMPT_LOCKS = new_registry()
_PROMPT_ADMISSIONS: dict[str, object] = {}
_PROMPT_WORKERS: dict[str, Any] = {}
_PROMPT_TASKS: dict[str, asyncio.Task] = {}
# The transcript's byte size when a PTY prompt was taken — ``stream_transcript``
# counts only user turns written from there on as the NEW turn. Keyed by process
# id (process-global for the same reason as above).
_TRANSCRIPT_SIZE_AT_PROMPT: dict[str, int] = {}


def _sse_response(handler: "StreamingResponseHandler") -> Any:
    """The event-stream response of ONE turn's listener.

    For a turn delivered to a worker that is already running. A client that goes away
    only stops listening: the worker and its transcript are not this response's to
    wait for (the first turn's response has a grace for that — see ``_http_prompt``).
    """
    from starlette.responses import StreamingResponse  # local import — starlette is an app-layer dep

    async def _body():
        async for xml_chunk in handler:
            yield xml_chunk

    return StreamingResponse(
        _body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


def register_prompt_task(
    process_id: str, task: asyncio.Task, on_done: "Callable[[], Awaitable[Any]] | None" = None
) -> None:
    """Retain the turn until its final writes finish, so exit can join it.

    ``on_done`` runs once the task no longer counts as active. The turn's own terminal
    broadcast (``end_headless_turn``) is sent from INSIDE the task, where ``is_turn_busy``
    still counts it — so it said busy, and without a later broadcast the chat kept
    showing "Working" after a turn that ended on a tool call.
    """
    _PROMPT_TASKS[process_id] = task

    def finished(done: asyncio.Task) -> None:
        if _PROMPT_TASKS.get(process_id) is done:
            _PROMPT_TASKS.pop(process_id)
        if on_done is not None:
            _follow_up(done, on_done)

    task.add_done_callback(finished)


def _follow_up(done: asyncio.Task, on_done: "Callable[[], Awaitable[Any]]") -> None:
    """Run ``on_done`` on its own once *done* is over."""
    follow_up = done.get_loop().create_task(on_done())
    _DETACHED_TASKS.add(follow_up)
    follow_up.add_done_callback(_DETACHED_TASKS.discard)


def prompt_worker_parked(process_id: str) -> bool:
    """True while a print-mode worker is alive but idle between turns (see ``worker_turns``).

    It stays registered — exit and cancel still find it — but it is waiting on background
    work or the session's title, not running a turn, so it must not read as one: ``busy`` is
    false and a new message goes to this same process.
    """
    return bool(getattr(_PROMPT_WORKERS.get(process_id), "parked", False))


def prompt_worker_has_background_work(process_id: str) -> bool:
    """Parked on work the agent started, which ends with the process. A worker that only waits for the
    session's title has none."""
    return prompt_worker_parked(process_id) and not getattr(
        _PROMPT_WORKERS.get(process_id), "parked_for_title", False
    )


def prompt_worker_between_turns(process_id: str) -> bool:
    """The worker's turn has ended, whether its process is parked, exiting or already gone."""
    turns = worker_turns_for(process_id)
    return prompt_worker_parked(process_id) or (turns is not None and turns.between_turns)


def prompt_worker_finishing(process_id: str) -> bool:
    """The turn has ended and the process holds no work: it waits for the title, or is on its way out."""
    return prompt_worker_between_turns(process_id) and not prompt_worker_has_background_work(process_id)


def prompt_task_active(process_id: str) -> bool:
    """A headless turn's task is still running its tail (slot release, turn-end bookkeeping)."""
    task = _PROMPT_TASKS.get(process_id)
    return task is not None and not task.done() and not prompt_worker_between_turns(process_id)


async def selected_worker_type() -> "str | None":
    """The worker a new process gets when none is named: the harness selected in settings.

    ``None`` leaves the choice to ``get_driver`` — when ``FLOWPAD_DEFAULT_WORKER`` is set (the explicit
    env hook wins) or nothing is selected (its default, ``claude``). Resolved once, at process creation.
    """
    import os  # noqa: PLC0415

    if os.environ.get("FLOWPAD_DEFAULT_WORKER"):
        return None
    try:
        from flow_sdk.core.capabilities.registry import resolve_default_worker_type  # noqa: PLC0415

        return await resolve_default_worker_type()
    except Exception:  # noqa: BLE001 — no selection is an answer: the driver default applies
        return None


def prompt_lock_locked(process_id: str) -> bool:
    """True when a prompt turn holds the per-process lock.

    The runtime source of truth for "a headless / chat-over-PTY turn is in
    flight". Exposed as a module function so ``status_predicates.is_turn_busy``
    can consult it without importing this module at load time (which would
    cycle — ``agentic_process`` imports ``status_predicates``).
    """
    return keyed_lock_held(_PROMPT_LOCKS, str(process_id))


def prompt_worker_active(process_id: str) -> bool:
    """True while a print-mode turn owns admission or has a live worker.

    Unlike ``_turn_in_flight``, this registry is process-global: transcript
    watchers often hydrate a different AgenticProcess object than the action
    instance that launched the turn. Admission covers accepted setup before the
    worker exists; worker registration then keeps every serializer's ``busy``
    projection true until the driver has emitted its final FlowData.
    """
    return process_id in _PROMPT_ADMISSIONS or (
        process_id in _PROMPT_WORKERS and not prompt_worker_between_turns(process_id)
    )


def any_prompt_in_flight() -> bool:
    """True while ANY process has a headless / chat-over-PTY turn in flight.

    The instance-wide form of ``prompt_lock_locked`` + ``prompt_worker_active``,
    for the one caller that asks about the machine rather than a process: the
    keep-alive loop, which must hold a sandbox awake while an agent works in it
    unattended. A native-xterm turn is not seen here -- it holds no lock -- but a
    person is typing into it, and that is reported as user activity instead.
    A worker that only waits for its session's title does no work to stay awake for.
    """
    working = any(not prompt_worker_finishing(process_id) for process_id in _PROMPT_WORKERS)
    return bool(_PROMPT_ADMISSIONS) or working or any_keyed_lock_held(_PROMPT_LOCKS)


def try_admit_prompt(process_id: str) -> object | None:
    """Atomically claim the one headless-turn slot for ``process_id``.

    This function deliberately contains no await: within the asyncio event-loop
    thread the check-and-insert is one indivisible admission decision.  The
    opaque token makes release owner-safe when an older setup unwinds after a
    newer admission has already been installed.
    """
    if process_id in _PROMPT_ADMISSIONS or process_id in _PROMPT_WORKERS or prompt_lock_locked(process_id):
        return None
    token = object()
    _PROMPT_ADMISSIONS[process_id] = token
    return token


def release_prompt_admission(process_id: str, token: object) -> bool:
    """Release only the admission owned by ``token``."""
    if _PROMPT_ADMISSIONS.get(process_id) is not token:
        return False
    del _PROMPT_ADMISSIONS[process_id]
    return True


def register_prompt_worker(process_id: str, worker: Any) -> None:
    """Hand the process slot from setup to ``worker`` without overwriting.

    Drivers are allowed to call this without an admission when invoked directly
    by narrow tests, but an existing *different* worker is never replaceable.
    """
    current = _PROMPT_WORKERS.get(process_id)
    if current is not None and current is not worker:
        raise RuntimeError(f"prompt worker already registered for process {process_id}")
    if current is None:
        turn_cut.note_turn(process_id)
    _PROMPT_WORKERS[process_id] = worker
    _PROMPT_ADMISSIONS.pop(process_id, None)


#: The poller of the terminal turn a prompt stream waits on, by process id; open until the turn ends.
_PTY_PROMPT_TURNS: dict[str, asyncio.Task] = {}


async def _end_pty_prompt_turn(process_id: str) -> bool:
    """Its worker is gone: close the turn's stream and release its prompt lock, which would read as a turn
    in flight. True when there was one; ending it may have moved the saved status."""
    if (task := _PTY_PROMPT_TURNS.get(process_id)) is None:
        return False
    task.cancel()
    await asyncio.wait([task])
    return True


def stop_prompt_workers() -> int:
    """Shutdown: end every headless worker's session now (TERM). Its turn runner then writes the turn
    down as interrupted, and the prompt stream it fed closes — so a server stop does not wait for a
    turn to finish. A terminal turn's poller is cancelled, which closes its stream; the boot reconcile
    writes that turn down. Signals and thread-safe scheduling only: safe from a signal handler."""
    for task in list(_PTY_PROMPT_TURNS.values()):
        task.get_loop().call_soon_threadsafe(task.cancel)
    stopped = 0
    for process_id in list(_PROMPT_WORKERS):
        if (pid := prompt_worker_pid(process_id)) is not None:
            try:
                if CAN_KILLPG:
                    os.killpg(pid, signal.SIGTERM)  # pgid == pid: workers start in their own session
                else:
                    os.kill(pid, signal.SIGTERM)  # Windows: no process groups; this ends the worker
                stopped += 1
            except OSError:
                pass
    return stopped


def prompt_worker_pid(process_id: str) -> int | None:
    """The OS pid of ``process_id``'s running headless worker, or ``None`` when there is none.

    Stream workers keep their CLI subprocess on ``_proc`` (claude, and every ``jsonl_tee_worker``
    harness). A caller that wants to know whether the agent's COMMANDS are doing anything looks at
    that pid's children; the registry itself stays the one place a live worker is found.
    """
    proc = getattr(_PROMPT_WORKERS.get(process_id), "_proc", None)
    if proc is None or getattr(proc, "returncode", 0) is not None:
        return None
    return getattr(proc, "pid", None)


def unregister_prompt_worker(process_id: str, worker: Any) -> bool:
    """Remove ``worker`` only when it still owns ``process_id``'s slot."""
    if _PROMPT_WORKERS.get(process_id) is not worker:
        return False
    del _PROMPT_WORKERS[process_id]
    return True


# Accepted per-turn ``permission_mode`` overrides (e.g. chat plan mode). Mirrors
# the values ``ClaudeAgentOptions`` knows how to translate to a CLI flag; gates
# client input so an arbitrary string can't reach the spawn args.
_VALID_PERMISSION_MODES = frozenset({"plan", "default", "acceptEdits", "bypassPermissions", "askUser"})

# Per-process serialization for the ``open``/``start`` lifecycle so two
# concurrent refresh-driven calls can't both run recovery on the same process.
# Weak-valued, like ``_PROMPT_LOCKS``.
_OPEN_LOCKS = new_registry()
#: Sessions whose worker is ended now because nobody uses them (``rest``).
_GOING_TO_REST: set[str] = set()

#: Every field ``_perform_open`` mints during a launch. ``start_pty`` runs the
#: launch on a DB-fresh copy (so two concurrent opens can't double-spawn), then
#: copies exactly these back onto the caller's object — the launch's OUTPUTS,
#: the mirror of the ``session_id_override``/``terminal_theme`` inputs copied in.
#: Explicit rather than a whole-entity refresh: a blanket copy would also
#: clobber caller-side edits that were never part of the launch.
#:
#: MUST list every ``self.<field> =`` assignment in ``_perform_open``. Omitting
#: one silently recreates the staleness bug this exists to fix — the restart
#: triplet below was missed on the first pass, and since ``save()`` recomputes
#: ``restart_required`` from ``last_started_hash``, a caller saving its own
#: object after a relaunch would have flipped a correctly-launched process back
#: to "restart needed". ``tests/unit/test_launch_output_fields.py`` pins this
#: list to the source so it cannot drift again.
_LAUNCH_OUTPUT_FIELDS: tuple[str, ...] = (
    "session_id",
    "shell_id",
    "sidecar_shell_id",
    "status",
    "visible",
    "pty_mode",
    "start_failure",
    "launch_failure",
    "last_started_snapshot",
    "last_started_hash",
    "restart_required",
    "restart_changes",
    # Minted by helpers ``_perform_open`` DELEGATES to, not by its own body:
    # ``_record_worker_started_at`` (context_data) and ``_adopt_shell_tab_order``
    # (tab_order). A delegated write is exactly as invisible to the caller as an
    # inline one — the guard follows private helpers for this reason.
    "context_data",
    "tab_order",
    # What the launch resolved to spend: the endpoint and the model slug it stamped.
    "resolved_llm_endpoint_typeid",
    "resolved_model_slug",
)

# Per-process serialization for prompt-queue drains so two ready edges can't
# pop+inject the same head twice. Weak-valued, like ``_PROMPT_LOCKS``.
_QUEUE_LOCKS = new_registry()

#: Broadcast dedup key — private, reached only via ``AgenticProcess._last_broadcast_key``, so its shape can change freely.
_BroadcastKey = NamedTuple(
    "_BroadcastKey",
    [("status", str), ("busy", bool), ("worker_status", str | None)],
)

# Last key broadcast per AP id — module-level because every streamer event hydrates a FRESH AP, killing instance state.
_LAST_BROADCAST_KEYS: dict[str, _BroadcastKey] = {}
# How far the turn-end reindex has already scanned, per AP id — module-level for
# the same reason, and it has to be: the value's whole job is to survive from one
# streamer event to the next. As an instance attribute it always read back 0, so
# every turn end rescanned the WHOLE session (prod 2026-09-20: 50,557 entries,
# 511 paths re-indexed per turn, 9.6s).
_REINDEX_WATERMARKS: dict[str, int] = {}
# Whether the tail last read by ``_collect_touched_from_transcript_tail`` ran a
# shell command — module-level for the same reason as the watermarks.
_TAIL_RAN_SHELL: dict[str, bool] = {}

# The debounce's own state, keyed by AP id, and module-level for exactly the
# reason above: ``transcript_subscriber._route_to_ap`` resolves the AP per
# streamer event through ``local_rows`` -> ``get_all``, and there is no
# identity map, so each event arrives on a DIFFERENT instance. Held on ``self``
# these read back empty every time, which gave every event its own buffer and
# its own timer — N writes in a burst became N flushes, each re-parsing the
# transcript, and the "one broadcast per quiescent window" contract never held.
# Cleared alongside ``_LAST_BROADCAST_KEYS`` when the process goes away.
_PENDING_ENTRIES: dict[str, list] = {}
_DEBOUNCE_TASKS: dict[str, asyncio.Task] = {}
# When each process's transcript was last looked at (a flush), from server start on: a prompt
# written after it belongs to a turn nobody has been told about yet; an older one is history.
_SERVER_STARTED_AT = datetime.now(timezone.utc)
_LAST_TRANSCRIPT_LOOK: dict[str, datetime] = {}


def works_on_transcript(process_id: str) -> bool:
    """True while the process holds transcript entries it has not been through yet."""
    task = _DEBOUNCE_TASKS.get(process_id)
    return bool(_PENDING_ENTRIES.get(process_id)) or (task is not None and not task.done())


def _release_process_transcript_state(process: "AgenticProcess") -> None:
    """Free ALL per-process transcript state when the process goes away.

    Every dict here outlives the instances that wrote it by design — the
    streamer hydrates a fresh AP per event — so nothing else frees them:
    without this they leak for the life of the server, and a recycled id would
    inherit a dead process's buffer, dedup key and reindex watermark.

    One function rather than a release per dict, so adding another kind of
    per-process state cannot half-land: the callers say "release this
    process", not "release these four things". ``_REINDEX_WATERMARKS`` arrived
    from a separate branch and joined here for exactly that reason — a
    re-opened process must also rescan from 0, since its transcript is a new
    file. The ``recovered`` flag (``pty_recovery``) rides along for the same
    reason: it describes the respawned worker, and goes with it.

    Three exits reach here: ``close()``, ``delete()``, and a worker that ends
    on its own (``_on_pty_exit`` / the headless arm of ``exit()``), the last
    through :func:`_release_after_armed_flush`, which lets an armed flush
    finish first. The flush itself releases when it finds the row terminal.
    """
    from flow_sdk.secrets.access import session_ended
    from flow_sdk.server.pty_recovery import forget_recovered

    key = str(process.id)
    process._last_broadcast_key = None  # setter drops the row
    _PENDING_ENTRIES.pop(key, None)
    _LAST_TRANSCRIPT_LOOK.pop(key, None)
    _REINDEX_WATERMARKS.pop(key, None)
    _TAIL_RAN_SHELL.pop(key, None)
    _TRANSCRIPT_SIZE_AT_PROMPT.pop(key, None)
    forget_recovered(key)
    forget_subagents(key)
    turn_cut.forget(key)
    permission_wait.forget(key)
    session_ended(key)  # it waits for no vault any more
    task = _DEBOUNCE_TASKS.pop(key, None)
    # A flush that releases its own process must not cancel itself.
    if task is not None and not task.done() and task is not asyncio.current_task():
        # The flush re-reads the row and bails when it is gone, but an armed
        # timer on a dead process is pure latency on shutdown.
        task.cancel()


def _release_after_armed_flush(process: "AgenticProcess") -> None:
    """Release on a self-exit without losing the flush that is already armed.

    The worker's last lines can carry its session name, and only the flush
    applies it. ``close()`` / ``delete()`` cancel that flush; a worker that quit
    on its own must not, so the release waits for it. A flush that had already
    read the row as RUNNING finishes down its normal path and writes its key
    after the exit handler has passed — hence the done-callback rather than
    leaving the release to the flush's own terminal branch.
    """
    key = str(process.id)
    task = _DEBOUNCE_TASKS.get(key)
    if task is None or task.done():
        _release_process_transcript_state(process)
        return

    def _done(finished: asyncio.Task) -> None:
        if _DEBOUNCE_TASKS.get(key) is finished:  # a newer flush releases itself
            _release_process_transcript_state(process)

    # The callback touches module dicts only; an empty context keeps it from
    # pinning the request this may run inside (the headless ``exit()`` arm).
    task.add_done_callback(_done, context=contextvars.Context())


#: Where a process remembers the terminal it opened for the user, so
#: `flow terminal open` is idempotent (a re-show, not a second terminal) and
#: `flow terminal run` needs no --shell. Deliberately NOT the Shell's
#: ``agentic_process_id``: that marks the process's OWN transport shell and is
#: driven by the worker lifecycle, which would tear the user's terminal down
#: with it on every restart.
TERMINAL_SHELL_KEY = "terminal_shell_id"


async def _read_json_body() -> dict | ApiFailResponse:
    """The request body through THIS module's ``get_current_request_info`` (the
    seam its tests patch); the reading itself is the shared one."""
    from flow_sdk.request_context.json_body import read_json_body  # noqa: PLC0415

    return await read_json_body(get_current_request_info())


async def _index_additional_dir(
    path: str,
    *,
    read_only: bool = False,
    strict: bool = False,
    project_id: str | None = None,
    own: bool = False,
    prune: bool = False,
) -> bool:
    """Run a one-shot indexer scan over ``path`` so its skills/agents become
    discoverable via ``Entity.assets_by_path``. Answers whether the scan ran clean.

    ``prune=True`` also removes the records under ``path`` whose own file is gone — a folder
    indexed again after its files changed (a dependency whose checkout moved).

    ``own=True`` (with ``project_id``): ``path`` is that project's OWN folder — a checkout a launch or a
    share made — so what it holds is project content (``scope="project"``). The default is a directory
    someone added beside their work: the user's. Indexed as the user's, a project's credentials are in
    neither scope: its setup asks for nothing and its processes are handed nothing.

    ``strict`` is reserved for declarative installation: a failed scan must be
    observable there, because reporting a content project as installed without
    its Journey/Helpdesk/Skill is a false success. Interactive best-effort
    callers retain the historical non-raising behavior.

    Best-effort and silent: if the path doesn't exist or the indexer raises,
    we log and continue — adding the dir to ``additional_dirs`` already
    succeeded.

    ``read_only=True`` for a directory we do not own — a checkout cloned from
    someone else's repo. Identity backends normally COMMIT the id they mint
    back into the source (markdown gets a ``flowpad:capsule`` comment appended,
    for instance), which dirties every indexed file; the next ``git pull`` then
    fails with "local changes would be overwritten". ``FSRef.read_only``
    propagates to children, so setting it on the root suppresses that write for
    the whole tree and ``mint_id`` falls back to its deterministic key.
    """
    try:
        from pathlib import Path as _Path

        from flow_sdk.fs_store.fs_ref import FSRef
        from flow_sdk.fs_store.indexer import IndexerOptions, get_shared_indexer
        from flow_sdk.fs_store.record_types import RecordType

        p = _Path(path)
        if not p.is_dir():
            if strict:
                raise FileNotFoundError(f"Context directory is not available: {path}")
            return False
        # ``project_id`` names who owns what the walk finds; ``None`` keeps the request-scoped
        # rule (``index_function._walk_requested_by_project``).
        scope = "project" if own and project_id else "user"
        new_root = FSRef(p, record_type=RecordType.CWD_ROOT, scope=scope, read_only=read_only, project_id=project_id)
        # include_temp=True so /tmp / /var/folders paths aren't filtered out —
        # the user explicitly added this dir, so honor it regardless of location.
        # A scoped dependency may itself be an asset folder. Scope walkers
        # discover children under mounts, so also seed that asset explicitly.
        from flow_sdk.fs_store.schema_registry import SchemaRegistry

        roots = [new_root]
        root_type = SchemaRegistry.type_for(p, placed_only=True)
        info = SchemaRegistry.get(root_type) if root_type else None
        if info is not None and not info.keyed_by_ref and info.claims(p) is None:
            roots.append(
                FSRef(p, record_type=RecordType(root_type), parent=new_root, layout=info.layout_of(p, verify=True))
            )
        from flow_sdk.fs_store.indexer import OrphanAction  # noqa: PLC0415

        pruning = {"orphan_action": OrphanAction.DELETE, "orphan_roots": (str(p),)} if prune else {}
        result = await get_shared_indexer().index(
            IndexerOptions(roots=tuple(roots), verbose=False, include_temp=True, **pruning)
        )
        if strict and result.total_errors:
            raise RuntimeError(f"Context indexing reported {result.total_errors} error(s)")
        return not result.total_errors
    except Exception:
        logger.exception("add_dir: indexing failed for %s", path)
        if strict:
            raise
        return False


async def _index_session_on_close(session_id: str, display_name: str | None = None) -> None:
    """Index the ClaudeSessionRecord after an AgenticProcess closes (fire-and-forget).

    display_name: Current tab display name (sourced from the AgenticProcess
                  entity at close time). Used as the FTS title / entity name
                  when the JSONL has no user-set custom-title.
    """
    try:
        record = get_claude_session(session_id)
        if record:
            if display_name:
                inst = object.__getattribute__(record, "__dict__")
                if not inst.get("custom_title"):
                    # Base search_title reads record.name → FTS title becomes
                    # the truncated display_name.
                    record.name = display_name[:120]
            await record.sync_to_db()
            logger.debug("[AgenticProcess] indexed session %s on close", session_id)
    except Exception:
        logger.debug("[AgenticProcess] failed to index session %s on close", session_id, exc_info=True)


async def build_run_result(proc: "AgenticProcess") -> "PromptResult":
    """The process's last turn as an answer, read after ``wait()`` settles.

    ``executor`` names the process; the session, the models and the token use
    live on it, not copied onto the answer. An error or interrupted end is a
    ``NOT_YET`` — returned, never raised.
    """
    from flow_sdk.schema.data_spec.returned_value_spec import PromptResult  # noqa: PLC0415

    # The reply of the turn that just ended, off the transcript: the streamer's copy, else a parse in a thread
    # (a headless run has no streamer, and the whole-file parse froze the loop). The session record's
    # ``last_assistant_text`` is never filled on the headless path, so reading it answered "".
    text = ""
    error_reason = ""
    try:
        from flow_sdk.app.actions.execute_prompt import (  # noqa: PLC0415
            _last_turn_assistant_text,
            _last_turn_error_text,
        )
        from flow_sdk.transcript_analyzer.entry import opens_turn  # noqa: PLC0415

        transcript = await proc._caught_up_transcript(whole=False)
        entries = transcript.entries if transcript is not None else []
        if transcript is not None and transcript.before.entries and not any(map(opens_turn, entries)):
            # Taken up in the middle of this turn: what the agent said before that is only in the file.
            entries = (await proc._caught_up_transcript()).entries
        text = _last_turn_assistant_text(entries)
        error_reason = _last_turn_error_text(entries)
    except Exception:  # noqa: BLE001 — the reply is a courtesy; the verdict does not depend on it
        logger.debug("could not read the agent's reply", exc_info=True)

    status_enum = proc.fetch_worker_status()
    if status_enum is None:
        status_enum = WorkerStatus.ERROR if ss.family(proc.status) == "error" else WorkerStatus.IDLE
    if is_running(status_enum) and ss.is_interrupted(proc.status):
        status_enum = WorkerStatus.INTERRUPTED  # killed mid-turn: its transcript never says so

    executor = str(proc.typeid)
    if status_enum in (WorkerStatus.ERROR, WorkerStatus.INTERRUPTED):
        # A refused spawn is not a turn that failed: nothing ran, and the latch holds why.
        # ``cli_crashed`` is latched under the same phase for a worker that did start.
        failure = proc.launch_failure or {}
        if failure.get("phase") == "spawn" and failure.get("code") != "cli_crashed":
            return PromptResult.not_yet(
                failure.get("detail") or "The agent could not start.", ran=False, executor=executor
            )
        # "The agent ended error." on its own names no cause — error_reason is the one
        # sentence (a model an endpoint's chain refused, a budget exceeded, an auth
        # failure) that actually explains why, when the transcript carries one.
        detail = f"The agent ended {status_enum.value}."
        if error_reason:
            detail = f"{detail} {error_reason}"
        return PromptResult.not_yet(detail, text=text, executor=executor)
    return PromptResult.satisfied("The agent finished.", text=text, executor=executor)


# ── Display stack (the `flow show` history) ──────────────────────────────────
# The agent's `flow show` targets accumulate on ``context_data["display_stack"]``
# (each entry = a resolve_display_target payload + a server ``shown_at`` ISO
# stamp), newest last. ``last_shown`` stays = the newest TARGET (no shown_at) for
# back-compat readers (standard-mode viewer). Capped; one entry per target — a
# re-shown target moves to the end with a fresh timestamp.
DISPLAY_STACK_CAP = 50


def _append_display_entry(stack: list[dict], payload: dict, shown_at: str) -> list[dict]:
    """Append ``payload`` (stamped ``shown_at``) to ``stack``, dropping any earlier
    show of the same target — so repeats never eat the cap. Capped to the newest N."""
    kept = [e for e in stack if not (isinstance(e, dict) and same_history_target(e, payload))]
    return [*kept, {**payload, "shown_at": shown_at}][-DISPLAY_STACK_CAP:]


def _union_display_stacks(a: list, b: list) -> list[dict]:
    """Superset of two stacks keyed by ``shown_at`` (ISO strings sort
    chronologically), so a stale whole-row save never shrinks the persisted
    history. Newest last, capped."""
    by_key: dict[str, dict] = {}
    for entry in (*(a or []), *(b or [])):
        if isinstance(entry, dict) and entry.get("shown_at"):
            by_key[entry["shown_at"]] = entry
    merged = sorted(by_key.values(), key=lambda e: e.get("shown_at") or "")
    result: list[dict] = []
    for entry in merged:
        result = _append_display_entry(result, entry, entry["shown_at"])
    return result


_RESTART_PREVIEW_CHARS = 120


def _value_preview(value: Any) -> str:
    """A short display string for a restart-diff value — keeps big launch-config
    values (prompts, env) off every save and broadcast."""
    if value is None:
        return "∅"
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= _RESTART_PREVIEW_CHARS else text[:_RESTART_PREVIEW_CHARS] + "…"


def _short_item(value: Any) -> str:
    """One item of a restart diff, short: a path becomes its last segment."""
    if isinstance(value, str):
        tail = value.rstrip("/\\").replace("\\", "/").rsplit("/", 1)[-1]
        return tail if "/" in value or "\\" in value else value
    return _value_preview(value)


def _join_short(items: list[Any], limit: int = 3) -> str:
    names = [_short_item(i) for i in items[:limit]]
    more = len(items) - limit
    return ", ".join(names) + (f" +{more} more" if more > 0 else "")


def _change_summary(loaded: Any, current: Any) -> str:
    """A human sentence for one restart-diff field: what was added, removed or
    changed — not two raw JSON dumps."""
    if isinstance(loaded, list) and isinstance(current, list):
        added = [i for i in current if i not in loaded]
        removed = [i for i in loaded if i not in current]
        parts = []
        if added:
            parts.append(f"added {_join_short(added)}")
        if removed:
            parts.append(f"removed {_join_short(removed)}")
        return "; ".join(parts) or "reordered"
    if isinstance(loaded, dict) and isinstance(current, dict):
        added = [k for k in current if k not in loaded]
        removed = [k for k in loaded if k not in current]
        changed = [k for k in current if k in loaded and current[k] != loaded[k]]
        parts = []
        if added:
            parts.append(f"added {_join_short(added)}")
        if removed:
            parts.append(f"removed {_join_short(removed)}")
        if changed:
            parts.append(f"changed {_join_short(changed)}")
        return "; ".join(parts) or "changed"
    if loaded is None:
        return f"set to {_short_item(current)}"
    if current is None:
        return f"cleared (was {_short_item(loaded)})"
    return f"{_short_item(loaded)} → {_short_item(current)}"


#: A shell command clicked again within this many seconds — or while the first is still being typed —
#: is the same click (a double click on a run link).
_SHELL_COMMAND_REPEAT_S = 1.0
_SHELL_COMMAND_LOCKS = new_registry()
#: Each session's last typed command and its dedup deadline (monotonic); expired entries are dropped on write.
_last_shell_command: dict[str, tuple[str, float]] = {}


def _resolve_transcript(process: Any) -> "tuple[Path | None, Any, Any]":
    """``(path, format, descriptor)`` of a process's transcript as its driver names it now, for a stream that
    follows it. The format picks the right parser of a vendor that has two; the descriptor carries the session id
    a PTY worker may mint after Flowpad's own launch id, and ``derived``. The path may not exist yet."""
    try:
        desc = process.driver.transcript_descriptor(process)
    except Exception:
        desc = None
    if desc is not None:
        return desc.path, desc.format, desc
    try:
        return process.driver.transcript_path(process), None, None
    except Exception:
        return None, None, None


class AgenticProcess(Entity):
    _api_visible = True
    type: str = APIField(default="agentic_process")
    #: What the session is about is context too: the target can list its sessions.
    context_fields: ClassVar[dict[str, str]] = {"target_typeid_str": "target"}

    instruction_content: str | None = APIField(default=None)
    #: The AgentDeployment this run came from, when it was launched through one.
    #: Provenance, NOT launch config — deliberately absent from
    #: ``_generic_restart_snapshot_payload`` so it can never move the restart hash.
    deployment_id: str | None = APIField(default=None)
    asset_ref: str | None = APIField(default=None, sharing=Sharing.PRIVATE)
    context_data: dict[str, Any] = APIField(default_factory=dict)
    cli_config: dict[str, Any] = APIField(default_factory=dict)
    workdir: str | None = APIField(default=None)
    #: The browser tab this session works in (a ``BrowserTab`` id); None = none given (``use_tab``).
    browser_tab: str | None = APIField(default=None)
    favorite_index: int | None = APIField(default=None)
    #: The one session status, a dot path (``session_status``). Saved; changed only by a ``StatusEvent``.
    status: str = APIField(default=ss.READY)
    #: The person reviewed the current status: it no longer counts as "needs you". Cleared on every status change.
    dismissed: bool = APIField(default=False)
    #: Shown in the "Needs you" menu: the status waits for its person, it is not dismissed, and the session is
    #: one a person chats with. Stored beside ``status`` by the same writer so the menu is one query.
    needs_you: bool = APIField(default=False)
    #: ``closed`` with its last turn unfinished: an exit, a tab close or a typed quit cut it (``_turn_cut_after``).
    turn_cut: bool = APIField(default=False)
    #: A person's reminder fired: on top of "Needs you" whatever the status, until they dismiss or open the session.
    remind_due: bool = APIField(default=False)
    #: When the person's waiting reminder fires (``Trigger.remind``); None when there is none.
    reminder_at: datetime | None = APIField(default=None)
    #: Where the session stands and what its person could do next (a ``session.recap`` value), while it
    #: needs them. Written and cleared only by ``recap_trigger``.
    recap: dict | None = APIField(default=None)
    #: Who the worker is (``worker_identity``): ``{pid, sid, started_at, of}`` while one runs, written only by
    #: ``worker_identity.record``. Lets a restart or an exit tell a live worker from a dead or reused pid.
    worker_proc: dict | None = APIField(default=None)
    #: A worker still runs this session with no terminal attached (``Shell.detached_workers``): not dead,
    #: so nothing may relaunch beside it. Refreshed by ``is_detached``.
    detached: bool = APIField(default=False)
    #: Its worker was ended because nobody used the session (``idle_rest``); the next open or message starts it again.
    resting: bool = APIField(default=False)
    session_id: str | None = APIField(default=None)
    use_worker_history: bool = APIField(default=False)
    shell_mode: bool = APIField(
        default=False, description="False=direct PTY spawn (default), True=legacy zsh intermediary"
    )
    project_id: str | None = APIField(default=None, sharing=Sharing.PRIVATE)
    collaboration_room_id: str | None = APIField(
        default=None,
        description="CollaborationRoom this process was spawned in, if any",
    )
    hub_route: bool = APIField(
        default=False,
        description="This row is a same-id routing handle for a process that runs on a REMOTE "
        "deployment (adopted from the hub by `adopt_route`); it has no local worker and every "
        "action relays. Distinct from `remote`, which only says a hub counterpart exists.",
    )
    target_typeid_str: str | None = APIField(
        default=None,
        description='VFS path this process is keyed to. Either a serialized TypeId ("type-id") for entity-scoped chats, or "<typeid>/<sub_path>" for surface-scoped chats.',
    )
    context_key: str | None = APIField(
        default=None,
        description="The dock view this chat belongs to (`assistantContextKey` in the UI: the tab, narrowed to "
        "the thing it shows). The Flowpad Assistant keeps one chat per context and finds it by this key.",
    )
    exe_folder: FSRef | None = APIField(
        default=None,
        description="FSRef pointing at `<record_dir>/execution/`.",
    )
    input_folder: FSRef | None = APIField(
        default=None,
        description="FSRef for `<exe_folder>/input/` — instruction / queue inputs.",
    )
    output_folder: FSRef | None = APIField(
        default=None,
        description="FSRef for `<exe_folder>/output/` — artifacts the agent writes back.",
    )
    assets_folder: FSRef | None = APIField(
        default=None,
        description="FSRef for `<exe_folder>/assets/` — materialised embedded sub-agents / skills.",
    )
    total_cost_usd: float | None = APIField(
        default=None,
        description=(
            "USD cost of this process's session transcript so far. Derived "
            "server-side from the on-disk JSONL via "
            "transcript_analyzer.pricing.total_cost_usd; not persisted on the "
            "entity. None when no session_id is known yet."
        ),
    )
    shell_id: str | None = APIField(default=None)
    sidecar_shell_id: str | None = APIField(default=None)
    connection_id: str | None = APIField(
        default=None,
        persist=Persist.FALSE,
        description="WebSocket connection ID of the browser tab that opened this process (runtime field, not persisted)",
    )
    terminal_theme: str | None = APIField(
        default=None,
        persist=Persist.TRUE,
        description=(
            "Palette of the terminal this worker paints into: 'light' | 'dark'. "
            "Sent by the client on open. Workers emit truecolor SGR chosen at "
            "launch from their own theme setting, so the host's xterm palette "
            "cannot recolor them — the theme has to travel with the launch or a "
            "light terminal gets the worker's dark-theme (pale) foregrounds. "
            "Persisted so a server-side recovery relaunch keeps the same palette. "
            "Read at startup by the CLI: toggling mid-session does not recolor a "
            "running worker, only the next launch."
        ),
    )
    last_mode: str | None = APIField(
        default=None,
        sharing=Sharing.PRIVATE,
        description=(
            "Session layout selected at tab creation or by an explicit tab transition. "
            "Per-device UI state. A visit only reads it."
        ),
    )
    visible: bool = APIField(
        default=False,
        description=(
            "Whether this process is shown as a terminal tab. Set on open "
            "(True) / close (False). No longer a membership flag — the strip's "
            "membership is the ``Tab`` entity (docs/tab-management.md)."
        ),
    )
    pty_mode: bool = APIField(
        default=True,
        persist=Persist.TRUE,
        description=(
            "Transport intent for this session and the SOLE routing key. True → "
            "interactive PTY (live xterm terminal). False → headless JSON-stream "
            "(``-p``/stream-json, no PTY, no xterm); the loader skips the PTY "
            "attach so the choice is durable across reload. Every execution router "
            "keys on ``pty_mode``, never on ``visible`` (which is tab chrome only). "
            "``pty_mode`` seeds ``visible`` at launch and the chat⇄terminal toggle "
            "keeps the two in lock-step."
        ),
    )
    # last_active_at moved to base Entity (epoch-ms, tab-management.md Part 3).
    naming_state: SessionNameState | None = APIField(default=None)

    def preserved_fields_on_save(self, current_data: dict) -> tuple[str, ...]:
        """``status`` / ``dismissed`` / ``needs_you`` keep their stored value unless THIS instance moved
        them (``_project_status``): a save holding a copy read before a turn ended cannot write the
        old status back. Only the naming transaction may change an initialized naming state, and
        only a tab transition may change ``last_mode`` — a server save
        holds an instance loaded before the user switched modes (``switch-mode`` →
        ``exit()`` wrote the old mode back). ``last_active_at`` is written only by
        ``activate`` (``stamp_last_active_at``): a turn's own save holds the process
        loaded before the chat was opened, and wiped the stamp, so ``lastChat`` never
        found the chat and every open started a new one."""
        naming = ("name", "naming_state", "auto_rename") if current_data.get("naming_state") is not None else ()
        stamped = ("last_active_at",) if current_data.get("last_active_at") is not None else ()
        written = self.__dict__.pop("_status_written", False)
        projected = () if written or not current_data else _STATUS_FIELDS
        # One writer each: worker_identity, recap_trigger, settle_on (often mid-turn).
        projected = (*projected, "worker_proc", "recap", "context_key") if current_data else projected
        return (*projected, *naming, *stamped, "last_mode")

    # ── Status: one writer ────────────────────────────────────────────────────

    def is_persons_session(self) -> bool:
        """A session someone answers: it has a tab and is not a run, analysis or wizard.
        A background session (no tab, never shown) is nobody's to answer."""
        return bool(self.visible) and self.process_type not in _NOT_A_PERSONS_SESSION

    def _needs_you(self, status: str, dismissed: bool) -> bool:
        # A fired reminder lists it whatever the status — except while a turn runs (its own prompt): it is
        # back with that turn's recap when the turn ends.
        due = self.remind_due and not ss.is_working(status)
        return (due or (not dismissed and ss.needs_you(status))) and self.is_persons_session()

    def _turn_cut_after(self, status: str) -> bool:
        """``turn_cut`` once this session moves to *status*."""
        if status not in (ss.CLOSING, ss.CLOSED):
            return False
        if self.status in (ss.CLOSING, ss.CLOSED):
            return self.turn_cut
        return ss.in_turn(self.status) or ss.is_interrupted(self.status)

    def _project_status(self, status: str, dismissed: bool) -> None:
        """THE place this instance decides its status: the next save writes it (others keep the stored one)."""
        before, needed_you = self.status, self.needs_you
        if dismissed:  # its person dismissed it: the reminder is spent
            self.remind_due = False
        self.turn_cut = self._turn_cut_after(status)
        self.status, self.dismissed = status, dismissed
        self.needs_you = self._needs_you(status, dismissed)
        object.__setattr__(self, "_status_written", True)
        if (status, self.needs_you) != (before, needed_you):
            from flow_sdk.builtin.agentic_process import recap_trigger  # noqa: PLC0415 -- cycle

            toplog.log(
                "needs_you",
                "status process=%s %s->%s needs_you %s->%s dismissed=%s visible=%s type=%s",
                self.id,
                before,
                status,
                needed_you,
                self.needs_you,
                dismissed,
                bool(self.visible),
                self.process_type,
            )

            recap_trigger.note(
                str(self.id), status, self.needs_you, needed_you=needed_you, launch_failure=self.launch_failure
            )

    def apply_status(self, event: StatusEvent, **facts) -> bool:
        """Move ``status`` by *event* on this instance; True when it changed. The caller saves.

        Use ``transition`` when no save follows: it writes the one field and notifies.
        """
        nxt = ss.next_status(self.status, event, pty_mode=bool(self.pty_mode), **facts)
        if nxt == self.status:
            return False
        self._project_status(nxt, False)
        return True

    async def transition(self, event: StatusEvent, *, notify: bool = True, **facts) -> bool:
        """Move the SAVED status by *event*: one-field compare-and-set, then notify. True when it changed.

        The stored row decides, not this copy: a watcher and an action often hold different
        instances of one process, and a whole-row save from either would write a stale status.
        A row not saved yet is moved in memory; its first save carries the status.
        """
        for _attempt in range(3):  # a lost race re-reads and re-decides; never a wait
            current = self.status
            nxt = ss.next_status(current, event, pty_mode=bool(self.pty_mode), **facts)
            if nxt == current:
                return False
            # One write: two transitions that interleave between the status and its
            # ``needs_you`` left a finished session out of the list (done, not needing anyone).
            _row, swapped = await self._db.compare_and_set_data_field(
                self.id,
                self.type,
                "status",
                current,
                nxt,
                also={
                    "dismissed": False,
                    "needs_you": self._needs_you(nxt, False),
                    "turn_cut": self._turn_cut_after(nxt),
                },
            )
            if swapped:
                self._project_status(nxt, False)
                if notify:
                    await self.notify_updated()
                return True
            stored = await type(self).get_by_id(self.id)
            if stored is None:
                return self.apply_status(event, **facts)
            if stored.status == current:
                return False
            self._project_status(stored.status, stored.dismissed)
            self.turn_cut = stored.turn_cut
        return False

    async def follow_worker(self, worker_status: "WorkerStatus | None" = None, *, ended: bool = False) -> bool:
        """Worker status -> status: the ONE place what the worker shows moves the session's status.

        Called where a turn can change: its start, each transcript flush, its end. ``ended`` is the
        runner saying its turn is over — a tail still reading mid-turn then means it was cut short.
        """
        raw = worker_status if worker_status is not None else self.fetch_worker_status()
        # A question outranks every sign of a turn in flight: the prompt that asked it still holds
        # its lock while the worker waits for the answer.
        if raw is WorkerStatus.PENDING_USER:
            return await self.transition(self._asked_event(), notify=False)
        if not ended and is_turn_busy(self, raw):
            return await self.transition(StatusEvent.TURN_STARTED, notify=False)
        # IDLE: a vendor whose record has no "finished" line (Copilot) is back at its prompt. Only a turn
        # known to run ends on it; a resumed session at its prompt reads the same.
        at_prompt = raw is WorkerStatus.IDLE and ss.is_working(self.status)
        if at_prompt or raw in (WorkerStatus.COMPLETE, WorkerStatus.BACKGROUND_WORK):
            return await self.transition(
                StatusEvent.TURN_ENDED,
                notify=False,
                goal_met=self._goal_met(),
                background_work=raw is WorkerStatus.BACKGROUND_WORK,
                fresh_turn=self._turn_ran_unseen(),
            )
        if raw is WorkerStatus.API_TIMEOUT:
            from flow_sdk.builtin.agentic_process.recap_trigger import in_grace  # noqa: PLC0415 -- cycle

            if in_grace(str(self.id)):  # the recap judged this quiet turn still working; its recheck decides
                return False
            return await self.transition(StatusEvent.TURN_FAILED, notify=False, reason="timeout")
        if raw is WorkerStatus.ERROR:
            return await self.transition(
                StatusEvent.TURN_FAILED, notify=False, reason=turn_error_reason(self._worker_status_detail(raw))
            )
        # A turn the runner ended that the tail does not call finished was cut short — also one whose
        # worker died before writing any transcript at all.
        if raw in (WorkerStatus.INTERRUPTED, WorkerStatus.INACTIVE) or ended:
            if turn_cut.worker_gone(self):
                return False  # its exit callback writes the turn down
            cause = turn_cut.cause(self, silent=raw is not WorkerStatus.INTERRUPTED)
            return await self.transition(StatusEvent.TURN_INTERRUPTED, notify=False, cause=cause)
        return False

    def _turn_ran_unseen(self) -> bool:
        """A terminal turn started and ended between two flushes: the status still reads ``ready`` but
        the live worker wrote a finished turn. A tail older than this worker is a previous worker's."""
        from flow_sdk.builtin.agentic_process.status_predicates import _tail_predates_worker  # noqa: PLC0415

        return (
            bool(self.pty_mode)
            and self.status == ss.READY
            and not _tail_predates_worker(self)
            and bool((self.context_data or {}).get(AgenticProcessContextKey.WORKER_STARTED_AT.value))
        )

    def _asked_event(self) -> StatusEvent:
        pending = self.pending_user_input() or {}
        if pending.get("kind") == "permission":
            return StatusEvent.PERMISSION_ASKED
        tool = pending.get("tool_name")
        if tool:  # the hook reported it
            plan = tool == "ExitPlanMode"
        else:  # the driver read it from the transcript
            kind = getattr(self.driver, "pending_user_kind", None)
            path = transcript_cache.transcript_path(self) if kind else None
            plan = bool(path) and transcript_cache.settled_read(path, "asked", lambda: kind(path)) == "plan"
        return StatusEvent.PLAN_PRESENTED if plan else StatusEvent.QUESTION_ASKED

    async def set_dismissed(self, dismissed: bool = True) -> bool:
        """The person reviewed this status (or took that back). True when the flag changed."""
        toplog.log(
            "needs_you",
            "dismiss process=%s dismissed=%s changed=%s status=%s",
            self.id,
            dismissed,
            self.dismissed != dismissed,
            self.status,
        )
        if self.dismissed == dismissed and not (dismissed and self.remind_due):
            return False
        self._project_status(self.status, dismissed)
        await self._db.update_existing_data_fields(
            self.id, self.type, {"dismissed": dismissed, "remind_due": self.remind_due, "needs_you": self.needs_you}
        )
        await self.notify_updated()
        return True

    async def set_remind_due(self, due: bool = True) -> None:
        """A person's reminder fired (``due``): back on "Needs you" whatever the status. Its time is spent."""
        self.remind_due, self.reminder_at = due, None
        self.needs_you = self._needs_you(self.status, self.dismissed)
        await self._db.update_existing_data_fields(
            self.id, self.type, {"remind_due": due, "reminder_at": None, "needs_you": self.needs_you}
        )
        await self.notify_updated()

    async def _set_reminder_at(self, at: datetime | None) -> None:
        self.reminder_at = at
        await self._db.update_existing_data_fields(self.id, self.type, {"reminder_at": at.isoformat() if at else None})
        await self.notify_updated()

    async def session_browser(self, *, ordered: bool = False) -> str:
        """The browser this session works in, by the one rule its launch follows (``browser_choice.decide``); "" when
        it has none — a browser it cannot use is never replaced by another one. ``ordered``: where an order for
        THIS session goes (a tab to open or take) — the selected browser even while browser control is off."""
        from flow_sdk.builtin.agentic_process.browser_choice import resolve_for  # noqa: PLC0415

        return (await resolve_for(self, control=True if ordered else None)).browser

    async def use_tab(self, tab: "str | Any | None" = None, *, new: str | None = None) -> "Any | None":
        """Give this session ``tab`` (a ``BrowserTab`` or its id), a new tab (``new``: its URL, "" = blank), or
        none (``None``). Its browser tools move there on their next call; nothing comes to the front. The old
        tab stays open. Raises ``ValueError`` for a tab that is closed, held by another owner, or in another
        browser than the session's, and for a new tab when the session has no browser."""
        from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415
        from flow_sdk.core import browser_tabs  # noqa: PLC0415

        me = str(self.typeid)
        async with browser_tabs.one_at_a_time(me):  # the row and the tab file always name the same tab
            row = None
            if new is not None:
                if not (browser := await self.session_browser(ordered=True)):
                    raise ValueError("this session has no browser")
                row = await browser_tabs.create(browser, new, owner=me)
            elif tab is not None:
                row = await self._take_tab(tab.id if isinstance(tab, BrowserTab) else str(tab))
            await self._hold(row)
            await self.save()
            return row

    async def refresh_tab(self) -> None:
        """Bring this session's tab up to date with its page, opened again when it was closed
        (``browser_tabs.refresh``, which raises ``RuntimeError`` when it could not). Nothing when it holds none."""
        from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415
        from flow_sdk.core import browser_tabs  # noqa: PLC0415

        async with browser_tabs.one_at_a_time(str(self.typeid)):
            if self.browser_tab and (row := await BrowserTab.get_by_id(self.browser_tab)):
                await browser_tabs.refresh(row)
                await asyncio.to_thread(browser_tabs.hand_to, self, row.target)

    async def _hold(self, row: "Any | None") -> None:
        """The session's tab is ``row`` (None: none) in its row and in its tab file. The tab's browser is its own from
        now on, as a launch would pin it: a later change of the selected one does not move it. The caller saves."""
        from flow_sdk.builtin.agentic_process.browser_choice import keep_choice, own_browser  # noqa: PLC0415
        from flow_sdk.core import browser_tabs  # noqa: PLC0415

        self.browser_tab = row.id if row else None
        if row and own_browser(self) != row.browser:
            keep_choice(self, row.browser, "tab")
        await asyncio.to_thread(browser_tabs.hand_to, self, row.target if row else "")

    async def choose_browser(self, browser: str) -> str:
        """The person's order for this session: a browser's id, in a list or not; ``none`` removes its browser; ""
        gives the choice back to the selected one. The page its tab is on opens again in the new browser; the old tab
        stays open. The worker's browser tools follow at its next launch (``restart_required``). It ends a failure
        reported on that browser. Returns the choice. Raises, with nothing changed, ``ValueError`` for a browser this
        session cannot use and ``RuntimeError`` for one that did not open the page."""
        from flow_sdk.builtin.agentic_process.browser_choice import (  # noqa: PLC0415
            NO_BROWSER,
            keep_choice,
            known_browser,
            launch_for,
        )
        from flow_sdk.builtin.agentic_process.system_prompt import no_browser  # noqa: PLC0415
        from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415
        from flow_sdk.core import agent_browser, browser_drivers, browser_tabs  # noqa: PLC0415

        chosen = await asyncio.to_thread(known_browser, browser, unlisted=True)  # reads this machine's saved names
        removed = chosen == NO_BROWSER
        order = {"browser": chosen, "browser_source": "user"}
        launch = await asyncio.to_thread(launch_for, self.worker_type, order, control=True)
        if chosen and not removed and not launch.browser:
            raise ValueError(no_browser(launch)[0])
        async with browser_tabs.one_at_a_time(str(self.typeid)):
            tab = row = await BrowserTab.get_by_id(self.browser_tab) if self.browser_tab else None
            if tab and tab.target and await asyncio.to_thread(agent_browser.gone, tab.browser, {tab.target}):
                await browser_tabs.terminate(tab)  # closed in the browser itself: no page to open again
                row = None
            elif tab and tab.browser != launch.browser:
                row = await browser_tabs.reopen(tab, launch.browser) if launch.browser else None
            keep_choice(self, chosen, "user")
            if tab or removed:
                await self._hold(row)
            await self.save()
        if chosen and not removed:
            await asyncio.to_thread(browser_drivers.report_error, chosen, "")
        return chosen

    async def _take_tab(self, tab_id: str) -> "Any":
        """The open tab ``tab_id``, claimed for this session (``browser_tabs.claim``). Refused when the session has
        another browser of its own."""
        from flow_sdk.builtin.agentic_process.browser_choice import own_browser  # noqa: PLC0415
        from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415
        from flow_sdk.core import agent_browser, browser_tabs  # noqa: PLC0415

        row = await BrowserTab.get_by_id(tab_id)
        if row is None:
            raise ValueError(f"no browser tab {tab_id}")
        if own_browser(self) and row.browser != await self.session_browser():
            raise ValueError(f"that tab is in {row.browser}, not in this session's browser")
        if await asyncio.to_thread(agent_browser.gone, row.browser, {row.target}):
            raise ValueError("that tab is not open any more")
        return await browser_tabs.claim(tab_id, str(self.typeid))

    async def _take_given_tab(self) -> None:
        """A session created with ``browser_tab=…`` takes that tab on its first save, as ``use_tab`` would."""
        if self.browser_tab and not self.exist_in_db and not self.hub_route:
            await self._hold(await self._take_tab(self.browser_tab))

    @action.post(action_name="use-tab")
    async def _use_tab_action(self) -> ApiSuccessResponse | ApiFailResponse:
        """POST /graph/agentic_process/<id>/use-tab ``{tab?: id, target?: an open tab's id, new?: url}`` — the
        session's browser tab; an empty body takes it away."""
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body

        try:
            if body.get("target"):  # an open tab, maybe held by nobody yet: its row first
                from flow_sdk.core import browser_tabs  # noqa: PLC0415

                row = await self.use_tab(
                    await browser_tabs.row_for(await self.session_browser(ordered=True), str(body["target"]))
                )
            elif "new" in body:
                row = await self.use_tab(new=str(body.get("new") or ""))
            else:
                row = await self.use_tab(body.get("tab") or None)
        except (ValueError, RuntimeError) as exc:
            return ApiFailResponse(message=str(exc))
        return ApiSuccessResponse(data={"browser_tab": row.id if row else None})

    @action.post(action_name="refresh-tab")
    async def _refresh_tab_action(self) -> ApiSuccessResponse | ApiFailResponse:
        """POST /graph/agentic_process/<id>/refresh-tab — :meth:`refresh_tab`: the tab card's Refresh."""
        try:
            await self.refresh_tab()
        except RuntimeError as exc:
            return ApiFailResponse(message=str(exc))
        return ApiSuccessResponse()

    @action.get(action_name="browser-tabs")
    async def _browser_tabs_action(self) -> ApiSuccessResponse:
        """GET /graph/agentic_process/<id>/browser-tabs — the session's browser and its open tabs, each with who
        holds it: what the tab card lists."""
        from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415
        from flow_sdk.core import agent_browser, browser_tabs  # noqa: PLC0415

        browser = await self.session_browser()
        held = {t.target: t for t in await BrowserTab.get_all({"browser": browser}) or [] if t.target}
        me = str(self.typeid)
        mine = {target for target, row in held.items() if row.owner == me}
        for target in await asyncio.to_thread(agent_browser.gone, browser, mine):
            await browser_tabs.let_go(held[target])  # closed in the browser itself
        tabs = []
        for page in await asyncio.to_thread(browser_tabs.tabs_of, browser):
            row = held.get(page["target"])
            tabs.append(
                {
                    **page,
                    "owner": row.owner if row else "",
                    "mine": bool(row and row.owner == me),
                    "owner_name": await _owner_name(row.owner) if row and row.owner and row.owner != me else "",
                }
            )
        return ApiSuccessResponse(data={"browser": browser, "tabs": tabs})

    @action.post(action_name="remind")
    async def _remind_action(self) -> ApiSuccessResponse | ApiFailResponse:
        """POST /graph/agentic_process/<id>/remind ``{at: ISO, prompt?: str}`` — "Remind me": off "Needs you"
        now, back at ``at``, with ``prompt`` sent first. Replaces the reminder already waiting."""
        if self.hub_route:
            return self._remote_refusal("remind")
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        try:
            at = datetime.fromisoformat(str(body.get("at") or ""))
        except ValueError:
            return ApiFailResponse(message="Give the time as ISO: 2026-12-22T09:00.")
        from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

        try:
            rule = await Trigger.remind(self, at, str(body.get("prompt") or ""))
        except ValueError as exc:
            return ApiFailResponse(message=str(exc))
        await self.set_dismissed(True)
        await self._set_reminder_at(at if at.tzinfo else at.astimezone())
        return ApiSuccessResponse(data=_reminder_value(rule))

    @action.get(action_name="reminder")
    async def _reminder_action(self) -> ApiSuccessResponse:
        """GET /graph/agentic_process/<id>/reminder — the person's waiting reminder ``{trigger_id, at, prompt}``, or null."""
        from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

        rule = await Trigger.reminder_of(self)
        return ApiSuccessResponse(data=_reminder_value(rule) if rule else None)

    @action.post(action_name="remind-cancel")
    async def _remind_cancel_action(self) -> ApiSuccessResponse:
        """POST /graph/agentic_process/<id>/remind-cancel — remove the person's waiting reminder."""
        from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

        rule = await Trigger.reminder_of(self)
        if rule is not None:
            await rule.cancel()
        await self._set_reminder_at(None)
        return ApiSuccessResponse(data=None)

    async def on_activated(self) -> None:
        """The person is looking at this session — opened it, or has it on screen when its status
        changes. THE rule for what that takes off "Needs you" is ``session_status.seen_by_looking``."""
        stored = await AgenticProcess.get_by_id(self.id)
        if stored is not None and stored.remind_due:  # the reminder brought them here: it is spent
            await stored.set_remind_due(False)
        if stored is not None and not stored.dismissed and ss.seen_by_looking(stored.status):
            await stored.http_dismiss()

    @action.post(action_name="dismiss")
    async def http_dismiss(self) -> ApiSuccessResponse:
        """The person reviewed this session: it leaves the "Needs you" menu. Its status is unchanged."""
        await self.set_dismissed(True)  # a deployed session's row here too: it is what this menu lists
        if self.hub_route:
            return await self._relay_json("dismiss", body={}, refresh=False)
        return ApiSuccessResponse(data={"status": self.status, "dismissed": self.dismissed})

    auto_rename: bool = APIField(
        default=True,
        description=(
            "Compatibility projection of naming_state: false for user-pinned "
            "or protected unknown names. The shared naming service owns updates."
        ),
    )
    process_type: ProcessKind | None = APIField(
        default=None,
        description=(
            "Discriminator for how this process is used. CHAT = conversational "
            "editor companion; EXECUTION = runs an embedded asset or workflow. "
            "Null for legacy rows pre-dating this field."
        ),
    )
    restart_required: bool = APIField(
        default=False,
        description=(
            "True iff a worker-relevant field changed since the last successful "
            "start_pty() while status==RUNNING. UI surfaces this as a 'Restart' affordance. "
            "Set automatically by the save-hook; can also be set externally via API."
        ),
    )
    restart_changes: list[dict[str, Any]] = APIField(
        default_factory=list,
        description=(
            "The ``restart-info`` diff behind ``restart_required``: one "
            "``{field, loaded, current}`` per changed field, the values as short "
            "previews (start vs now). Empty when no restart is required."
        ),
    )
    start_failure: str | None = APIField(
        default=None,
        description=(
            "Human-readable reason the worker failed to start or terminated "
            "with a crash signal. Non-None LATCHES the "
            "process: auto-recovery sweeps and plain open() calls refuse to "
            "respawn until an explicit user retry (open with retry=true) "
            "clears it. This is what breaks the spawn → instant-death → "
            "auto-reopen loop. Cleared on explicit retry and on any spawn "
            "that survives past the window."
        ),
    )
    launch_failure: dict[str, Any] | None = APIField(default=None)  # typed start_failure; or a waiting prompt
    exit_code: int | None = APIField(
        default=None,
        description=(
            "Terminal exit code. A driverless EXECUTION process (a flow "
            "function subprocess) is stamped by the GraphWorkflowManager; a "
            "worker-driven one is stamped by `_on_pty_exit`. `None` means it "
            "has not exited — not that it exited cleanly."
        ),
    )
    last_started_hash: str | None = APIField(
        default=None,
        description=(
            "MD5 of the worker-relevant config fields captured at the last "
            "successful start_pty(). Compared against the current snapshot on each "
            "save() to detect drift."
        ),
    )
    last_started_snapshot: dict[str, Any] | None = APIField(
        default=None,
        description=(
            "Structured {generic, worker} payload captured at the last "
            "successful start_pty(). Surfaced by the 'Command Status' debug "
            "viewer to show the loaded-vs-current diff. None until first start."
        ),
    )
    additional_dirs: list[str] = APIField(
        default_factory=list, description="Extra directories passed to Claude via --add-dir"
    )
    load_flowpad_assistant: bool | None = APIField(
        default=None,
        description=(
            "Per-process override for mounting the Flowpad Assistant project "
            "(--add-dir → its .claude/skills + agents become discoverable). "
            "None inherits the global ServiceConfig.load_flowpad_assistant. "
            "Resolve via the assistant_enabled property; the driver reads that."
        ),
    )
    assistant_skills: list[str] | None = APIField(
        default=None,
        description="Which of the Flowpad Assistant's skills a mounted assistant carries, by folder "
        "name. None = all of them; a list mounts a view holding only those (assistant_view.py).",
    )
    embedded_subagent_ids: list[str] = APIField(
        default_factory=list, description="Embedded sub-agent names materialized into process instruction assets"
    )
    embedded_asset_refs: list[TypeId] = APIField(
        default_factory=list,
        description=(
            "TypeIds of entities whose files have been materialized into the "
            "process's <record_dir>/assets folder. Claude discovers them via --add-dir."
        ),
    )
    process_persona_path: str | None = APIField(
        default=None,
        description=(
            "Assets-dir-relative path of the materialized sub-agent that IS this "
            "process's persona (e.g. `.claude/agents/vibe.md`); None = no persona."
        ),
    )
    mcp_servers: list[McpSpec] = APIField(
        default_factory=list,
        description=(
            "MCP servers attached to THIS process. Specs, not refs: a spec is "
            "self-contained, so it survives being copied to another machine, "
            "whereas a TypeId points at a config file that only exists here. "
            "Resolved at launch and rendered into whichever channel this "
            "harness accepts (--mcp-config / -c mcp_servers.* / "
            "--additional-mcp-config / the opencode config). Enters the restart "
            "snapshot: MCP is resolved once at worker boot, so attaching to a "
            "live process must flip ``restart_required``."
        ),
    )
    llm_endpoint_typeid: str | None = APIField(
        default=None,
        description=(
            "Hub LLMEndpoint this process spends, overriding the box-wide binding the hub pushed. "
            "None = use the box default, which is what every process did before this field and what "
            "agent deploys still rely on (an agent has no UI to choose). Enters the restart "
            "snapshot: on the PTY path the endpoint is baked into the worker's spawn env, so "
            "changing it on a live process flips ``restart_required``; on the headless path each "
            "turn re-spawns and re-resolves auth, so the next turn simply uses the new endpoint. "
            "Not validated locally -- the hub authorizes every invoke against the endpoint in the "
            "URL, so a stale value earns a 401/403 rather than reaching a budget it may not spend."
        ),
    )
    llm_endpoint_public: bool = APIField(
        default=False,
        description=(
            "``llm_endpoint_typeid`` names a PUBLIC hub endpoint -- spendable by whoever holds its id, "
            "with no hub login. Scoped to THIS process: a run told to spend someone else's public "
            "budget (``flow diagnose <request id>``) must not rebind the box's own default the way "
            "``flow llm user use`` does. Ignored without ``llm_endpoint_typeid``."
        ),
    )
    llm_endpoint_tiers: dict[str, str] = APIField(
        default_factory=dict,
        description=(
            "The sizes (``sm``/``md``/``lg`` -> model) of ``llm_endpoint_typeid``, when the caller knows "
            "them and this box cannot list them -- a signed-out run of a public budget gets them from the "
            "request's brief. Process-scoped like ``llm_endpoint_public``. Ignored without ``llm_endpoint_typeid``."
        ),
    )
    process_hook_events: list[str] = APIField(
        default_factory=list,
        description="Process-local worker hook events enabled for this process.",
    )
    worker_type: WorkerType | None = APIField(default=None)
    resolved_llm_endpoint_typeid: str | None = APIField(
        default=None, description="Actual token source chosen by the final worker binding; null before binding."
    )
    resolved_model_slug: str | None = APIField(
        default=None,
        description=(
            "The concrete model slug this process's spawn actually resolved to (e.g. "
            "'anthropic/claude-haiku-4.5'), as opposed to the tier ('sm'/'md'/'lg') or literal "
            "slug requested in cli_config.model. Stamped once at spawn, from "
            "WorkerApiAuth.model_slug -- the SAME value the env injection used, so a display "
            "surface (a wizard step, a transcript header) never has to re-derive the resolver's "
            "answer and risk disagreeing with what actually ran. None for a DEVICE source (the "
            "vendor CLI's own account; there is no per-call slug to report) or when nothing has "
            "spawned yet."
        ),
    )
    plan_path: str | None = APIField(
        default=None,
        description=(
            "Absolute path to the latest plan markdown produced by this process, "
            "or null if none yet. Persists across reloads so the 'Open Plan' UI "
            "affordance survives a refresh without re-running the line trigger."
        ),
    )
    markdown_docs: list[dict] = APIField(
        default_factory=list,
        description=(
            "User-facing markdown docs this process authored, oldest-first. Each "
            "entry is {path, name, change} where change is 'create' (Write) or "
            "'update' (Edit). The tail is the latest doc — what the ribbon's docs "
            "chip shows by default. Plan files and agent-internal docs are excluded. "
            "Persists across reloads so the 'Open Doc' affordance survives a refresh."
        ),
    )
    status_report: dict | None = APIField(
        default=None,
        description=(
            "Latest ProcessStatusReport snapshot (transcript_analyzer.counters): "
            "running token/message/tool counters + focused-asset pointer + "
            "worker/process status. Backend-computed projection, recomputed from "
            "the transcript each debounce flush and pushed live on the "
            "'progress_report' flow_data envelope. Persisted so the counters "
            "one-liner survives a reload."
        ),
    )

    def tooltip_summary(self) -> dict[str, str | None]:
        # cli_config.last_prompt is the eventual home for the most recent prompt,
        # but nothing writes it today — fall back to instruction_content (the
        # initial instruction, also what ProcessToolbar renders as the prompt
        # banner). Strip so whitespace-only values don't render an empty line.
        cfg = self.cli_config if isinstance(self.cli_config, dict) else {}
        raw = cfg.get("last_prompt") or self.instruction_content or ""
        if not isinstance(raw, str):
            return {"name": self.name, "subtitle": None}
        subtitle = raw.strip() or None
        return {"name": self.name, "subtitle": subtitle}

    # ── Binding freeze ────────────────────────────────────────────────────────
    # Once an AgenticProcess has a ``session_id``, its ``project_id`` and
    # ``workdir`` are frozen: the Claude/Codex transcript on disk is keyed to
    # those values, and any later rewrite silently drifts the record away from
    # where the jsonl actually lives (heal/recover paths would otherwise
    # re-stamp these fields against the active dock's project, while the
    # session had been started elsewhere).
    #
    # ``_binding_lock_armed`` is flipped True by ``_arm_binding_lock`` after
    # construction. Until armed, all writes pass through — Pydantic
    # construction must be able to set the fields freely. Once armed,
    # ``__setattr__`` refuses writes to ``project_id`` / ``workdir`` when
    # ``session_id`` is set and the new value differs from the current one.
    # The marker lives in ``__dict__`` (not a model field), so it isn't
    # serialised and re-loaded entities re-arm via the same validator.

    _BINDING_FROZEN_FIELDS: ClassVar[frozenset[str]] = frozenset(("project_id", "workdir"))

    @model_validator(mode="before")
    @classmethod
    def _adopt_legacy_embedded_agent_ids(cls, data: Any) -> Any:
        """Read rows persisted before ``embedded_agent_ids`` was renamed.

        The field is a legacy name list for embedded sub-agents; nothing writes
        it any more, but old rows (and old wire payloads) still carry the old
        key. Map it onto the new key only when the new one is absent, so a
        payload that carries both wins on the new name.
        """
        if isinstance(data, dict) and "embedded_agent_ids" in data and "embedded_subagent_ids" not in data:
            data = dict(data)
            data["embedded_subagent_ids"] = data.pop("embedded_agent_ids")
        return data

    @model_validator(mode="after")
    def _arm_binding_lock(self) -> "AgenticProcess":
        # ``object.__setattr__`` bypasses our hook so the marker is set
        # unconditionally even though the field isn't declared on the model.
        object.__setattr__(self, "_binding_lock_armed", True)
        return self

    @model_validator(mode="after")
    def _a_headless_only_vendor_is_headless(self) -> "AgenticProcess":
        """``pty_mode`` is the routing key EVERY client reads (the TS SDK routes a turn on the
        persisted value), and it defaults to interactive. A vendor with no TUI
        (``Vendor.interactive`` False) can only ever be headless, so the stored intent says so —
        otherwise a caller that never thought about transports asks for a terminal that cannot
        exist and its turn never starts."""
        if self.pty_mode and not self._vendor().interactive:
            self.pty_mode = False
        return self

    def _vendor(self):
        """This process's vendor; an unset ``worker_type`` follows the default, like ``driver``."""
        from flow_sdk.flowpad_types.vendors import default_vendor, vendor_or_none  # noqa: PLC0415

        return (vendor_or_none(self.worker_type) if self.worker_type else None) or default_vendor()

    @model_validator(mode="after")
    def _migrate_legacy_process_assets_mount(self) -> "AgenticProcess":
        if self.id:
            self.additional_dirs = [
                path for path in (self.additional_dirs or []) if not self.asset_workspace._is_process_assets_path(path)
            ]
        return self

    def __setattr__(self, key: str, value: Any) -> None:
        # The freeze only refuses **rebinds** — writes that change one
        # truthy value to a *different* truthy value — once
        # ``session_id`` is set. Initialization from None (the
        # ``get_project()`` lazy-fill path) and same-value writes are
        # allowed; this prevents the silent re-stamp class of bugs while
        # leaving normal lifecycle fills working.
        #
        # The lock is armed by ``_arm_binding_lock`` after construction,
        # so Pydantic field assignment during ``__init__`` always passes
        # through.
        if (
            key in AgenticProcess._BINDING_FROZEN_FIELDS
            and self.__dict__.get("_binding_lock_armed")
            and self.__dict__.get("session_id")
        ):
            current = self.__dict__.get(key)
            if current and value and current != value:
                logger.info(
                    "[AgenticProcess %s] refused rebind of %s: binding frozen by session_id=%s "
                    "(current=%r attempted=%r)",
                    self.__dict__.get("id", "<no-id>"),
                    key,
                    self.__dict__.get("session_id"),
                    current,
                    value,
                )
                return
        super().__setattr__(key, value)

    @model_validator(mode="after")
    def _bubble_process_type_from_context_data(self) -> "AgenticProcess":
        """Lift `process_type` from `context_data` onto the top-level field.

        The chat panel queries `useProcessesForTarget(target, { processType })`
        which filters on top-level `process_type`. Older entities (and any
        creation path that didn't pop the value out of `context_data`) carry
        the value at `context_data.process_type` instead, leaving the top-level
        field None and the toolbar history dropdown empty. This validator
        bubbles the nested value up on every load + construction so existing
        rows surface correctly without a one-off migration.
        """
        if self.process_type is None and isinstance(self.context_data, dict):
            nested = self.context_data.get("process_type")
            if nested:
                try:
                    self.process_type = ProcessKind(nested)
                except (ValueError, TypeError):
                    pass
        return self

    # ── Construction ──────────────────────────────────────────────────────────

    @classmethod
    async def run(
        cls,
        instruction: str,
        workdir: str | None = None,
        *,
        input: Any = None,
        output_spec: Any = None,
        on_executor: Callable[[str], None] | None = None,
        **kwargs,
    ) -> "PromptResult":
        """One-shot: create → send → wait → answer → stop. Answers a ``PromptResult`` — ``text`` is the
        agent's last message, ``executor`` the process; an error, an interrupted end or a worker that never
        started is ``NOT_YET``, never a raise.

        ``input`` / ``output_spec``: typed folder I/O — see ``process_io``. Headless by default
        (``pty_mode=True`` for the interactive transport); ``workdir`` defaults to the caller's cwd;
        an unnamed worker is the harness selected in settings.
        ``on_executor`` receives the exact child identity before its first turn.
        """
        from flow_sdk.builtin.agentic_process.process_io import (  # noqa: PLC0415
            finish_io,
            prepare_io,
            resolve_output_spec,
            take_turn,
        )
        from flow_sdk.schema.data_spec.returned_value_spec import PromptResult  # noqa: PLC0415

        spec = resolve_output_spec(output_spec)
        kwargs.setdefault("pty_mode", False)
        if not kwargs.get("worker_type"):
            kwargs["worker_type"] = await selected_worker_type()
        if not workdir and not kwargs.get("project_id"):
            # A worker needs a cwd; a script's own is the one it means (``run_op``'s rule).
            workdir = str(Path.cwd())
        proc = cls(workdir=workdir, **kwargs)
        prepare_io(proc, input=input, output_spec=spec)
        try:
            if on_executor is not None:
                on_executor(str(proc.typeid))
            if not proc.pty_mode:
                return await take_turn(proc, instruction, spec)
            started = await proc.start_pty()
            if isinstance(started, ApiFailResponse):
                return PromptResult.not_yet(
                    started.message or "The agent could not start.",
                    ran=False,
                    executor=str(proc.typeid),
                )
            await proc.send(instruction)
            await proc.wait()
            return await finish_io(proc, await build_run_result(proc), spec)
        finally:
            await proc.exit()

    @classmethod
    async def is_installed(cls, worker_type: "WorkerType | str | None" = None) -> bool:
        """Whether this worker's CLI resolves — the same answer a spawn gets.

        Goes through ``worker_bin_folder``, the one resolver every spawn path
        uses, so this can never disagree with whether a spawn would succeed. It
        no longer waits on a discovery sweep: resolution falls back to PATH on
        its own, which is why this is immediate.
        """
        from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: PLC0415
            worker_is_installed,
        )

        return worker_is_installed(get_driver(worker_type).name)

    @classmethod
    async def is_logged_in(cls, worker_type: "WorkerType | str | None" = None) -> "WorkerAuthResult":
        """Login state of this worker's CLI (NOT_INSTALLED / LOGGED_IN /
        LOGGED_OUT / UNKNOWN). The driver's ``auth_probe`` owns the install
        gate, and resolves the binary through the same lazy resolver, so there
        is no discovery wait to add. Never raises; "couldn't check" is UNKNOWN,
        not LOGGED_OUT."""
        return await get_driver(worker_type).auth_probe()

    @classmethod
    def resume(
        cls,
        session_id: str,
        workdir: str | None = None,
        **kwargs,
    ) -> "AgenticProcess":
        """Factory: pre-bake resume cli_config. start_pty() injects --resume <session_id>.

        Fork chain is walked automatically to find the nearest transcript on disk.
        """
        from flow_sdk.builtin.agentic_process.cli_drivers.claude import ClaudeAgentOptions  # noqa: PLC0415

        cmd = ClaudeAgentOptions(resume=True)
        proc = cls(workdir=workdir, **kwargs)
        proc.session_id = session_id
        proc.cli_config = cmd.to_json()
        return proc

    @classmethod
    def fork(
        cls,
        session_id: str,
        workdir: str | None = None,
        **kwargs,
    ) -> "AgenticProcess":
        """Create a sibling using the selected provider's native fork options."""
        if not kwargs.get("name"):
            kwargs.setdefault("naming_state", SessionNameState())
        proc = cls(workdir=workdir, **kwargs)
        cmd = proc.cli_options
        cmd.configure_fork(session_id)
        proc.session_id = cmd.session_id
        proc.cli_config = cmd.to_json()
        return proc

    async def __aenter__(self) -> "AgenticProcess":
        await self.start_pty()
        return self

    async def __aexit__(self, *_) -> None:
        await self.exit()

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def _build_open_payload(self, shell: "Shell", *, is_resume: bool) -> dict[str, Any]:
        """Return the canonical HTTP payload for an open/live process."""
        return {
            "id": self.id,
            "status": self.status,
            "shell_id": self.shell_id,
            "pty_id": shell.pty_pid or shell.id,
            "session_id": self.session_id,
            "shell": shell.model_dump(mode="json"),
            "is_resume": is_resume,
            "worker_pid": shell.worker_pid,
        }

    def _worker_started_at(self) -> datetime | None:
        """When the current worker started, from ``_record_worker_started_at``."""
        value = (self.context_data or {}).get(AgenticProcessContextKey.WORKER_STARTED_AT.value)
        try:
            return datetime.fromisoformat(value) if value else None
        except ValueError:
            return None

    def _record_worker_started_at(self, started_at: str | None) -> None:
        if not started_at:
            return
        context = dict(self.context_data or {})
        context[AgenticProcessContextKey.WORKER_STARTED_AT.value] = started_at
        self.context_data = context

    async def _get_local_compute_node(self):
        """Return the local compute node used for shell creation and recovery.

        Resolve, then RECOVER. First retry on None invalidates any stale
        uname_cache entry (covers a transient cache/DB-contention miss under
        heavy parallel writes — see Cluster #10 in debug_log.md). If the row is
        still absent it is genuinely gone: the @local compute_node is a fileless
        singleton that a compute-node sweep can delete out from under a running
        session, and (unlike the @local user/project) it is only otherwise
        re-seeded by the app-boot ``bootstrap()``. So recreate it on demand via
        the same idempotent seed ``bootstrap()`` uses, rather than returning None
        and letting the launch strand the session with a permanent
        ``start_failure`` latch.
        """
        from flow_sdk.builtin.faas.compute_node import ComputeNode

        # The whole resolve→retry→recreate sequence now lives in get_local():
        # it resolves by stable id, invalidates a stale uname_cache and retries,
        # falls back to the legacy uname row, and self-heals by minting the
        # singleton when it is genuinely gone. Never returns None by default.
        return await ComputeNode.get_local()

    def latch_launch_failure(self, error: LaunchError, *, phase="spawn", evidence="", facts=None, latch=True) -> None:
        """Record why the session cannot run; its status becomes ``error.<code>``. ``latch=False`` is a
        launch prompt still on screen: the status says so, but nothing stops the worker being answered."""
        self.launch_failure = error.wire(phase, evidence=evidence, facts=facts)
        code = str(error.code)
        if code == "cli_crashed":
            self.apply_status(StatusEvent.CRASHED)
        else:
            self.apply_status(StatusEvent.LAUNCH_FAILED, code=code)
        if latch:  # start_failure stays for old clients
            self.start_failure = error.detail or code

    def clear_launch_failure(self, *, worker_alive: bool = False) -> None:
        self.start_failure = self.launch_failure = None
        self._clear_pending_input(launch=True)
        self.apply_status(StatusEvent.LAUNCH_CLEARED, worker_alive=worker_alive)

    def _clear_pending_input(self, *, launch: bool = False) -> None:  # a hook's question, or a launch prompt's
        if PENDING_USER_INPUT_KEY in (self.context_data or {}) and bool(self.launch_blocked()) == launch:
            self.context_data = {k: v for k, v in self.context_data.items() if k != PENDING_USER_INPUT_KEY}

    def launch_blocked(self) -> str | None:
        pending = (self.context_data or {}).get(PENDING_USER_INPUT_KEY) or {}
        return pending.get("code") if pending.get("kind") == "launch_blocked" else None

    async def _watch_launch_screen(self, shell: "Shell", screen) -> None:
        """Launch prompts until the composer, then done. Screen text after that is the transcript,
        which a TUI repaints on resume and resize, so nothing after the composer is read: a quoted
        "401" in the history is not a refusal. Detection only reports; it never stops the worker."""
        from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
            _COMPOSER_SCAN_WINDOW,
            strip_pty_controls,
        )

        async with shell._output_feed() as feed:
            held, shown = feed.initial if feed else b"", None
            while feed is not None:
                # The bytes are held, not the text: a read may end inside an escape sequence.
                held = held[-_COMPOSER_SCAN_WINDOW:]
                text = strip_pty_controls(held)
                if (verdict := screen.classify(text)) != shown:
                    if verdict in BLOCKING_CODES or shown in BLOCKING_CODES:
                        await self._apply_launch_screen(verdict, text, screen)
                    if verdict == "ready":
                        return
                    shown = verdict
                held += await feed.next()
                if feed.closed:
                    return

    async def _watch_permission_prompts(self, shell: "Shell") -> None:
        """For a worker whose only sign of a permission prompt is what it announces in its terminal (Codex)."""
        async with shell._output_feed() as feed:
            held = b""
            while feed is not None and not feed.closed:
                held += await feed.next()
                while said := self.driver.pty_permission_pattern.search(held):
                    held = held[said.end() :]
                    process = await AgenticProcess.get_by_id(self.id) or self
                    await process.permission_asked("shell", {"command": said[1].decode("utf-8", "replace")})
                held = held[-_ANNOUNCEMENT_BYTES:]

    async def _apply_launch_screen(self, verdict: str | None, text: str, screen) -> None:
        proc = await AgenticProcess.get_by_id(self.id) or self
        proc._clear_pending_input(launch=True)
        if verdict in BLOCKING_CODES:
            folder = screen.trust_prompt_folder(text) or proc.workdir if verdict == "folder_not_trusted" else None
            error = LaunchError.of(verdict, "Waiting on a launch prompt", self.driver.name)
            proc.latch_launch_failure(error, phase="blocked", evidence=text, facts={"folder": folder}, latch=False)
            proc.context_data = {
                **proc.context_data,
                PENDING_USER_INPUT_KEY: {"kind": "launch_blocked", "code": verdict},
            }
        elif not proc.start_failure:
            proc.launch_failure = None
            # The prompt left the screen: the worker is at its composer.
            proc.apply_status(StatusEvent.LAUNCH_CLEARED, worker_alive=True)
        await proc.save()

    async def _latched_failure_recovered(self) -> bool:
        """True iff the current ``start_failure`` latch names a cause we can
        PROVE is now satisfiable, so a non-retry (refresh-driven) open may
        self-heal the latch instead of refusing.

        Conservative by design: only the @local-compute-node-missing cause is
        recognised. That node is a fileless singleton a sweep can delete out
        from under a session and bootstrap re-seeds; once it is resolvable
        again the launch that latched this can succeed. Every other latch —
        notably the instant-exit ``"Worker exited Ns after launch"`` — returns
        False and stays paused, preserving the spawn→die→respawn loop breaker.
        """
        latch = (self.start_failure or "").lower()
        if LOCAL_COMPUTE_NODE_MISSING_FAILURE.lower() in latch:
            try:
                return await self._get_local_compute_node() is not None
            except Exception:
                return False
        return False

    def _adopt_shell_tab_order(self, shell: "Shell | None") -> None:
        """One-time adoption: the AP owns its tab_order (base Entity) across
        shell-transport swaps / worker restarts — no context_data carry-over.
        No-op once the AP holds a slot or when the shell has none."""
        if shell is not None and not self.tab_order and shell.tab_order:
            self.tab_order = shell.tab_order

    async def _drop_stale_shell(
        self,
        shell: "Shell | None",
        *,
        reason: str,
        preserve_shell_id: bool = False,
    ) -> None:
        """Discard a linked shell that can no longer be reattached.

        ``preserve_shell_id`` is the recovery case (after-restart respawn into
        the SAME shell id): we must KEEP the shell record + its ``.pty`` stream
        file so the relaunch appends to it and the client replays the
        pre-restart scrollback. ``shell.close()`` is permanent teardown — it
        deletes the record (and the ``.pty``), wiping that history — so the
        recovery path takes a SOFT drop instead: terminate the worker (which is
        the actual reason for dropping — it releases the JSONL session lock so
        ``--resume`` won't collide) and evict the dead PTY handle, nothing more.
        The ``.pty`` is keyed by the preserved shell id, so the relaunch's
        ``PtyStreamFile`` reopens the same file and continues its seq epoch.
        """
        stale_shell_id = shell.id if shell is not None else self.shell_id
        if shell is not None:
            logger.warning("AgenticProcess %s: discarding stale shell %s (%s)", self.id, shell.id, reason)
            self._adopt_shell_tab_order(shell)
            try:
                await shell.terminate_worker()
            except Exception as exc:
                logger.warning(
                    "AgenticProcess %s: failed terminating stale worker for shell %s: %s", self.id, shell.id, exc
                )
            if preserve_shell_id:
                # Soft drop — keep record + .pty for the same-id relaunch; just
                # evict the dead in-memory PTY handle so a fresh one can spawn.
                try:
                    await shell.evict_pty_handle()
                except Exception as exc:
                    logger.warning(
                        "AgenticProcess %s: failed evicting stale PTY for shell %s: %s", self.id, shell.id, exc
                    )
            else:
                try:
                    await shell.close()
                except Exception as exc:
                    logger.warning("AgenticProcess %s: failed closing stale shell %s: %s", self.id, shell.id, exc)
        self.shell_id = stale_shell_id if preserve_shell_id else None
        self.sidecar_shell_id = None

    async def start_pty(
        self,
        instruction: str | None = None,
        visible: bool | None = None,
        retry: bool = False,
        session_id_override: str | None = None,
        terminal_theme: str | None = None,
        recovering: bool = False,
    ) -> ApiSuccessResponse | ApiFailResponse:
        """Spawn (or reattach to) this AgenticProcess's PTY worker.

        ``recovering=True`` is the recovery watchdog bringing a dead PTY back: it
        saw the session on a PTY BEFORE taking the lock, so the row read under the
        lock decides — a switch to chat that ended the PTY meanwhile is not undone.

        ``retry=True`` marks an explicit user retry: it clears a
        ``start_failure`` latch before launching. Without it, a latched
        process (worker exited instantly on its last launch) refuses to
        spawn — that refusal is what stops the auto-recovery sweep from
        relaunching a worker that dies on arrival, every 5 seconds, forever.

        This is the PTY entry point — it always materialises a Shell + spawns
        an interactive ``claude`` PTY process, regardless of ``self.visible``.
        The visibility flag is a routing concern handled by :meth:`prompt`,
        not here. For headless one-shot turns, call ``prompt(instruction)``
        directly so the print-mode driver runs (no PTY).

        Covers all cases:
        - Fresh open (no previous session): spawns Claude with --session-id.
        - Reopen after server restart (stale shell, dead PTY): Shell.start_pty()
          detects the dead PTY, cleans up, and spawns Claude with --resume.
        - Idempotent call on live process: Shell.start_pty() detects alive PTY
          and returns without re-spawning.

        Body runs under a per-process ``_OPEN_LOCKS`` lock and reloads the
        process after acquiring it, so two concurrent refresh-driven open calls
        (e.g. two browser tabs) can't both run recovery from stale process
        snapshots and double-spawn Claude.
        """
        await self._end_finishing_worker()  # two processes must not hold one session
        t_lock = time.monotonic()
        async with keyed_loop_lock(_OPEN_LOCKS, str(self.id)):
            toplog.log(
                "agentic_process.load",
                "open lock acquired process=%s wait_ms=%.0f",
                self.id,
                (time.monotonic() - t_lock) * 1000,
            )
            fresh = await AgenticProcess.get_by_id(self.id)
            if fresh is None and not self.exist_in_db:
                await self.save()
                fresh = await AgenticProcess.get_by_id(self.id)
            if fresh is None:
                return ApiFailResponse(message=f"Process not found: {self.id}")
            if recovering and not fresh.pty_mode:
                return ApiFailResponse(message=NOT_ON_PTY_TRANSPORT, status_code=409)
            if session_id_override:
                fresh.session_id = session_id_override
            # Same reason as ``session_id_override``: this arrived on the request,
            # so it exists only on the caller's copy. The launch below runs on
            # ``fresh``, so a value left on ``self`` never reaches the worker.
            if terminal_theme:
                fresh.terminal_theme = terminal_theme

            # Suppress the restart-required auto-flag while start_pty() mutates
            # fields (status, session_id are tracked, but those mutations are
            # not "drift"). Cleared on success after we capture the new snapshot.
            fresh._set_start_lifecycle(True)
            try:
                result = await fresh._perform_open(instruction, visible, retry=retry)
                return result
            finally:
                fresh._set_start_lifecycle(False)
                # The launch ran on ``fresh``, so every field it minted lives
                # there. Copy them back: the object the caller still holds must
                # describe the worker that was just started, not the pre-launch
                # snapshot it came in as. Without this an in-process caller
                # keeps ``session_id=None`` forever, and since
                # ``transcript_path`` is None without a session id, any
                # subsequent ``stream_transcript`` can never resolve and dies
                # on its deadline — a launch bug wearing a timeout's clothes.
                # (Regression from 499b4fa93, which moved the launch from
                # ``self`` to ``fresh`` to stop two concurrent opens from
                # double-spawning, but kept only the inbound copies above.)
                for _field in _LAUNCH_OUTPUT_FIELDS:
                    _value = getattr(fresh, _field)
                    # Shallow-copy the dict fields (context_data,
                    # last_started_snapshot): a bare reference would leave two
                    # live entities aliasing ONE mutable dict. Nothing mutates
                    # these in place today — every writer rebuilds and
                    # reassigns — so this is closing a footgun, not a bug. A
                    # deep copy is not an option: the payload carries immutable
                    # TypeId values that choke it (see ``adopt_worker_session``).
                    setattr(self, _field, dict(_value) if isinstance(_value, dict) else _value)

    async def start(
        self,
        instruction: str | None = None,
        visible: bool | None = None,
        retry: bool = False,
    ) -> ApiSuccessResponse | ApiFailResponse:
        """Back-compat alias for :meth:`start_pty`. Prefer ``start_pty`` —
        the bare ``start`` reads as a generic lifecycle word but this method
        only ever spawns a PTY worker (visibility doesn't gate that)."""
        return await self.start_pty(instruction=instruction, visible=visible, retry=retry)

    async def _perform_open(
        self,
        instruction: str | None,
        visible: bool | None,
        retry: bool = False,
    ) -> ApiSuccessResponse | ApiFailResponse:
        """Body of ``start_pty`` (the legacy ``start``/HTTP ``open`` aliases route
        here) — runs while the per-process open lock
        is held. All lifecycle decisions (reattach vs recover vs fresh) live
        here; the caller is responsible for the lock and the start-lifecycle
        flag."""
        previous_visible = self.visible
        previous_pty_mode = self.pty_mode
        previous_shell_id = self.shell_id
        previous_sidecar_shell_id = self.sidecar_shell_id
        cleared_start_failure = False
        shell = None
        # The shell this attempt bound for a fresh launch (via
        # ``_get_or_create_shell``). Tracked separately from ``shell`` so the
        # failure cleanup only ever stops a transport THIS open partially
        # created — never a pre-existing live shell observed during the
        # reattach phase (stopping that would kill a healthy worker on an
        # unrelated error, e.g. a transient save failure).
        launch_shell = None
        # Set when a fresh spawn consumes a queued prompt as its first turn
        # (see the pop below). Defined OUTSIDE the try so the except handlers'
        # ``_requeue_undelivered(launched_head)`` can't NameError (masking
        # the real failure) when the exception fires before the pop section.
        launched_head: dict | None = None
        t0 = time.monotonic()
        try:
            # If we're stuck in STOPPING with a dead worker (orphan from a
            # crashed close()/exit()), reset to STOPPED before doing anything
            # else. The rest of this function then sees a startable state
            # rather than refusing or spawning under stale assumptions.
            await self.reap_if_orphaned()

            # Failed-to-start latch: the last launch died within the
            # instant-exit window. Refuse to respawn — the auto-recovery
            # sweep and route loaders call open() unconditionally, and
            # honoring them here is what produced the spawn→die→respawn
            # loop. Only an explicit user retry (retry=True) re-arms — UNLESS
            # the latched cause is one we can prove is now satisfiable again
            # (e.g. the @local compute_node was swept out and has since been
            # re-seeded). Such a latch must self-heal on an ordinary
            # refresh-driven open, or a transient environmental fault strands
            # the session forever behind a manual Retry. Genuine instant-exit
            # latches stay paused — that's the loop breaker.
            if self.start_failure:
                if not retry and not await self._latched_failure_recovered():
                    message = f"Process failed to start: {self.start_failure} Auto-relaunch is paused — use Retry to relaunch."
                    return launch_refusal(message, self.launch_failure or {})
                logger.info(
                    "AgenticProcess %s: clearing start_failure latch (%s) — %s",
                    self.id,
                    self.start_failure,
                    "user retry" if retry else "latched cause auto-recovered on refresh",
                )
                self.clear_launch_failure()
                cleared_start_failure = True
            # Mint a provisional id ONLY for a vendor that can actually be
            # handed one at launch. Codex and opencode mint their own
            # (``rollout-…`` / ``ses_…``) and reject a foreign id, so stamping a
            # FlowPad uuid here gave them a phantom session id that no vendor
            # store has ever heard of — it is later replaced by the adopted real
            # one, but until then every lookup keyed on it misses. ``prompt()``
            # already honours this trait (see ``preassign_interactive_session_id``
            # at the prompt admission); this is the same gate on the open path.
            if self._should_preassign_session_id():
                self.session_id = str(uuid4())
            reattach_changed = False
            # True iff this open is respawning a dead worker (after-restart
            # recovery), set in the stale-shell-drop branch below. Drives the
            # ``recovered`` event emission in the success tail.
            is_recovery = False
            # A headless-only vendor has no TUI for a PTY to host: say so, rather than spawn a
            # runner that would sit waiting for a prompt on a terminal's stdin. Checked before
            # anything is mutated, so there is nothing to roll back.
            if not self._vendor().interactive:
                return ApiFailResponse(
                    message=f"{self._vendor().label} is a headless worker: it has no terminal session to open. Prompt it instead."
                )
            if visible is not None and self.visible != visible:
                self.visible = visible
                reattach_changed = True
            # Lock-step the durable transport intent: opening a PTY (visible=True)
            # is a terminal session, so persist ``pty_mode=True`` (saved in the
            # open tail) — a reload then stays in terminal mode instead of falling
            # back to headless. Headless never reaches here (the loader skips
            # ``start`` when ``pty_mode is False``).
            if visible is True:
                if not self.pty_mode:
                    self._forget_broadcast_on_transport_change()
                self.pty_mode = True

            shell = await self.shell() if self.shell_id else None
            if shell is not None and not await shell.ensure_live_compute_node_binding():
                return ApiFailResponse(message=f"Compute node not found for linked shell {shell.id}")
            rested, self.resting = self.resting, False
            reattach_changed = reattach_changed or rested

            if (self.status == ss.STARTING or ss.worker_up(self.status)) and self.shell_id:
                # Reattach gate: both the PTY session AND the worker PID must be
                # alive. ``has_attachable_pty()`` only proves the pseudo-terminal
                # is registered on the compute node — it accepts a PTY whose
                # Claude child has already exited. Pairing it with
                # ``worker_alive()`` (psutil-based PID + cmdline match) is what
                # prevents the "empty terminal after refresh" symptom.
                if shell is not None and await shell.has_attachable_pty() and await shell.worker_alive():
                    if self.apply_status(StatusEvent.WORKER_UP):
                        reattach_changed = True
                    if reattach_changed:
                        await self.save()
                    toplog.log(
                        "agentic_process.load",
                        "open reattached live worker process=%s ms=%.0f",
                        self.id,
                        (time.monotonic() - t0) * 1000,
                    )
                    return ApiSuccessResponse(data=self._build_open_payload(shell, is_resume=False))
                # Gate failed (PTY dead, worker dead, or both). Drop the stale
                # shell so the relaunch path below sees a clean slate — without
                # this, ``_get_or_create_shell`` would hand back the same
                # half-dead shell entity and the new ``claude --resume`` would
                # collide with the old worker's lingering JSONL session lock.
                await self._drop_stale_shell(
                    shell,
                    reason=f"{self.status} process is missing a fully-alive PTY+worker",
                    preserve_shell_id=True,
                )
                shell = None
                # This open is RECOVERING a dead worker (running/starting status
                # but PTY+worker gone — the after-restart case). Flag it so the
                # success tail emits the ``recovered`` event, regardless of
                # whether the watchdog or a client-driven open won the respawn.
                is_recovery = True

            await self.get_project()

            process_assets = await self.prepare_process_assets()
            await self.adopt_continued_session()
            cmd = self._finalized_restart_cli_options()
            self._apply_process_assets(cmd, process_assets, str(self.id))

            # Fork & CLAUDE_PROJECT_DIR resume-cwd pinning are Claude-only —
            # Codex/Copilot mint their own session and use ``-C <cwd>``, not
            # ``CLAUDE_PROJECT_DIR``. Gated on the driver trait, not the options
            # shape (``fork_session_id`` is now a base attr).
            if self.driver.pins_resume_cwd:
                if cmd.fork_session_id:
                    requested_fork_session_id = cmd.fork_session_id
                    cmd.fork_session_id = await self._find_resumable_session(requested_fork_session_id)
                    if cmd.fork_session_id is None:
                        # A fork has different semantics from a fresh resume: the
                        # requested parent is the source of the child's context.
                        # Never degrade a vanished parent into ``--resume`` of the
                        # brand-new child id, which has no transcript and produces
                        # a misleading worker start failure after spawning a PTY.
                        return ApiFailResponse(
                            message=f"Fork source session not found: {requested_fork_session_id}",
                            status_code=404,
                        )
                # When resuming or forking, ensure CLAUDE_PROJECT_DIR points to where
                # the source session's transcript lives. For a fork, self.session_id is
                # the brand-new UUID with no transcript yet; use fork_session_id instead.
                if cmd.fork_session_id or (cmd.resume and self.session_id):
                    lookup_id = cmd.fork_session_id or self.session_id
                    session_rec = self._discover_claude_record_session(lookup_id)
                    if session_rec and session_rec.cwd:
                        cmd.env_vars["CLAUDE_PROJECT_DIR"] = session_rec.cwd
                        cmd.workdir = session_rec.cwd

            # Prepare launch after resume/fork cwd resolution, so its --worktree trust
            # check reads the resolved resume/fork workdir.
            cmd.prepare_launch(cmd.workdir or self.workdir, self.__dict__.get("_project_context_dirs") or [])

            # Runtime env injection: process identity + backend-pinned `flow`
            # CLI — the shared chokepoint all spawn paths use.
            apply_worker_env(cmd.env_vars, self)
            # API-key auth: stamp the endpoint model slug (+ codex -c overrides)
            # onto the options before argv is frozen (env/token ride
            # apply_worker_secret_env at spawn time). No-op in device mode.
            from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import (
                apply_api_model_to_options,
            )

            self.resolved_llm_endpoint_typeid = None
            self.resolved_model_slug = None
            await apply_api_model_to_options(cmd, self, prepare_launch=True)
            toplog.log(
                "agentic_process.load",
                "open launch options ready (project + process assets + api model) process=%s ms=%.0f",
                self.id,
                (time.monotonic() - t0) * 1000,
            )
            # Inject the WebSocket connection ID so the worker can navigate its own tab explicitly
            if self.connection_id:
                cmd.add_env("FLOWPAD_CONNECTION_ID", self.connection_id)

            is_resume = cmd.resume

            shell = await self._get_or_create_shell()
            launch_shell = shell
            self.shell_id = shell.id
            self.apply_status(StatusEvent.START_REQUESTED)
            if self.driver.name in (WorkerType.CODEX.value, WorkerType.COPILOT.value):
                self._record_worker_started_at(datetime.now(timezone.utc).isoformat())
            # Save STARTING + shell_id before launching the worker so a
            # concurrent revalidation observes the in-flight start instead
            # of issuing a second open.
            await self.save()
            toplog.log(
                "agentic_process.load",
                "open shell bound + STARTING saved process=%s shell=%s ms=%.0f",
                self.id,
                shell.id,
                (time.monotonic() - t0) * 1000,
            )
            on_exit = self._make_pty_exit_callback()
            from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import on_exit_cleanup

            worker_is_alive = False
            execution_info = None

            # Launch-via-queue: a fresh spawn with no explicit instruction takes
            # the queue head as its launch prompt, so the worker boots WITH the
            # first queued prompt (deterministic launch arg — no boot-empty-then-
            # write-stdin race). Pop under the per-process queue lock. For a
            # visible PTY this is the SOLE cold booter — ``_queue_ready`` keeps
            # the enqueue drain from cold-starting visible processes, so nothing
            # competes for the head.
            if instruction is None:
                async with keyed_loop_lock(_QUEUE_LOCKS, str(self.id)):
                    q = self.queue
                    state = q.read()
                    if state.get("enabled", True) and state.get("entries"):
                        launched_head = q.pop(source="launch")  # persists + logs "pop"
                        if launched_head is not None:
                            instruction = launched_head["prompt"]
                            q.log(
                                "inject",
                                "launch",
                                entry_id=launched_head.get("id"),
                                prompt=str(instruction)[:200],
                            )
            # A CLI that ignores a launch prompt gets it typed instead, once its composer is ready.
            typed_prompt: str | None = None
            if getattr(self.driver, "pty_launch_drops_prompt", False):
                typed_prompt, instruction = instruction, None

            if self.shell_mode:
                # Legacy path — zsh intermediary
                secret_extra_env = None
                if _shell_compute_is_local(shell):
                    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import shell_secret_env

                    secret_env = dict(cmd.env_vars)
                    await apply_worker_secret_env(secret_env, self)
                    secret_extra_env = shell_secret_env(cmd.env_vars, secret_env)
                await shell.start_pty(on_exit=on_exit_cleanup(self, on_exit), extra_env=secret_extra_env or None)
                worker_is_alive = await shell.worker_alive()
                if not worker_is_alive:
                    execution_info = await shell.launch(cmd, instruction=instruction)
                    logger.info(
                        "AgenticProcess %s worker launched (shell): pid=%s name=%r",
                        self.id,
                        execution_info.pid,
                        execution_info.name,
                    )
            else:
                # Direct path — Claude IS the PTY process (no zsh intermediary)
                spawn_argv, spawn_env = cmd.to_spawn_args(instruction=instruction)
                # Spawn with the discovered harness capability: its value is
                # the CLI's bin FOLDER (terminal-PATH resolution), prepended
                # to PATH so argv[0] and `#!/usr/bin/env node` both resolve
                # regardless of how this backend was launched. Resolution is
                # lazy and shared (``worker_bin_folder``), so there is nothing
                # to re-discover here: a miss means the CLI is neither swept nor
                # on PATH. Fail fast into the start_failure latch, with the same
                # error type every other spawn path raises.
                from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
                    WorkerSpawnError,
                    hide_flowpad_interpreter,
                    insert_capability_path_dir,
                    no_worker_message,
                    worker_bin_folder,
                    worker_path_env,
                )

                path_env = worker_path_env(self.driver.name)
                if path_env is None:
                    raise WorkerSpawnError(self.driver.name, no_worker_message(self.driver.name))
                spawn_env = {**path_env, **spawn_env}  # explicit worker env wins
                # …except the discovered bin folder must stay ahead of the
                # service PATH: the worker env's own PATH (apply_worker_env's
                # venv pin) is built from this backend's possibly-stripped
                # service PATH, and letting it clobber the capability entry
                # re-breaks spawn (the D02 "codex not found despite discovery"
                # failure). It goes BEHIND the venv `flow` pin, though — a
                # vendor folder that is a shared dir carrying its own `flow`
                # (~/.local/bin) must not defeat the version-skew guard.
                folder = worker_bin_folder(self.driver.name)
                if folder and "PATH" in spawn_env:
                    spawn_env["PATH"] = insert_capability_path_dir(folder, spawn_env["PATH"])
                hide_flowpad_interpreter(spawn_env)  # an install agent must not see our python
                if _shell_compute_is_local(shell):
                    await apply_worker_secret_env(spawn_env, self)
                spawned = await shell.start_pty(
                    on_exit=on_exit_cleanup(self, on_exit),
                    spawn_args=spawn_argv,
                    extra_env=spawn_env,
                    live_session_id=await self.live_session_id(shell),
                )
                toplog.log(
                    "agentic_process.load",
                    "open PTY spawned process=%s spawned=%s ms=%.0f",
                    self.id,
                    spawned,
                    (time.monotonic() - t0) * 1000,
                )
                if not spawned:
                    worker_is_alive = await shell.worker_alive()
                if not worker_is_alive:
                    execution_info = await shell.set_worker_pid_direct(cmd)
                    logger.info(
                        "AgenticProcess %s worker launched (direct PTY): pid=%s name=%r",
                        self.id,
                        execution_info.pid,
                        execution_info.name,
                    )

            if execution_info is not None:
                self._record_worker_started_at(execution_info.started_at)
                await worker_identity.record(self, execution_info.pid)
                if shell is not None and self.driver.launch_screen is not None:
                    _LAUNCH_WATCHES.add(
                        task := asyncio.create_task(self._watch_launch_screen(shell, self.driver.launch_screen))
                    )
                    task.add_done_callback(_LAUNCH_WATCHES.discard)
                if shell is not None and hasattr(self.driver, "pty_permission_pattern") and self._may_ask_permission():
                    from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

                    create_detached_task(self._watch_permission_prompts(shell), name=f"permission-watch-{self.id}")

            # Completion detection is now driven by the TranscriptStreamer
            # subscriber (transcript_subscriber.py → on_transcript_change →
            # _flush_transcript_change). Lifecycle flips to STOPPED/FAILED
            # are handled by _on_pty_exit on real worker process death.
            # No 1 Hz polling task needed any more.

            self.apply_status(StatusEvent.WORKER_UP)
            # Capture snapshot of the freshly-launched config and clear the
            # restart-required flag — the live worker now matches saved state.
            # Build the payload once so snapshot and hash can't diverge.
            snapshot_payload = self._restart_snapshot_payload()
            self.last_started_snapshot = snapshot_payload
            self.last_started_hash = self._restart_snapshot(snapshot_payload)
            self.restart_required = False
            self.restart_changes = []
            await self.save()

            if typed_prompt is not None:
                self._note_transcript_size_at_prompt()
                self._schedule_gated_pty_delivery(typed_prompt)

            # The worker is live and has (or is about to be typed) the queued prompt;
            # the head is already off the queue. Record the completed injection and
            # push the drained queue state to the UI.
            if launched_head is not None:
                self.queue.log("injected", "launch", entry_id=launched_head.get("id"))
                try:
                    await self.notify_updated()
                except Exception:
                    pass

            # Respawned a dead worker (after-restart recovery) — emit the
            # distinct ``recovered`` event so watching clients re-attach. Fires
            # from the shared open path, so it's emitted whether recovery was
            # driven by the startup watchdog or a client-driven open (the SDK
            # auto-recovery sweep), not just one of them.
            if is_recovery:
                try:
                    from flow_sdk.server.pty_recovery import mark_recovered, notify_watchers_recovered

                    worker_pid = shell.worker_pid if shell is not None else None
                    mark_recovered(self.id)
                    await notify_watchers_recovered(self.id, self.shell_id, worker_pid)
                except Exception:
                    logger.debug("recovered-event emit skipped", exc_info=True)

            if rested:
                logger.info("Session %s (%s) is back from its rest in %.1f s", self.id, self.name, time.monotonic() - t0)
            toplog.log(
                "agentic_process.load",
                "open done process=%s recovery=%s resume=%s ms=%.0f",
                self.id,
                is_recovery,
                is_resume,
                (time.monotonic() - t0) * 1000,
            )
            return ApiSuccessResponse(data=self._build_open_payload(shell, is_resume=is_resume))

        except asyncio.CancelledError:
            self.__dict__.pop("_prepared_api_auth", None)
            logger.warning(
                "AgenticProcess %s start_pty cancelled (status=%s shell_id=%s)", self.id, self.status, self.shell_id
            )
            if launch_shell is not None:
                await launch_shell.stop()
                from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import cleanup

                cleanup(self)
            self.apply_status(StatusEvent.LAUNCH_FAILED, code="cancelled")
            await self.save()
            self._requeue_undelivered(launched_head)
            raise
        except Exception as e:
            self.__dict__.pop("_prepared_api_auth", None)
            logger.exception(f"AgenticProcess {self.id} start_pty error: {e}")
            toplog.log(
                "agentic_process.load",
                "open failed process=%s ms=%.0f error=%s",
                self.id,
                (time.monotonic() - t0) * 1000,
                e,
            )
            # A failed terminal open must not strand the entity in its
            # optimistic PTY intent. Best-effort stop any partially created
            # transport, then restore the prior shell/transport so an existing
            # headless chat remains renderable and an explicit Retry can make
            # one clean launch attempt. Only ``launch_shell`` (bound by THIS
            # attempt's fresh-launch section) is stopped — a pre-existing shell
            # seen during the reattach phase may host a live healthy worker.
            if launch_shell is not None:
                try:
                    await launch_shell.stop()
                    from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import cleanup

                    cleanup(self)
                except Exception:
                    logger.warning(
                        "AgenticProcess %s: failed to clean partial shell %s",
                        self.id,
                        getattr(launch_shell, "id", None),
                        exc_info=True,
                    )
            self.shell_id = previous_shell_id
            self.sidecar_shell_id = previous_sidecar_shell_id
            self.visible = previous_visible
            self.pty_mode = previous_pty_mode
            # Latch normal launch failures: the UI surfaces them and
            # open()/auto-recovery stops retrying a spawn that can't succeed.
            # For an explicit Retry that fails before launch after clearing an
            # existing latch, leave the latch cleared so the refused-open gate
            # does not immediately block subsequent attempts.
            verdict = LaunchError.classify(e, self.driver.name)
            if retry and cleared_start_failure:
                self.apply_status(StatusEvent.LAUNCH_FAILED, code=str(verdict.code))
            else:
                self.latch_launch_failure(verdict, evidence=str(e))
            await self.save()
            self._requeue_undelivered(launched_head)
            return launch_refusal(str(e), verdict.wire(evidence=str(e)))

    async def _stop_headless_turn(self, *, source: str) -> None:
        """Stop this process's in-flight print-mode turn and its CLI child.

        The turn runs detached from the request that started it, so nothing
        else ends it: a process exited or deleted mid-turn would otherwise keep
        its CLI running (and writing) until the vendor finished on its own.
        """
        worker = _PROMPT_WORKERS.get(self.id)
        turn = _PROMPT_TASKS.get(self.id)
        # A completion must not launch another queued turn during teardown.
        if (worker is not None or turn is not None or not self.shell_id) and self.queue.exists():
            self.queue.clear(source=source)
        if worker is not None or turn is not None:
            if worker is not None:
                await worker.close_session()
            if turn is not None and turn is not asyncio.current_task():
                turn.cancel()
                await asyncio.gather(turn, return_exceptions=True)
            if worker is not None:
                unregister_prompt_worker(self.id, worker)

    async def _wait_for_finishing_worker(self) -> None:
        """Until the print-mode process of a finished turn is gone, so the next worker can take its place.

        Its stdin is closed or it was stopped, so this is the exit itself, not a wait for work."""
        task = _PROMPT_TASKS.get(self.id)
        if prompt_worker_finishing(self.id) and task is not None and task is not asyncio.current_task():
            await asyncio.wait({task})

    async def _end_finishing_worker(self) -> None:
        """End a print-mode process that stayed after its turn only for the session's title."""
        if prompt_worker_finishing(self.id):
            worker = _PROMPT_WORKERS.get(self.id)
            if worker is not None and prompt_worker_parked(self.id):
                await worker.stop_parked()
            await self._wait_for_finishing_worker()

    @action.post(action_name="exit")
    async def exit(self) -> ApiSuccessResponse | ApiFailResponse:
        """Kill worker process but keep shell entity alive (status=stopped). Use before restart."""
        if self.hub_route:
            return await self._relay_json("exit", body={}, refresh=False)
        if _PROMPT_WORKERS.get(self.id) is not None or _PROMPT_TASKS.get(self.id) is not None:
            # Before its worker is stopped: the turn would read as interrupted on the way to closed.
            await self.transition(StatusEvent.EXIT_REQUESTED)
        await self._stop_headless_turn(source="exit")
        if not self.shell_id:
            from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import cleanup

            cleanup(self)
            # Headless: a finished turn leaves nothing to kill, but an exit still closes the session.
            self.apply_status(StatusEvent.EXIT_REQUESTED)
            self.apply_status(StatusEvent.WORKER_EXITED)
            await self.save()
            # No PTY exit callback follows for a headless worker, so this arm
            # is its self-exit: release its per-process state here.
            _release_after_armed_flush(self)
            return ApiSuccessResponse(data={"status": "stopped"})

        try:
            self.apply_status(StatusEvent.EXIT_REQUESTED)
            await self._end_terminal_worker()
            logger.info(
                "AgenticProcess %s: exited (session_id preserved: %s)",
                self.id,
                self.session_id,
            )

            return ApiSuccessResponse(
                data={
                    "id": self.id,
                    "status": self.status,
                    "shell_id": self.shell_id,
                    "session_id": self.session_id,
                }
            )

        except Exception as e:
            logger.exception(f"AgenticProcess {self.id} exit error: {e}")
            self.apply_status(StatusEvent.CRASHED)
            await self.save()
            return ApiFailResponse(message=str(e))

    async def _end_terminal_worker(self) -> None:
        """End the PTY worker, keep the shell entity for the next start. The status goes on to closed only
        when an exit was asked for (``closing``)."""
        from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import cleanup
        from flow_sdk.builtin.shell import Shell

        shell = await Shell.get_by_id(self.shell_id)
        self._adopt_shell_tab_order(shell)

        # Set flag so the PTY exit callback knows to preserve shell_id.
        # Clear sidecar but NOT shell_id — shell entity stays alive for restart.
        self.context_data = {**self.context_data, "_shell_exit_pending": True}
        self.sidecar_shell_id = None
        await self.save()

        try:
            if shell:
                await shell.stop()  # terminates worker + kills PTY, status=idle
                logger.info("AgenticProcess %s: worker ended (shell entity %s preserved)", self.id, self.shell_id)
            else:
                logger.warning("AgenticProcess %s: Shell entity %s not found on exit", self.id, self.shell_id)
            cleanup(self)
            if self.status == ss.CLOSING:
                self.apply_status(StatusEvent.WORKER_EXITED)
        except BaseException:
            self.resting = False  # it may still run
            raise
        finally:
            self.context_data = {k: v for k, v in self.context_data.items() if k != "_shell_exit_pending"}
            await self.save()

    async def rest(self) -> bool:
        """End the worker of a session nobody uses and leave the session as a restart of Flowpad would: its status,
        tab and recording stay, and ``_perform_open`` starts it again. False when it is in use after all."""
        key = str(self.id)
        async with keyed_loop_lock(_OPEN_LOCKS, key):
            _GOING_TO_REST.add(key)
            try:
                fresh = await AgenticProcess.get_by_id(self.id)
                if fresh is None or idle_rest.keeps(fresh) or is_turn_busy(fresh):
                    return False
                fresh.resting = True
                await fresh._end_terminal_worker()
                return True
            finally:
                _GOING_TO_REST.discard(key)

    async def _enter_cli_mode(self) -> ApiSuccessResponse | ApiFailResponse:
        """Switch to CLI (headless) transport: kill the PTY worker, keep the session.

        PTY and CLI are mutually-exclusive transports of ONE logical session (one
        ``session_id``, one transcript). This kills the interactive worker via
        :meth:`exit` (which preserves ``shell_id`` + ``session_id`` + transcript)
        and flips ``visible=False`` + ``pty_mode=False`` so the next :meth:`prompt`
        runs headless and resumes the very same session, and a reload stays
        headless. ``exit()`` alone can't reset ``visible`` — a plain ``restart``
        (exit+start) must keep it True — so the reset lives here, the explicit
        mode-switch. The mid-turn guard is enforced by the caller
        (:meth:`switch_mode`) so two workers never share the transcript.

        Ending the PTY and saving the new transport are one step under the
        per-process ``_OPEN_LOCKS`` lock, the one every PTY start takes: between
        the two the row still says PTY over a dead worker, which is exactly what
        the recovery watchdog brings back.
        """
        async with keyed_loop_lock(_OPEN_LOCKS, str(self.id)):
            return await self._end_pty_for_cli()

    async def _end_pty_for_cli(self) -> ApiSuccessResponse | ApiFailResponse:
        if self.shell_id:
            try:
                exit_result = await self.exit() if await self.is_running() else None
            except Exception as e:
                # Switching to chat: a PTY that's already dead IS the desired end
                # state. Asking whether the worker runs, and exit() itself, both
                # raise (e.g. "PTY session is not alive") when the worker died
                # mid-session or ended on its own and took the PTY along (a Ctrl-C,
                # a crashed TUI, an `exit`) — that must not 500 the switch. Treat
                # it as already-exited and continue headless.
                logger.info("switch→cli: nothing to exit, PTY already gone: %s", e)
                exit_result = None
            if isinstance(exit_result, ApiFailResponse) and "No active shell" not in exit_result.message:
                return exit_result
        # Reload so the visible reset rides on the row exit() just saved (status,
        # context_data) rather than overwriting it from a stale snapshot.
        fresh = await AgenticProcess.get_by_id(self.id) or self
        fresh.visible = False
        if fresh.pty_mode:
            fresh._forget_broadcast_on_transport_change()
        # Persist the durable transport intent so a reload keeps this session
        # headless (the loader reads ``pty_mode`` to decide whether to attach a PTY).
        fresh.pty_mode = False
        await fresh.save()
        return ApiSuccessResponse(
            data={
                "id": fresh.id,
                "status": fresh.status,
                "visible": fresh.visible,
                "pty_mode": fresh.pty_mode,
                "session_id": fresh.session_id,
            }
        )

    async def _reject_if_turn_in_flight(self) -> ApiFailResponse | None:
        """409 when a turn is in flight (``is_turn_busy``), else ``None``.

        Spawning or tearing down a worker mid-turn would put two workers on one
        transcript (or drop the in-flight turn), so ``switch-mode`` (both
        directions) and ``restart`` reject while busy. Keys on the SAME
        :func:`is_turn_busy` predicate the frontend toggle gate and the wire
        ``busy`` status derive from (the old lock-only check missed a
        native-xterm turn, which holds no lock, letting a mid-turn switch through).

        The saved status can still read idle here: a headless turn broadcasts its
        end from inside its task, before the task's tail is done, and a short PTY
        turn can start and end between two flushes. A client that asked on that
        idle answer retries on its next busy→idle edge — so the refusal broadcasts
        the start edge it missed, and the turn's own end then gives that edge.
        """
        if is_turn_busy(self):
            current = self.fetch_worker_status()
            if current is not WorkerStatus.PENDING_USER and not ss.is_working(self.status):
                await self._broadcast_turn_started(current)
                if not is_turn_busy(self):  # it ended while that was written: give the end edge too
                    await self.settle_ended_turn()
            return ApiFailResponse(
                message="a turn is in flight",
                status_code=409,
            )
        return None

    @action.post(action_name="switch-mode")
    async def switch_mode(self) -> ApiSuccessResponse | ApiFailResponse:
        """Transport switch — the ONE seam both directions take. Body is
        ``SwitchModeBody``, a union tagged on ``mode``: ``cli`` kills the PTY and
        goes headless, ``interactive`` spawns it and may pin a ``theme``. Same
        logical session either way; 409 mid-turn in both, so two workers never
        share the transcript. INTERACTIVE returns ``_build_open_payload``, so the
        client attaches off this response instead of the unguarded ``open``.
        """
        request_info = get_current_request_info()
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        try:
            switch = parse_switch_mode_body(body)
        except SwitchModeBodyError as exc:
            return ApiFailResponse(message=str(exc))
        # Both directions: spawning or killing a worker mid-turn would put two
        # workers on one transcript.
        if (resp := await self._reject_if_turn_in_flight()) is not None:
            return resp
        if isinstance(switch, SwitchToCliBody):
            # Leaving the PTY kills its background work (a background shell, a
            # subagent) along with it. The turn has ended, so ``busy`` is False —
            # wait for the work's own task-notification instead. Work launched by
            # an earlier worker died with it and is never notified, so only this
            # worker's launches count.
            if (
                self.pty_mode
                and (path := self.transcript_path)
                and await asyncio.to_thread(running_background_tasks, path, self._worker_started_at())
            ):
                return ApiFailResponse(message=BACKGROUND_TASKS_RUNNING, status_code=409)
            return await self._enter_cli_mode()
        # A print-mode worker parked on background work still has the session open: a
        # terminal started now would resume the same session beside it. The same wait
        # as the other direction — the work, not the turn, is what is still running. One that
        # only waits for the session's title is ended by ``start_pty``.
        if prompt_worker_has_background_work(self.id):
            return ApiFailResponse(message=BACKGROUND_TASKS_RUNNING, status_code=409)
        # INTERACTIVE: locked start_pty (not _perform_open) so a watchdog race
        # can't double-spawn. Connection id is the one request-scoped value the
        # body cannot carry — ``_http_open`` picks it up the same way.
        if request_info and request_info.request_connection_id:
            self.connection_id = request_info.request_connection_id
        return await self.start_pty(instruction=None, visible=True, retry=True, terminal_theme=switch.theme)

    @action.post(action_name="restart")
    async def http_restart(self) -> ApiSuccessResponse | ApiFailResponse:
        """exit() + start_pty(). Shell entity is preserved and reused.

        Restart is always an explicit user/worker request, so it carries
        ``retry=True`` — a ``start_failure`` latch never blocks it. Rejected
        mid-turn (409): tearing the worker down while a prompt turn is in flight
        would drop the in-flight turn.
        """
        if self.hub_route:
            return self._remote_refusal("restart")
        if (resp := await self._reject_if_turn_in_flight()) is not None:
            return resp
        exit_result = await self.exit()
        if isinstance(exit_result, ApiFailResponse) and "No active shell" not in exit_result.message:
            return exit_result
        return await self.start_pty(retry=True)

    @action.post(action_name="resolve_launch_failure")
    async def http_resolve_launch_failure(self) -> ApiSuccessResponse | ApiFailResponse:
        """The launch card's button: driver fix, clear the latch, relaunch (headless: the next prompt does)."""
        fix = (await _read_json_body()).get("fix", "retry")
        if fix in SERVER_FIXES and self.driver.launch_screen is not None:
            folder = self.workdir or ((self.launch_failure or {}).get("facts") or {}).get("folder")
            await self.driver.launch_screen.apply_launch_fix(fix, folder)
        blocked = self.launch_blocked()
        self.clear_launch_failure()
        await self.save()
        if not self.pty_mode:
            return ApiSuccessResponse(data={"fix": fix, "relaunched": False})
        if blocked:
            await self.exit()
        result = await self.start_pty(retry=True)
        if not isinstance(result, ApiFailResponse):
            # A server-side relaunch: tell the open terminal to re-attach to the new PTY, as self-restart does.
            await self.emit_entity_event("worker.restarted", result.data or {})
            result = ApiSuccessResponse(data={"fix": fix, "relaunched": True})
        return result

    @action.post(action_name="self-restart")
    async def http_self_restart(self) -> ApiSuccessResponse:
        """Detached restart — safe to call from *inside* the running worker.

        The intended caller is the worker itself: ``flow process restart`` run
        from within a session, e.g. to pick up a newly-installed MCP server.
        The catch is that the calling CLI process is a **child** of the worker
        this restart is about to kill (``exit()`` SIGTERMs the worker and all
        its descendants). Doing the exit()+start_pty() inline would therefore
        tear down the HTTP client mid-request, and — depending on the ASGI
        server's disconnect semantics — could even cancel this handler before
        ``start_pty()`` runs, leaving the process stuck STOPPED.

        So we don't restart inline. We schedule the work on the server event
        loop and return immediately: the ``{"scheduled": true}`` response
        reaches the about-to-die caller, and the restart runs to completion
        independently of the dropped client connection.

        Unlike the UI ``restart`` button (whose frontend emits its own local
        ``'restarted'`` event to re-attach the terminal), a server-initiated
        restart has no client-side signal. So once the fresh PTY is up we emit
        the ``worker.restarted`` entity event over the WS watcher channel; the
        frontend bridges it back to the same terminal re-attach path.
        """
        if self.hub_route:
            return self._remote_refusal("self-restart")
        process_id = self.id

        async def _run() -> None:
            try:
                # Let the HTTP response flush before we kill the worker (and,
                # with it, the CLI child that is waiting on that response).
                await asyncio.sleep(_SELF_RESTART_GRACE_S)
                proc = await AgenticProcess.get_by_id(process_id)
                if proc is None:
                    logger.warning("self-restart: process %s vanished before restart", process_id)
                    return
                result = await proc.http_restart()
                if isinstance(result, ApiSuccessResponse):
                    # Tell every WS watcher (the UI terminal) to re-attach to
                    # the freshly-spawned PTY. Payload mirrors the open payload
                    # (pty_id / shell_id / worker_pid) for clients that want it.
                    await proc.emit_entity_event("worker.restarted", result.data or {})
                else:
                    logger.error(
                        "self-restart: restart failed for %s: %s",
                        process_id,
                        getattr(result, "message", "?"),
                    )
            except Exception:
                logger.exception("self-restart: background restart failed for %s", process_id)

        task = asyncio.create_task(_run(), name=f"self-restart-{self.id[:8]}")
        _DETACHED_TASKS.add(task)
        task.add_done_callback(_DETACHED_TASKS.discard)

        return ApiSuccessResponse(data={"scheduled": True, "id": self.id, "status": self.status})

    def _should_preassign_session_id(self) -> bool:
        """Whether to mint a provisional session id for this vendor.

        Codex and opencode mint their own ids and reject a foreign one, so a
        FlowPad uuid would be a phantom no vendor store has heard of; they omit
        the trait, hence the defensive read. One method, not the same
        expression twice, so the open path and the prompt path cannot drift
        apart again — which they had.
        """
        if self.session_id:
            return False
        return bool(getattr(self.driver, "preassign_interactive_session_id", False))

    def _bind_project_id(self, project_id: str) -> bool:
        """Polite bind: set ``project_id`` (honouring the freeze) and append
        the matching Project TypeId on success.

        Returns ``True`` if the binding landed, ``False`` if the freeze
        refused the write. Callers that need to write through the freeze
        (e.g. project-recovery, where the new id is known-correct) must
        use ``_force_rebind_project_id`` instead.
        """
        self.project_id = project_id
        if self.project_id != project_id:
            return False  # write was refused by the binding-freeze guard
        self.add_shared_context_entities(TypeId(type=BuiltinEntityType.PROJECT.value, id=project_id), via="static")
        return True

    def _force_rebind_project_id(self, project_id: str) -> None:
        """Bypass the binding-freeze and set ``project_id`` unconditionally.

        Use only when the caller has confirmed the new id is correct
        (e.g. ``Project.recover_by_path`` resurrected the dangling FK and
        the new Project entity is the canonical replacement). Also appends
        the matching Project TypeId to shared context.
        """
        object.__setattr__(self, "project_id", project_id)
        self.add_shared_context_entities(TypeId(type=BuiltinEntityType.PROJECT.value, id=project_id), via="static")

    def _force_rebind_workdir(self, workdir: str) -> None:
        """Bypass the binding-freeze and set ``workdir`` unconditionally.

        Use only when the caller has confirmed the new path is correct
        (e.g. the on-disk transcript moved). Most heal/upsert paths must
        leave ``workdir`` alone on session-bound processes — see the freeze
        comment at the top of this class.
        """
        object.__setattr__(self, "workdir", workdir)

    # NOTE: per-subclass project-id projection that used to live here moved
    # to ``Entity.get_implicit_private_context_entities`` in the base. Every
    # entity with ``project_id`` set now gets the project chip in its
    # private context for free — including AgenticProcess. Override
    # ``get_implicit_private_context_entities`` here if AP wants to add
    # more implicit chips (e.g. ``collaboration_room_id`` → room chip).

    def get_implicit_private_context_entities(self) -> List[TypeId]:
        """Project the owned shell into private context (the reverse of
        Shell projecting its ``process_id``). Derived from the ``shell_id``
        field so the process and its shell carry each other as lineage chips,
        both directions."""
        from flow_sdk.api.api_types.identifier import is_valid_entity_id  # noqa: PLC0415

        refs = super().get_implicit_private_context_entities()
        # Guard the id (see Shell.get_implicit_private_context_entities): a
        # malformed shell_id must skip the chip during serialization, not raise.
        if is_valid_entity_id(self.shell_id):
            refs.append(TypeId(type=BuiltinEntityType.SHELL.value, id=self.shell_id))
        # collaboration_room_id → room chip: a process executed in a shared
        # collaboration room carries the room as a lineage chip, so an executed
        # prompt surfaces an openable "room" chip on its run.
        if is_valid_entity_id(self.collaboration_room_id):
            refs.append(TypeId(type=BuiltinEntityType.COLLABORATION_ROOM.value, id=self.collaboration_room_id))
        # The automation that started it. Never in the shared context: there it says the session BUILT the
        # automation (`madeAutomation` in the UI) or set it as its callback (`Trigger.link_process`).
        lineage = (self.context_data or {}).get("automation")
        rule = lineage.get("trigger_id") if isinstance(lineage, dict) else None
        if is_valid_entity_id(rule):
            refs.append(TypeId(type=BuiltinEntityType.TRIGGER.value, id=rule))
        return refs

    @action.post(action_name="recover-project")
    async def recover_project_action(self) -> ApiSuccessResponse | ApiFailResponse:
        """Re-attach this process to a Project derived from its ``workdir``.

        Used when ``self.project_id`` points at a deleted project (dangling FK).
        Walks the 3-phase recovery in ``Project.recover_by_path`` and writes the
        resolved id back onto this process. Returns the recovered Project so the
        frontend can drop it into the entity cache without an extra fetch.
        """
        try:
            from flow_sdk.builtin.project import Project

            if not self.workdir:
                return ApiFailResponse(message="Process has no workdir; cannot recover project")
            project = await Project.recover_by_path(self.workdir)
            if not project:
                return ApiFailResponse(message=f"Could not recover a project for {self.workdir}")
            # Recovery legitimately replaces a dangling FK with the canonical
            # Project — bypass the freeze so session-bound processes (the only
            # ones that ever need recovery) actually move.
            self._force_rebind_project_id(project.id)
            await self.save()
            return ApiSuccessResponse(data={"project": project.model_dump(mode="json")})
        except Exception as e:
            logger.exception("AgenticProcess %s recover_project_action error: %s", self.id, e)
            return ApiFailResponse(message=str(e))

    async def pair_analysis_context(self, owner=None) -> bool:
        """Pair an ANALYSIS-kind process with the entity it analyzes.

        The analyzed entity is whatever ``target_typeid_str`` points at
        (normally the analyzed AgenticProcess). Pairing means: this process
        becomes the target's child (``parent_type_id``) and each carries the
        other in its private context. No-op (False) when the target is not an
        entity-form typeid (surface-scoped targets like
        ``claude_session/<sid>``) or cannot be loaded — a missing target must
        never block a launch.
        """
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415
        from flow_sdk.fs_store.type_id import TypeId as _TypeId  # noqa: PLC0415

        if not self.target_typeid_str:
            return False
        try:
            tid = _TypeId(self.target_typeid_str)
        except Exception:
            return False
        cls = SchemaRegistry.get_entity_cls(tid.type)
        if cls is None or not tid.id:
            return False
        target = await cls.get_by_id(tid.id)
        if target is None:
            return False
        self.parent_type_id = str(tid)
        self.add_private_context_entities(tid)
        await self.save(owner)
        target.add_private_context_entities(self.typeid)
        await target.save(owner)
        return True

    @action.post(action_name="fork")
    async def fork_action(self) -> ApiSuccessResponse | ApiFailResponse:
        """Create a sibling process that shares this session's conversation history.

        Uses the parent provider's native fork command.
        Returns the new AgenticProcess entity data so the caller can open it.
        `visible` (bool, default False) controls whether the new process appears in the tabs view.
        """
        try:
            request_info = get_current_request_info()
            body = await request_info.get_post_data() if request_info else {}
            visible = bool((body or {}).get("visible", False))
            owner = request_info.someone_typeid if request_info else None

            new_proc = await self.forked(visible=visible, owner=owner)
            return ApiSuccessResponse(data={"id": new_proc.id, "type": new_proc.type})
        except Exception as e:
            logger.exception("AgenticProcess %s fork_action error: %s", self.id, e)
            return ApiFailResponse(message=str(e))

    async def forked(self, *, visible: bool = False, owner: Any = None) -> "AgenticProcess":
        """A saved sibling that starts from this session's history (the provider's own fork). It takes
        the history and the context, never the callbacks: those keep calling this session."""
        from flow_sdk.builtin.agent_run import held_harness  # noqa: PLC0415

        # The fork establishes its own name from its prompt/provider evidence.
        new_proc = AgenticProcess.fork(
            session_id=self.session_id,
            workdir=self.workdir,
            worker_type=self.worker_type,
            cli_config=self.cli_config,
            context_data=held_harness(self),
            project_id=self.project_id,
            visible=visible,
            # A chat (headless) fork stays headless: its first prompt boots the
            # forked worker through ``headless_prompt`` instead of a PTY.
            pty_mode=self.pty_mode,
            # Its parent's own forks and forwards are the parent's, not the fork's.
            shared_context_entities=[t for t in self.shared_context_entities or [] if t.type != self.type],
            name=None,
        )
        await self.link_session(new_proc, SessionRelation.FORK, owner)
        return new_proc

    async def link_session(self, other: "AgenticProcess", relation: SessionRelation, owner: Any = None) -> None:
        """Hold ``other`` as ``relation`` and have it hold this session as the reverse, both saved: the two
        sides of one link in shared context (what the session header's sessions list reads)."""
        for holder, held, what in ((other, self, relation.reverse), (self, other, relation)):
            link = SessionLinkContextData(relation=what).model_dump(mode="json")
            if holder.add_shared_context_entities(held.typeid, data=link):
                await holder.save(owner)

    async def wait(
        self,
        timeout: float | None = None,
        *,
        on_status: "Callable[[Any], None] | None" = None,
    ) -> None:
        """Block until the TURN has ended: the worker is terminal (complete / error /
        interrupted) AND it no longer holds this process's turn slot (``is_turn_busy``).

        Terminal alone is not enough. On a process that already took a turn the
        status IS terminal before the next turn starts, so a continued turn was
        "waited for" before it ran — and read the previous turn's reply as its
        own. Holding out for the slot also means the NEXT turn is admitted
        rather than refused as in flight.

        Local headless task completion wakes the waiter immediately. Status updates and
        PTY/remote turns poll every 2s, or the driver's shorter interval. Raises
        TimeoutError if timeout elapses first.

        ``on_status`` observes the status this loop ALREADY reads on every
        iteration. It exists so a caller that blocks here for up to half an hour
        — a wizard step running an agent — can say what is happening instead of
        showing a frozen row. It adds no second loop and no new wait budget: it
        is called from this poll, at this interval, and an observer that raises
        is logged and ignored, because reporting must never fail the work.
        """
        deadline = (time.monotonic() + timeout) if timeout else None
        while True:
            worker_status = self.fetch_worker_status()
            if on_status is not None:
                try:
                    on_status(worker_status)
                except Exception:  # noqa: BLE001
                    logger.debug("wait() status observer failed", exc_info=True)
            # A worker that was killed leaves its transcript mid-turn for good: the row says how it ended.
            over = is_turn_over(worker_status) or ss.is_interrupted(self.status)
            if over and not is_turn_busy(self, worker_status):
                return
            if ss.is_session_error(self.status):
                return
            if deadline and time.monotonic() > deadline:
                raise TimeoutError(f"Process did not reach terminal state within {timeout}s")
            interval = min(2.0, float(getattr(self.driver, "transcript_poll_seconds", 2.0)))
            if deadline is not None:
                interval = min(interval, max(0.0, deadline - time.monotonic()))
            turn = _PROMPT_TASKS.get(str(self.id))
            if turn is not None and not turn.done():
                # Wake on the turn's final writes, without cancelling it when this
                # observer times out or is cancelled. PTY/remote turns still poll.
                await asyncio.wait({turn}, timeout=interval)
            else:
                await asyncio.sleep(interval)

    async def waitForIdle(self, timeout: float | None = None) -> None:
        """Block until the worker is ready for input (``is_ready_for_input(self)``).

        Polling interval: 2s. Raises TimeoutError if timeout elapses first.
        """
        deadline = (time.monotonic() + timeout) if timeout else None
        while True:
            if is_ready_for_input(self):
                return
            if deadline and time.monotonic() > deadline:
                raise TimeoutError(f"Process did not reach idle state within {timeout}s")
            await asyncio.sleep(2.0)

    # ── Prompt queue ──────────────────────────────────────────────────────────

    def _record_dir(self) -> "Path":
        """This process's record folder (deterministic from type+id)."""
        from flow_sdk.fs_store.record_paths import shadow_dir_for

        return shadow_dir_for("agentic_process", self.id)

    @property
    def queue(self) -> "PromptQueue":
        """The process's file-backed FIFO prompt queue (``prompt_queue.json``)."""
        from flow_sdk.builtin.agentic_process.prompt_queue import PromptQueue

        return PromptQueue(FSRef(self._record_dir() / "prompt_queue.json"))

    def _queue_state(self) -> dict:
        """Queue state for entity payloads — never raises (a serializer
        exception would poison the whole entity dump)."""
        try:
            return self.queue.read()
        except Exception:
            return {"enabled": True, "entries": []}

    def _queue_ready(self, worker_status: "WorkerStatus | None") -> bool:
        """Drain-local readiness — superset of ``is_ready_for_input`` that also
        admits (a) a PENDING_USER worker and (b) a cold (startable) **headless**
        AP for its FIRST prompt.

        ``worker_status`` is the transcript status the caller already resolved
        (``_maybe_drain_queue`` reads the tail once and reuses it here and in
        its not-ready log line — a second tail-read per drain check is waste).

        (a) ``is_ready_for_input`` (truth-tabled, intentionally left untouched)
        only admits IDLE/COMPLETE/INTERRUPTED. ``PENDING_USER`` — a completed
        turn waiting at its prompt for the next user message — is exactly when a
        queued follow-up should be fed: the PTY is alive and idle. Admit it here
        (drain-local) so adding a prompt while the agent sits idle injects it,
        instead of silently parking until some other event fires. ``prompt()``
        relaunches if the PTY has since died, so this is safe either way.

        (b) Cold start via the drain is **headless-only** — gated on the
        transport (``pty_mode``), NOT on tab-visibility. A headless first prompt
        (``pty_mode=False``) boots the worker *with* it through
        ``headless_prompt`` — deterministic, no PTY. A PTY session
        (``pty_mode=True``) is booted by its dock loader's ``start()`` instead,
        whose fresh-spawn path pops the queue head as the launch arg (see
        ``_perform_open``). If the drain ALSO cold-started a PTY process it would
        race the loader into an empty boot and lose the popped head (the original
        "lost first prompt" bug). So the drain withholds cold-start from PTY
        (``pty_mode``) processes.
        """
        if ss.family(self.status) == "waiting":
            return False  # the agent asked: a queued prompt is held, never sent as the answer
        if self._deployment_in_standby():
            return False  # its code is being changed: ``Deployment.stand_by`` drains the queue when that is over
        if is_ready_for_input(self, worker_status=worker_status):
            return True
        return not self.pty_mode and not getattr(self, "_turn_in_flight", False) and ss.is_startable(self.status)

    def _deployment_in_standby(self) -> bool:
        from flow_sdk.builtin.deployment_process import in_standby  # noqa: PLC0415

        return bool(self.deployment_id) and in_standby(str(self.deployment_id))

    def _schedule_queue_drain(self, source: str) -> None:
        """Fire-and-forget a drain attempt; never block the caller."""
        if self.hub_route:
            return  # the queue lives with the worker, on the deployment machine
        try:
            # Common-case skip: a process that never enqueued has no queue
            # file — don't pay the drain's lock + JSON read + drain_check log
            # append on every turn end.
            if not self.queue.exists():
                return
        except Exception:
            pass
        try:
            task = asyncio.create_task(self._maybe_drain_queue(source))
        except RuntimeError:
            return  # no running loop (sync context) — nothing to drain into
        task.add_done_callback(lambda t: self._log_drain_task_exc(t, source))

    async def settle_ended_turn(self) -> None:
        """Once a prompted turn's task no longer counts as a turn in flight: look at the worker again.

        A transcript flush that landed while the task was still closing read the finished turn as
        running and put the saved status back to working — and no later event looks again, so the
        session stayed "working" with no worker. The stored row is followed, not this instance:
        this one still holds the status it wrote itself.
        """
        stored = await type(self).get_by_id(self.id)
        if stored is not None:
            await stored.follow_worker()
        await (stored or self).notify_updated()

    async def end_headless_turn(self, log_prefix: str) -> None:
        """Shared tail of every headless turn's ``_run_turn`` finally — both the
        driver background turns and the ``_http_prompt`` streaming (UI chat)
        turn end here.

        Clears the ``_turn_in_flight`` override BEFORE the terminal
        ``notify_updated`` so the broadcast carries the real JSONL-derived
        ``worker_status=COMPLETE`` projection (``save()`` alone short-circuits
        because no real entity field changed) — that's what flips
        ``proc.output()`` consumers out of their wait loop. Then schedules a
        queue drain on this completion edge: headless ``prompt()`` returns at
        SCHEDULING time, so the chain drain in ``_maybe_drain_queue`` fires
        while the turn is still in flight and bails ``not_ready``; this edge is
        what actually advances a multi-entry queue (VIBE-005).
        """
        object.__setattr__(self, "_turn_in_flight", False)
        try:
            await self.follow_worker(ended=True)  # how the turn ended, onto the saved status
            await self.notify_updated()
        except Exception:
            logger.exception("%s: terminal notify_updated failed", log_prefix)
        # Push-reindex the files this headless turn wrote/edited (see
        # _schedule_turn_end_reindex — transcript-tail sourced, fire-and-forget).
        # The tail is read from the streamer's copy, which only advances on a file
        # event — under load it still lacks the turn's last entries here (seen:
        # read 303608 of 309349 bytes), and the idle status just broadcast means
        # no later flush edge rescans them. Catch the copy up to the file first.
        if self._transcript_streamer() is not None:
            try:
                await self._caught_up_transcript(whole=False)
            except Exception:
                logger.debug("%s: transcript catch-up before reindex failed", log_prefix, exc_info=True)
        self._schedule_turn_end_reindex("headless")
        # Turn-end default-name stamp — a headless turn never reaches the PTY
        # flush seam, so this tail is its only chance to name itself.
        try:
            await self.stamp_default_name()
        except Exception:
            logger.debug("%s: default-name stamp failed", log_prefix, exc_info=True)
        try:
            self._schedule_queue_drain("complete")
        except Exception:
            logger.debug("%s: completion drain schedule failed", log_prefix, exc_info=True)

    def _log_drain_task_exc(self, task: "asyncio.Task", source: str) -> None:
        exc = None if task.cancelled() else task.exception()
        if exc is not None:
            try:
                self.queue.log("error", source, error=f"drain task: {exc!r}")
            except Exception:
                pass

    def _requeue_undelivered(
        self,
        head: dict | None,
        *,
        reason: str = "boot failed; re-queued",
        source: str = "launch-requeue",
        first: bool = False,
    ) -> None:
        """Put a consumed prompt back when it never reached the worker.

        Both paths that consume the queue head — the launch pop and the drain —
        persist the removal BEFORE attempting delivery, so from that moment the
        prompt exists only in the caller's local. If delivery does not happen,
        this is the only thing standing between a refusal and a silently
        destroyed user prompt.

        Re-queues at the TAIL, which can reorder against prompts added while
        the failed delivery was in flight. Losing FIFO position is strictly
        better than losing the prompt. ``first`` puts it at the head: a first
        prompt that was still waiting to be typed.

        Best-effort — a re-queue failure must not mask the original error.
        """
        if not head:
            return
        try:
            self.queue.log("error", source, entry_id=head.get("id"), error=reason)
            self.queue.enqueue(str(head.get("prompt", "")), source=source, first=first)
        except Exception:
            pass

    async def _maybe_drain_queue(self, source: str) -> None:
        """Inject the FIFO head into the worker iff enabled + non-empty + ready.

        One entry per call. Pop-persists the head BEFORE injecting so a re-fired
        ready edge can never re-inject it. Runs under a per-process lock.
        """
        if self.hub_route:
            return  # never inject or cold-start a route row: its worker is elsewhere
        q = self.queue
        async with keyed_loop_lock(_QUEUE_LOCKS, str(self.id)):
            state = q.read()
            if not state.get("enabled", True) or not state.get("entries"):
                q.log("drain_check", source, reason="empty_or_disabled")
                return
            # One transcript tail-read per drain check, shared by the readiness
            # gate and the not-ready log line.
            resolved = self.fetch_worker_status() if ss.worker_up(self.status) else None
            if not self._queue_ready(resolved):
                q.log(
                    "drain_check",
                    source,
                    reason="not_ready",
                    status=self.status,
                    worker_status=str(resolved or ""),
                )
                return
            q.log("drain_check", source, reason="ok")
            head = q.pop_turn(source=source)  # persists removal + logs "pop"
            if head is None:
                return
            q.log("inject", source, entry_id=head.get("id"), prompt=str(head.get("prompt", ""))[:200])
            try:
                await self.notify_updated()
            except Exception:
                pass
        # Release the lock BEFORE prompt() — it may run start_pty (long) and is
        # itself serialized by _PROMPT_LOCKS / _OPEN_LOCKS.
        try:
            result = await self.send_turn(head["prompt"])
            # A turn that was not taken — one already in flight, or a relaunch
            # that could not start — is a returned ``NOT_YET``. The head is
            # already popped, so an unchecked refusal destroyed the user's prompt
            # AND logged it as delivered. Put it back and say what happened.
            if not result.ok:
                self._requeue_undelivered(
                    head,
                    reason=f"refused: {result.detail}",
                    source="drain-requeue",
                )
            else:
                q.log("injected", source, entry_id=head.get("id"))
        except Exception as e:  # noqa: BLE001 — already popped; put it back
            self._requeue_undelivered(head, reason=f"error: {e}", source="drain-requeue")
        finally:
            # Chain the drain: this turn just completed and freed the worker, so
            # run the next queued item NOW. Without this, a prompt enqueued WHILE
            # this turn was in flight (the drain skipped it as not-ready) stalls
            # until some later external submit — turns submitted faster than they
            # run (slow codex/copilot) pile up undrained. One drain per completed
            # turn keeps the queue aligned with output/turn completion.
            # Not into a terminal: what was just typed has not reached its transcript, so the worker
            # still reads idle and the next entry would be typed on top of it. Its ready edge drains.
            try:
                if not self.queue.is_empty and not self.pty_mode:
                    self._schedule_queue_drain("chain")
            except Exception:
                pass

    @action.post(action_name="enqueue")
    async def _enqueue_action(self) -> ApiSuccessResponse | ApiFailResponse:
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        prompt = (body.get("prompt") or "").strip()
        if not prompt:
            return ApiFailResponse(message="prompt is required")
        if self.hub_route:
            return await self._relay_json("enqueue", body=body)
        await self._enqueue(prompt, source=str(body.get("source") or "ui"))
        return ApiSuccessResponse(data=self.queue.read())

    async def _enqueue(self, prompt: str, *, source: str) -> dict:
        """Queue *prompt* behind the running turn: persist it, tell watchers, and arm the drain."""
        entry = self.queue.enqueue(prompt, source=source)
        await self.notify_updated()
        self._schedule_queue_drain("enqueue")
        return entry

    async def call_back(self, prompt: str, **when: Any) -> Any:
        """Set a callback into this session (``Trigger.call_back``): ``at=<time>`` once, or
        ``every='10m'`` with ``times`` / ``until``."""
        from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

        return await Trigger.call_back(self, prompt, **when)

    async def callbacks(self) -> list:
        """The callbacks this session set that still wait — a time, a repeat, a reply — read from the
        stored row, so a rule linked after this instance was loaded is counted."""
        from flow_sdk.builtin.trigger import pending_callbacks  # noqa: PLC0415

        return await pending_callbacks(await type(self).get_by_id(self.id) or self)

    async def deliver_when_idle(self, prompt: str, *, source: str, trigger: Any = None) -> "PromptResult":
        """Hand *prompt* to this session whatever it is doing: bring its tab back, queue the prompt
        (the queue injects it at the next idle edge), and start the session when it is stopped.

        The answer is ADMISSION — the turn runs later. A stopped terminal session is started here
        because the queue's drain never cold-starts one; its relaunch takes the queue head as its
        launch prompt. A paused queue keeps the prompt, visibly, until a person resumes it."""
        from flow_sdk.builtin.tab import reopen_process_tab  # noqa: PLC0415
        from flow_sdk.schema.data_spec.returned_value_spec import PromptResult  # noqa: PLC0415

        executor = str(self.typeid)
        from flow_sdk.builtin.agentic_process.prompt_queue import CALLBACK_SOURCE  # noqa: PLC0415

        if source == CALLBACK_SOURCE and trigger is not None and await self.is_detached():
            # A worker still runs this session with no terminal: a trigger does not end it on its own.
            # The run is missed, said in the rule's Automations conversation with Run now (which does).
            from flow_sdk.app.automation_message import report_missed  # noqa: PLC0415

            await report_missed(trigger, DETACHED_REASON, due=getattr(trigger, "next_run", None))
            return PromptResult.not_yet(DETACHED_REASON, ran=False, executor=executor)
        rule = str(trigger.typeid) if trigger is not None else source
        with caused_by(actor="system", trigger="callback", source=rule, why=prompt):
            reopened = await reopen_process_tab(self)
        if reopened and not self.visible:
            self.visible = True
            await self.save()
        if not self.pty_mode or self.hub_route or await self.is_running():
            await self._enqueue(prompt, source=source)
        else:
            # A stopped terminal session has ONE starter: queued without arming the drain, so the
            # launch below is what takes the head. A drain racing it would start the session too,
            # and the loser's prompt is dropped by the reattach.
            self.queue.enqueue(prompt, source=source)
            await self.notify_updated()
            started = await self.start_pty() if self.queue.enabled else None
            if isinstance(started, ApiFailResponse):
                return PromptResult.not_yet(
                    started.message or "The session could not be started.", ran=False, executor=executor
                )
        return PromptResult.satisfied("Queued for the session.", executor=executor, value_present=False)

    @action.get(action_name="scheduled-prompts")
    async def _scheduled_prompts_action(self) -> ApiSuccessResponse | ApiFailResponse:
        """GET /graph/agentic_process/<id>/scheduled-prompts — the callbacks this session has waiting."""
        from flow_sdk.automations import lifecycle  # noqa: PLC0415
        from flow_sdk.builtin.trigger import pending_callbacks  # noqa: PLC0415

        def _row(t) -> dict:
            repeats = t.sched_trigger_type in ("interval", "cron")
            return {
                "id": t.id,
                "name": t.name,
                "prompt": next((a.prompt for a in t.actions if a.prompt), ""),
                "status": lifecycle.status(t),
                "runs": int(t.counter or 0),
                "max_runs": lifecycle.run_limit(t),
                "next": t.next_run.isoformat() if t.next_run else None,
                "until": t.expires_at.isoformat() if t.expires_at else None,
                **({"every": t.expr} if repeats else {"at": t.expr} if t.sched_trigger_type == "date" else {}),
                **({"awaits_reply": t.awaits_reply} if t.awaits_reply else {}),
            }

        return ApiSuccessResponse(data=[_row(t) for t in await pending_callbacks(self)])

    @action.post(action_name="drain-queue")
    async def _drain_queue_action(self) -> ApiSuccessResponse | ApiFailResponse:
        """Kick a drain without adding a prompt (unlike ``set-queue-enabled``, touches
        nothing else). Idempotent: an empty or busy queue is a no-op."""
        if self.hub_route:
            return self._remote_refusal("drain-queue")
        self._schedule_queue_drain("ui")
        return ApiSuccessResponse(data=self.queue.read())

    @action.post(action_name="dequeue")
    async def _dequeue_action(self) -> ApiSuccessResponse | ApiFailResponse:
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        ident = body.get("id", body.get("index"))
        if ident is None:
            return ApiFailResponse(message="id or index is required")
        if self.hub_route:
            return await self._relay_json("dequeue", body=body)
        self.queue.dequeue(ident)
        await self.notify_updated()
        return ApiSuccessResponse(data=self.queue.read())

    @action.post(action_name="clear-queue")
    async def _clear_queue_action(self) -> ApiSuccessResponse | ApiFailResponse:
        if self.hub_route:
            return await self._relay_json("clear-queue", body={})
        self.queue.clear()
        await self.notify_updated()
        return ApiSuccessResponse(data=self.queue.read())

    @action.post(action_name="set-queue-enabled")
    async def _set_queue_enabled_action(self) -> ApiSuccessResponse | ApiFailResponse:
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        enabled = bool(body.get("enabled", True))
        if self.hub_route:
            return await self._relay_json("set-queue-enabled", body=body)
        self.queue.set_enabled(enabled)
        await self.notify_updated()
        if enabled:
            self._schedule_queue_drain("enable")
        return ApiSuccessResponse(data=self.queue.read())

    @action.post(action_name="set-visible")
    async def _set_visible_action(self) -> ApiSuccessResponse | ApiFailResponse:
        """Set ONLY tab-visibility (``visible``) — decoupled from transport.

        ``visible`` answers "is this process shown as a terminal tab"; it does
        NOT select the execution transport. The transport is ``pty_mode``
        (PTY ⇄ headless), which ``_http_prompt`` routes on. This setter lets the
        UI show/hide the tab without touching ``pty_mode``, killing the worker,
        or flipping the session between PTY and headless. Idempotent; broadcasts
        the entity update so watchers (SDK ``watch()``) observe the new value.
        """
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        visible = bool(body.get("visible", False))
        if self.visible != visible:
            self.visible = visible
            await self.save()
            await self.notify_updated()
        return ApiSuccessResponse(data={"id": self.id, "visible": self.visible})

    @action.post(action_name="rename")
    async def _rename_action(self) -> ApiSuccessResponse | ApiFailResponse:
        """POST /graph/agentic_process/<id>/rename {name} — user rename from outside
        the tab strip. The shared naming transaction pins the process and
        updates its linked tabs before publishing."""
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            return ApiFailResponse(message="rename: name is required")
        await self.rename(name)
        return ApiSuccessResponse(data={"id": self.id, "name": self.name})

    # ── Web app artifacts + Show (display focus) ─────────────────────────────

    async def _resolve_webapp_project(self):
        """Best-effort project for app artifacts owned by this process."""
        from flow_sdk.builtin.project import Project  # noqa: PLC0415

        project = await Project.get_by_id(self.project_id) if self.project_id else None
        if project is None:
            project = await Project.get_ancestor(self.typeid)
        if project is None and self.workdir:
            project = await Project.recover_by_path(self.workdir)
        if project is not None and self.project_id != project.id:
            self._force_rebind_project_id(project.id)
            await self.save()
        return project

    async def _dev_server_target(self, port: object, name: object = None, audience: object = None) -> dict:
        """The display target for a dev server on *port* — its route, registered on first show.

        A port is how a server is reached, not what it is: showing one gives it a
        ``proxy`` route on the ``app`` (or ``admin``) proxy of this run's project's local
        placement (or of the machine's, with no project), and the display holds that.
        A port an app already serves on shows that app, at the address it has.
        Raises ``InvalidDisplayTarget`` for a bad port or audience.
        """
        from flow_sdk.builtin import webapp_placement  # noqa: PLC0415
        from flow_sdk.core.display_target import InvalidDisplayTarget, placed_target  # noqa: PLC0415

        try:
            wanted = int(str(port))
        except (TypeError, ValueError):
            wanted = 0
        if not 0 < wanted <= 65535:
            raise InvalidDisplayTarget(f"Invalid port: {port!r}")
        try:
            placed = await webapp_placement.register_dev_endpoint(
                await self._resolve_webapp_project(),
                port=wanted,
                name=str(name or "").strip() or None,
                audience=str(audience or "").strip() or "app",
            )
        except ValueError as e:
            raise InvalidDisplayTarget(str(e)) from e
        return await placed_target(placed)

    async def _artifact_reference(self, payload: dict) -> tuple[str, str]:
        """What a resolved display target points at: ``(asset_ref, entity_kind)``.

        An artifact REFERENCES an asset, so it records the same ``asset_ref`` the
        owning entity has — resolution back the other way is
        ``Entity.get_by_asset_ref``. A target with no file behind it (a bare port,
        or a row that was never a file) has no ref; ``target_type_id`` addresses
        those instead.

        The entity's own ontology ``kind`` rides back on the same lookup because
        it is the better answer than anything this action can infer: a
        ``source_item`` already knows it is ``content.message.email``, and
        re-deriving that from a path — which it does not have — is impossible.
        Returned rather than fetched separately so the entity is loaded once.
        """
        from flow_sdk.core import Entity  # noqa: PLC0415
        from flow_sdk.core.display_target import DisplayTargetKind  # noqa: PLC0415
        from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

        kind = str(payload.get("kind") or "")
        if kind == DisplayTargetKind.VFS:
            return str(payload.get("path") or ""), ""
        if kind == DisplayTargetKind.ENTITY:
            raw = str(payload.get("typeid") or "")
            if not raw:
                return "", ""
            try:
                entity = await Entity.get_by_typeid(TypeId(raw))
            except (ValueError, IndexError):
                return "", ""
            return (
                str(getattr(entity, "asset_ref", "") or ""),
                str(getattr(entity, "kind", "") or ""),
            )
        return "", ""

    @action.post(action_name="register-artifact")
    async def _http_register_artifact(self) -> ApiSuccessResponse | ApiFailResponse:
        """Register a produced deliverable, then show it.

        The consolidation of ``flow show``: same address grammar
        (``typeid`` | ``path`` | ``port``), but the result is a durable,
        queryable Artifact carrying ``generated_by`` — not just a transient
        display pin that vanished with the run.

        Provenance is derived from the URL scope, never read from the body: an
        artifact records who actually ran, not who the payload claims.
        """
        from flow_sdk.builtin.artifact import Artifact  # noqa: PLC0415
        from flow_sdk.core.display_target import (  # noqa: PLC0415
            DisplayTargetKind,
            DisplayTargetNotFound,
            InvalidDisplayTarget,
            resolve_display_target,
        )
        from flow_sdk.worldview.ontology import normalize_kind  # noqa: PLC0415

        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body

        typeid = str(body.get("typeid") or "").strip() or None
        path = str(body.get("path") or "").strip() or None
        port = body.get("port")
        if not (typeid or path or port):
            return ApiFailResponse(
                message="register-artifact needs one of: typeid, path, port",
                status_code=400,
            )

        try:
            if port:
                payload = await self._dev_server_target(port, body.get("name"), body.get("audience"))
            else:
                # `discover=True` — a display verb: showing a just-written file has
                # to recover it so the bespoke editor renders, not a raw file view.
                payload = await resolve_display_target(typeid=typeid, path=path, discover=True)
        except InvalidDisplayTarget as e:
            return ApiFailResponse(message=str(e), status_code=400)
        except DisplayTargetNotFound as e:
            return ApiFailResponse(message=str(e), status_code=404)

        asset_ref, entity_kind = await self._artifact_reference(payload)
        if payload.get("kind") == DisplayTargetKind.APP:
            kind = "application.web"
        else:
            # An entity that declares its own ontology kind is the authority:
            # `content.message.email` is what lets a consumer tell "this run sent
            # a message" from "this run wrote a file". `content.file` stays the
            # fallback for targets that declare nothing — and for a malformed
            # kind, since a bad string here would fail the whole registration
            # over a label.
            kind = "content.file"
            if entity_kind:
                try:
                    kind = normalize_kind(entity_kind)
                except ValueError:
                    logger.debug("register-artifact: unusable kind %r", entity_kind)
        name = (
            str(body.get("name") or "").strip()
            or str(payload.get("name") or "").strip()
            or (Path(asset_ref).name if asset_ref else "")
            or "Artifact"
        )

        artifact = await Artifact.register(
            name=name,
            kind=kind,
            description=str(body.get("description") or "").strip() or None,
            asset_ref=asset_ref,
            # Address the row as well as the path. For a file-less entity this
            # is the ONLY pointer the artifact has; for a file-backed one it is
            # the exact identity, where `asset_ref` is a path that has to be
            # resolved back through `get_by_asset_ref`.
            target_type_id=(
                str(payload.get("typeid") or "") or None
                if payload.get("kind") in (DisplayTargetKind.ENTITY, DisplayTargetKind.APP)
                else None
            ),
            generated_by=str(self.typeid),
            project_id=await self.effective_project_id(),
        )

        shown = None
        if bool(body.get("show", True)):
            await self.on_show(payload, trigger="app")
            shown = payload

        return ApiSuccessResponse(data={"artifact": artifact.model_dump(mode="json"), "shown": shown})

    @action.get(action_name="artifacts")
    async def _http_artifacts(self) -> ApiSuccessResponse | ApiFailResponse:
        """Everything this run produced.

        A query over ``generated_by``, not a list field on the process — so two
        registrations landing at once cannot clobber each other's append.

        GET, like its sibling ``get-assets``: this is a pure read with no body,
        and modelling it as a POST would make it indistinguishable from the
        mutating ``register-artifact`` next door.
        """
        from flow_sdk.builtin.artifact import Artifact  # noqa: PLC0415

        rows = await Artifact.get_all({"generated_by": str(self.typeid)})
        return ApiSuccessResponse(data={"artifacts": [row.model_dump(mode="json") for row in rows]})

    @action.get(action_name="recap")
    async def _recap_action(self) -> ApiSuccessResponse | ApiFailResponse:
        """GET /graph/agentic_process/<id>/recap — where this session stands and what could come next.

        A ``session.recap`` value: the end of the transcript, digested with no model (any
        worker), then written up in ONE reply by the shipped ``recap`` agent on the small
        model tier — so it runs on whatever funds this box's workers.
        """
        from flow_sdk.builtin.agentic_process.recap_run import NoRecap, write_recap  # noqa: PLC0415

        try:
            recap = await write_recap(self)
        except NoRecap as why:
            return ApiFailResponse(message=str(why), status_code=502)
        return ApiSuccessResponse(data=recap.model_dump(mode="json"))

    @action.post(action_name="session-transcript")
    async def _http_session_transcript(self) -> ApiSuccessResponse | ApiFailResponse:
        """The session transcript a share attaches for this process — any worker.

        Answers with the transcript's TypeId (indexing that one file if it has no
        row yet), so no caller builds ``<type>-<session id>``: the type comes from
        the vendor and the id from the row, which for codex is derived, not the
        session id. ``type_id`` is null with a ``reason`` when there is nothing to
        attach. POST: it may write the row.
        """
        from flow_sdk.fs_store.transcript_indexer.handlers.single_file_indexers import (  # noqa: PLC0415
            index_session_file,
        )

        vendor = self._vendor()
        session_type = vendor.session_entity_type
        if session_type is None:
            return ApiSuccessResponse(
                data={"type_id": None, "reason": f"{vendor.key} sessions cannot be attached yet."}
            )
        path = self.transcript_path
        if path is None or not path.exists():
            path = await self._fork_source_transcript_path()
        if path is None or not path.exists():
            return ApiSuccessResponse(data={"type_id": None, "reason": "This process has no session yet."})
        if vendor.transcript_owned_by_run:
            path = self._snapshot_transcript(session_type, path)
        entity_id = await index_session_file(session_type, path)
        if entity_id is None:
            return ApiSuccessResponse(data={"type_id": None, "reason": "This session's transcript could not be read."})
        return ApiSuccessResponse(data={"type_id": f"{session_type}-{entity_id}", "reason": None})

    def _snapshot_transcript(self, session_type: str, path: Path) -> Path:
        """Copy a run-owned transcript to ``records_data/<type>/`` so the shared row outlives the
        run. The name keeps the prefix that tells the file's format; one copy per session, kept
        current (re-copied only when the run's file changed)."""
        import shutil  # noqa: PLC0415

        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        name = path.name if self.session_id and self.session_id in path.name else f"{path.stem}-{self.id}{path.suffix}"
        dest = get_instance_settings().records_data_dir / session_type / name
        src = path.stat()
        if dest.exists() and (d := dest.stat()).st_size == src.st_size and d.st_mtime >= src.st_mtime:
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        return dest

    @action.post(action_name="webapp-artifacts")
    async def _http_webapp_artifacts(self) -> ApiSuccessResponse | ApiFailResponse:
        """Return project-scoped web artifacts with their local placement."""
        from flow_sdk.builtin import webapp_placement  # noqa: PLC0415

        try:
            # Resolve the project ONCE and pass it down — both queries used to
            # re-resolve it, which also meant re-saving a rebound project_id.
            project = await self._resolve_webapp_project()
            # Independent scoped queries — run them together rather than
            # paying both latencies in series.
            artifacts, endpoints = await asyncio.gather(
                webapp_placement.project_artifacts(project),
                webapp_placement.project_routes(project),
            )
            by_artifact: dict[str, list] = {}
            for endpoint in endpoints:
                if endpoint.artifact_id:
                    by_artifact.setdefault(endpoint.artifact_id, []).append(endpoint.model_dump(mode="json"))
            rows = []
            for artifact in artifacts:
                payload = artifact.model_dump(mode="json")
                # Where the app is served here: the routes of its dev server (`proxy`) and/or
                # its built output (`static`). `flow app open` restarts from these.
                payload["endpoints"] = by_artifact.get(artifact.id, [])
                rows.append(payload)
            return ApiSuccessResponse(data={"artifacts": rows})
        except Exception as e:
            logger.exception("AgenticProcess %s webapp-artifacts error: %s", self.id, e)
            return ApiFailResponse(message=str(e))

    @action.post(action_name="register-webapp-artifact")
    async def _http_register_webapp_artifact(self) -> ApiSuccessResponse | ApiFailResponse:
        """Create/update a web Artifact, its project's local placement, and that placement's endpoints for it."""

        from flow_sdk.api.api_types.identifier import adopt_entity_id  # noqa: PLC0415
        from flow_sdk.builtin import webapp_placement  # noqa: PLC0415
        from flow_sdk.core.display_target import InvalidDisplayTarget, resolve_display_target  # noqa: PLC0415
        from flow_sdk.fs_store.path_utils import canonical_posix_path  # noqa: PLC0415
        from flow_sdk.schema.data_spec.service_endpoint_spec import WEB_AUDIENCES  # noqa: PLC0415

        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body

        # Port is OPTIONAL: an app that we serve has no dev server to point at.
        # Absent → no `proxy` endpoint, and the display derives `served`. Requiring
        # a port here was once the one thing making a served-only app unregistrable.
        raw_port = str(body.get("port") or "").strip()
        port: int | None = None
        if raw_port:
            try:
                port = int(raw_port)
            except ValueError:
                port = None
            if port is None or not 0 < port <= 65535:
                return ApiFailResponse(message=f"Invalid port: {raw_port}", status_code=400)

        raw_path = str(body.get("path") or "").strip()
        if not raw_path:
            return ApiFailResponse(message="path is required", status_code=400)
        try:
            artifact_path = canonical_posix_path(str(Path(raw_path).expanduser().resolve()))
        except Exception:
            artifact_path = raw_path

        name = str(body.get("name") or "").strip() or Path(artifact_path).name or "Web App"
        audience = str(body.get("audience") or "").strip() or "app"
        if audience not in WEB_AUDIENCES:
            return ApiFailResponse(message=f"Invalid audience: {audience!r} (admin or app)", status_code=400)
        start_cmd = str(body.get("start_cmd") or "").strip()
        health = str(body.get("health") or "/").strip() or "/"
        description = str(body.get("description") or "").strip() or f"Web app at {artifact_path}"

        if port is not None:
            # A port is the caller's claim, not a fact: another program listening on it is not this
            # app, and registering it would show that program as the app.
            from flow_sdk.core import app_ports  # noqa: PLC0415

            stranger = await asyncio.to_thread(app_ports.stranger_on, port, Path(artifact_path))
            if stranger is not None:
                return ApiFailResponse(
                    message=f"port {port} is held by another program: {stranger.said()} — it is not the app at {artifact_path}",
                    status_code=400,
                )

        if port is None and not body.get("dist"):
            # A folder that IS a webapp asset (it holds webapp.json) is served as that asset, not as a bare
            # artifact: the asset has a webapp id, so the display can set it up and recover it when its
            # address goes away (a restart) instead of showing a dead end.
            app = await webapp_placement.webapp_asset_at(artifact_path)
            if app is not None:
                return await self._serve_webapp_asset(app, show=bool(body.get("show", True)))

        project = await self._resolve_webapp_project()
        # Provenance is the URL scope's, never the body's — an artifact records
        # who actually ran, not who the payload claims.
        artifact = await webapp_placement.upsert_artifact(
            artifact_path=artifact_path,
            name=name,
            description=description,
            generated_by=str(self.typeid),
            project=project,
            port=port,
            artifact_id=adopt_entity_id(body.get("artifact_id")),
            fallback_project_id=self.project_id,
        )

        # The project's local placement, and what it exposes for THIS app: a
        # `proxy` endpoint for a dev server on a port, a `static` one for built
        # output FlowPad serves itself. Either, both or neither may exist — a
        # served-only app has no port, and inventing a dev endpoint for a server
        # that does not exist would point the display at nothing.
        deployment = await webapp_placement.local_web_deployment(project, artifact=artifact)
        served = webapp_placement.served_dir(artifact_path, body.get("dist"))
        backends: list[tuple[str, dict]] = []
        if port is not None:
            backends.append(
                (f"{name}-dev", {"type": "proxy", "port": port, "start_cmd": start_cmd or None, "health": health})
            )
        if served is not None:
            backends.append((name, {"type": "static", "root": str(served)}))
        endpoints: list = []
        if deployment is not None:
            endpoints = await webapp_placement.upsert_artifact_endpoints(
                deployment,
                artifact,
                backends,
                project_id=project.id if project is not None else None,
                audience=audience,
            )

        shown = None
        if bool(body.get("show", True)):
            try:
                # Pin the APP, not the port. The port is one of two ways this
                # app can be reached and it changes between runs; the artifact
                # id is the thing that stays true, and the display picks the
                # live runtime from the companions.
                shown = await resolve_display_target(artifact_id=artifact.id)
            except InvalidDisplayTarget as e:
                return ApiFailResponse(message=str(e), status_code=400)
            await self.on_show(shown, trigger="app")

        return ApiSuccessResponse(
            data={
                "artifact": artifact.model_dump(mode="json"),
                "deployment": deployment.model_dump(mode="json") if deployment is not None else None,
                "endpoints": [endpoint.model_dump(mode="json") for endpoint in endpoints],
                "shown": shown,
            }
        )

    async def _serve_webapp_asset(self, app, *, show: bool) -> ApiSuccessResponse | ApiFailResponse:
        """``register-webapp-artifact`` for a webapp asset: placed and loaded by the one display path, shown by its
        typeid. The answer keeps the artifact answer's shape — its routes as ``endpoints`` — with ``webapp`` in
        place of ``artifact``."""
        from flow_sdk.builtin import webapp_placement  # noqa: PLC0415
        from flow_sdk.core.display_target import InvalidDisplayTarget, resolve_display_target  # noqa: PLC0415

        shown = None
        if show:
            try:
                shown = await resolve_display_target(typeid=str(app.typeid))  # places + loads the asset
            except InvalidDisplayTarget as e:
                return ApiFailResponse(message=str(e), status_code=400)
            await self.on_show(shown, trigger="app")
        else:
            await webapp_placement.show_webapp_locally(app)
        routes = await webapp_placement.webapp_routes(str(app.id))
        return ApiSuccessResponse(
            data={
                "artifact": None,
                "webapp": app.model_dump(mode="json"),
                "deployment": None,
                "endpoints": [placed.model_dump(mode="json") for placed in routes],
                "shown": shown,
            }
        )

    async def on_show(self, payload: dict, *, request_id: str = "", receiver: str = "", trigger: str = "show") -> dict:
        """Present *payload* to this process's watchers — the ``flow show`` verb.

        Unlike ``flow navigate`` (which steers the browser tab's URL via a
        ``ui_command``), show is declarative display focus: an ``on_show``
        entity event to watchers and, for a confirmed show, the receiving tab.
        Saving history alone never confirms presentation.

        The payload says WHAT to present; HOW is stamped here as ``placement``
        (``tab.show_placement``): this process's own tab, and whether that tab is
        a HOST (Vibe) tab. A host pins the target in its Display pane; otherwise
        the target becomes a tab beside the process's tab, WITHOUT navigating
        (``ui/src/hooks/use-show-target-listener.ts``). The live event carries
        target + ``placement``; the durable copy keeps ``last_shown`` the bare
        target with ``show_placement`` beside it — placement is a fact about NOW.
        Returns the placement, so the caller can say where the target went.
        A page is shown with its state key, however it came to be shown (``navigate.with_state_key``).
        Why it is shown (``current_cause``, else this session's ``trigger``) rides in the placement, live and
        durable, so the tab it opens records the same cause in every window, also one that attaches later.

        The payload is appended to ``context_data.display_stack`` (the show
        HISTORY, newest last) and mirrored to ``context_data.last_shown`` (the
        newest target) so a display that mounts LATER (page reload, late-opened
        tab) restores the pin AND its history — the entity event has no replay.
        Consumers of the durable copy must gate on ``shown_at``: a tab is
        durable, so replaying a show older than the client would resurrect a tab
        the user deliberately closed.
        """
        from flow_sdk.core.navigate import with_state_key  # noqa: PLC0415

        payload = with_state_key(payload, self)
        shown_at = datetime.now(timezone.utc).isoformat()
        context = self.context_data if isinstance(self.context_data, dict) else {}
        # Read-modify-write against the freshest stack so concurrent shows don't
        # lose each other (self.context_data may predate another show's append).
        base = list(context.get("display_stack") or [])
        if getattr(self, "exist_in_db", False):
            latest = await AgenticProcess.get_by_id(self.id)
            if latest is not None and latest is not self:
                latest_ctx = latest.context_data if isinstance(latest.context_data, dict) else {}
                base = _union_display_stacks(base, latest_ctx.get("display_stack") or [])
                # This save is authoritative for the page's display context too:
                # carry the freshest copy rather than the one loaded with self.
                context = {k: v for k, v in context.items() if k != DISPLAY_CONTEXT_KEY}
                if DISPLAY_CONTEXT_KEY in latest_ctx:
                    context[DISPLAY_CONTEXT_KEY] = latest_ctx[DISPLAY_CONTEXT_KEY]
        stack = _append_display_entry(base, payload, shown_at)
        from flow_sdk.builtin.tab import show_placement

        cause = current_cause(actor="session", trigger=trigger, source=str(self.typeid))
        placement = {**await show_placement(self.id), "cause": cause.model_dump(mode="json")}
        if toplog.is_on("navigation"):
            on_page = context.get(DISPLAY_CONTEXT_KEY)
            toplog.log(
                "navigation",
                "show %s target=%s page=%s tab=%s",
                cause.label(),
                payload.get("typeid") or payload.get("path") or payload.get("url")
                or f"{payload.get('view_type')}/{payload.get('pointer') or ''}",
                on_page.get("address") if isinstance(on_page, dict) else None,
                placement["tab_id"],
            )
        # A context speaks only for the page it was written on. ``last_shown`` stays
        # the bare target; its placement rides beside it for a client that mounts later.
        self.context_data = without_stale_display_context(
            {**context, "display_stack": stack, "last_shown": payload, "show_placement": placement}
        )
        try:
            await self._save_display_authoritative()
        except Exception:
            logger.warning("on_show: display persist failed", exc_info=True)
        # The receipt belongs only to the live event. History must never replay a request.
        live = {**placement, "request_id": request_id} if request_id else placement
        await self.emit_entity_event("on_show", {**payload, "placement": live}, also=(receiver,) if receiver else ())
        return placement

    @action.post(action_name="show")
    async def _http_show(self) -> ApiSuccessResponse | ApiFailResponse:
        """Resolve a show target and emit it.

        Body takes exactly one of ``{typeid}`` | ``{path}`` | ``{port}`` |
        ``{artifact_id}`` | ``{view}`` | ``{url}`` | ``{link}``.

        Resolution is the shared ``resolve_display_target`` policy (same as
        ``flow navigate file``): indexed asset → its entity; unknown path →
        raw vfs pointer; port → the dev server's endpoint (registered on first
        show); artifact_id → an app shown through its live endpoint; view → a
        dock address (a SCREEN, the one form that reaches a view with no entity
        behind it); url → an http(s) page, opened in a web tab beside the chat.

        ``artifact_id`` closes a real gap rather than adding a synonym for
        ``port``. The resolver has always accepted it, but the only caller was
        artifact REGISTRATION — so an agent that registered an app in one turn had
        no way to show it again in a later one except by its port, which is exactly
        the stale-port-as-identity failure ``_app_payload`` derives the runtime to
        avoid.
        """
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        if link := str(body.get("link") or "").strip():
            cause = {"actor": "user", "trigger": "link", "source": link}
        else:
            opening = body.get("trigger") == "process_open"  # `flow process open`: a new session's tab
            cause = {
                "actor": "session", "trigger": "process_open" if opening else "show",
                "source": str(self.typeid), "why": str(body.get("why") or ""),
            }
        with caused_by(**cause):
            return await self._show_requested(body, link)

    async def _show_requested(self, body: dict, link: str) -> ApiSuccessResponse | ApiFailResponse:
        from flow_sdk.core.display_target import (  # noqa: PLC0415
            DisplayTargetNotFound,
            InvalidDisplayTarget,
            resolve_display_target,
        )

        try:
            if link:
                # A link clicked in this process's text: resolved where the process
                # lives, exactly as the same click opening a tab would be.
                target = await resolve_display_target(link=link, source=self, discover=True)
                # An address was opened by the person who clicked it, not by this session: its page asks for itself.
                return await self._show_answer({**target, "state_key": None} if target.get("kind") == "url" else target)
            url = str(body.get("url") or "").strip()
            if url:
                # A web page, not a link to anything local: the link resolver
                # also reads paths and dock addresses, which have their own keys.
                if not url.startswith(("http://", "https://")):
                    raise InvalidDisplayTarget(f"Not a web address: {url!r}")
                payload = await resolve_display_target(link=url)
                return await self._show_answer(payload)
            typeid = str(body.get("typeid") or "").strip() or None
            if body.get("port") is not None:
                return await self._show_answer(
                    await self._dev_server_target(body.get("port"), body.get("name"), body.get("audience"))
                )
            payload = await resolve_display_target(
                typeid=typeid,
                path=str(body.get("path") or "").strip() or None,
                artifact_id=str(body.get("artifact_id") or "").strip() or None,
                dock=str(body.get("view") or "").strip() or None,
                discover=True,  # a display verb — see `flow show file`
            )
        except InvalidDisplayTarget as e:
            return ApiFailResponse(message=str(e), status_code=400)
        except DisplayTargetNotFound as e:
            from flow_sdk.schema.data_spec.returned_value_spec import NavigateResult  # noqa: PLC0415

            toplog.log("navigation", "show failed %s verdict=not_found error=%s", current_cause().label(), e)
            return ApiSuccessResponse(
                data=NavigateResult.not_found(str(e), verdict="not_found").model_dump(mode="json")
            )

        return await self._show_answer(payload)

    async def _show_answer(self, payload: dict) -> ApiSuccessResponse:
        """Show *payload* in this process's display and answer a ``NavigateResult``
        (``flow_sdk.core.navigate.show_target``): shown, and whether the place can be
        used — a dead dev server answers ``NOT_YET`` instead of a silent success."""
        from flow_sdk.core.navigate import show_target  # noqa: PLC0415

        result = await show_target(payload, process=self)
        if not result.ok:
            toplog.log("navigation", "show failed %s verdict=%s", current_cause().label(), result.verdict)
        return ApiSuccessResponse(data=result.model_dump(mode="json"))

    # ── Agent-facing terminal ───────────────────────────────────────────────
    #
    # A worker's own Bash tool runs in a subprocess nobody can see. These two
    # actions are how an agent uses the terminal the USER is looking at: one
    # PTY, owned by the backend, that the browser only attaches to. Writes here
    # land on the same file descriptor as a guided journey's `sendInput`, so
    # agent-typed and journey-typed commands are indistinguishable on screen.

    async def _current_terminal(self) -> "Shell | None":
        """The live terminal this process already opened, or None."""
        from flow_sdk.builtin.shell import Shell  # noqa: PLC0415

        shell_id = (self.context_data or {}).get(TERMINAL_SHELL_KEY)
        if not shell_id:
            return None
        shell = await Shell.get_one({"id": str(shell_id)})
        if shell is None:
            return None
        # The row can outlive its PTY (backend restart, user closed the tab).
        # A dead shell is not reusable — fall through and open a fresh one.
        return shell if shell.is_alive else None

    @action.post(action_name="terminal")
    async def _http_open_terminal(self) -> ApiSuccessResponse | ApiFailResponse:
        """Open (or re-show) the user-visible terminal — ``{cwd?, command?}``.

        Idempotent by design: an agent that says "run it in the terminal" three
        times must not litter the workspace with three terminals. An existing
        live terminal is re-shown and reused; only its absence creates one.
        """
        from flow_sdk.builtin.shell import Shell  # noqa: PLC0415
        from flow_sdk.core.display_target import shell_target  # noqa: PLC0415

        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body

        shell = await self._current_terminal()
        reused = shell is not None
        if shell is None:
            cwd = str(body.get("cwd") or "").strip() or self.workdir
            if not cwd:
                return ApiFailResponse(message="No cwd and the process has no workdir", status_code=400)
            cn = await self._get_local_compute_node()
            if cn is None:
                return ApiFailResponse(message=LOCAL_COMPUTE_NODE_MISSING_FAILURE, status_code=500)
            shell = Shell(
                compute_node_id=str(cn.id),
                compute_node_uname=getattr(cn, "uname", None),
                name="Terminal",
                workdir=cwd,
                tab_order=await Shell.next_tab_order(),
                project_id=self.project_id,
            )
            await shell.save()
            await shell.start_pty()
            self.context_data = {**(self.context_data or {}), TERMINAL_SHELL_KEY: str(shell.id)}
            await self.save()

        payload = shell_target(shell)
        await self.on_show(payload, trigger="terminal")

        command = str(body.get("command") or "").strip()
        if command:
            await shell.write(command)
        return ApiSuccessResponse(data={**payload, "reused": reused, "command_sent": bool(command)})

    @action.post(action_name="terminal-input")
    async def _http_terminal_input(self) -> ApiSuccessResponse | ApiFailResponse:
        """Run a command in the user-visible terminal and RETURN ITS OUTPUT —
        ``{command, shell_id?, timeout?}``.

        Writes straight to the PTY, so the command appears and runs exactly as
        if the user had typed it — and reads the result back, so the caller
        learns what happened. An agent that can type but not read has to guess
        at its own effects; both halves go through the one PTY the user is
        watching. This is deliberately NOT ``Shell.run``, which is a detached
        subprocess whose output never reaches the screen.
        """
        from flow_sdk.builtin.shell import Shell  # noqa: PLC0415

        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body

        command = str(body.get("command") or "").strip()
        if not command:
            return ApiFailResponse(message="command is required", status_code=400)

        from flow_sdk.schema.data_spec.returned_value_spec import CliResult  # noqa: PLC0415

        shell_id = str(body.get("shell_id") or "").strip()
        shell = await Shell.get_one({"id": shell_id}) if shell_id else await self._current_terminal()
        if shell is None:
            # An ANSWER, not a transport error: there is no terminal to run in —
            # NOT_FOUND, which `flow terminal run` already exits as 4 — and the
            # caller reads why from the same place it reads every other outcome.
            missing = CliResult.not_found(
                f"There is no terminal {shell_id!r}."
                if shell_id
                else "No open terminal — run `flow terminal open` first.",
                command=command,
            )
            return ApiSuccessResponse(data=missing.model_dump(mode="json"))

        try:
            timeout = float(body.get("timeout") or 120.0)
        except (TypeError, ValueError):
            return ApiFailResponse(message="timeout must be a number", status_code=400)

        # The CliResult itself: `executor` names the shell, `command` what ran.
        result = await shell.run_and_capture(command, timeout=timeout)
        return ApiSuccessResponse(data=result.model_dump(mode="json"))

    # ── Wizard completion ───────────────────────────────────────────────────

    async def on_wizard_close(self, payload: dict) -> dict:
        """Close a wizard process by emitting the typed frontend result event.

        Inbound path is the generic ``entity-event`` action, used by both the
        UI footer buttons and the agent-facing ``flow wizard <id> close`` CLI.
        The event is re-emitted as ``wizard.closed`` so the frontend promise
        registered by ``launchWizard`` can resolve through the same entity-event
        channel as other AgenticProcess control events.

        ``status`` is the agent's own three-way word — it keeps "cancel" apart
        from "error" for the person, which no exit code does. ``answer`` is the
        same close as the ``WizardResult`` every other wizard run answers with:
        ``OK`` with the data as its value when done, ``NOT_YET`` otherwise.
        """
        from flow_sdk.schema.data_spec.returned_value_spec import WizardResult  # noqa: PLC0415

        status = str(payload.get("status") or "").strip().lower()
        if status not in {"done", "cancel", "error"}:
            status = "error"
            payload = {**payload, "status": status, "errorStr": payload.get("errorStr") or "Invalid wizard status"}
        result = {
            "status": status,
            "data": payload.get("data"),
            "errorStr": payload.get("errorStr"),
            "wizardId": payload.get("wizardId") or (self.context_data or {}).get("wizard", {}).get("id") or self.id,
        }
        if status == "done":
            answer = WizardResult.satisfied("The wizard is done.", value=result["data"])
        elif status == "cancel":
            answer = WizardResult.not_yet("The wizard was cancelled.")
        else:
            answer = WizardResult.not_yet(result["errorStr"] or "The wizard reported an error.")
        result["answer"] = answer.model_dump(mode="json")
        await self.emit_entity_event("wizard.closed", result)
        return result

    # ── Execution ─────────────────────────────────────────────────────────────

    async def _deliver_to_parked_worker(
        self,
        message: str,
        *,
        sink: "StreamingResponseHandler | None" = None,
        permission_mode: str | None = None,
    ) -> bool:
        """Hand ``message`` to this process's worker if it is parked.

        A print-mode worker the agent left background work running in, or whose session title is
        still to come, stays alive between turns (see ``worker_turns``). The message goes to THAT process — answered in about a
        second while the work carries on — rather than waiting for the work to end or starting
        a second CLI on the same session. ``sink`` is the response stream of the request that
        sent it; a delivery with none (the queue's) is followed through the transcript.
        False when no worker is parked: the caller starts one as usual (one on its way out is
        gone by then).

        The launch options (permission mode, model, tools, instructions) cannot change on a live CLI,
        so a message delivered to a worker with background work runs with those the worker started
        with. One that only waits for the title is not worth that: a message with other options ends
        it and starts its own worker.
        """
        if prompt_worker_finishing(self.id) and await self._launch_options_changed(permission_mode):
            await self._end_finishing_worker()
        turns = worker_turns_for(self.id)
        delivered = False
        if turns is not None and prompt_worker_parked(self.id):
            composed = self.driver.compose_prompt(message, self.get_agents_json())
            delivered = await turns.deliver(composed, sink)
        if not delivered:
            await self._wait_for_finishing_worker()
        return delivered

    def turn_launch_options(self, permission_mode: str, instructions: str | None) -> str:
        """What a print-mode worker started now is started with, as one comparable value.

        The restart snapshot, with this turn's own permission mode and its composed instructions. The
        session id is left out: a worker's first report can change it, and that is the same session."""
        snapshot = self._restart_snapshot_payload()
        generic = {k: v for k, v in snapshot["generic"].items() if k != "session_id"}
        worker = {k: v for k, v in snapshot["worker"].items() if k not in ("session_id", "permission_mode")}
        turn = {"permission_mode": permission_mode, "instructions": instructions}
        return self._restart_snapshot({"generic": generic, "worker": worker, "turn": turn})

    async def _launch_options_changed(self, permission_mode: str | None) -> bool:
        """Whether a worker started for this message would differ from the one that is waiting."""
        started_with = getattr(_PROMPT_WORKERS.get(self.id), "launch_options", None)
        try:
            await self.get_project()  # its context folders are among the options, as at a launch
        except RuntimeError:  # no project yet: a launch goes ahead without one too
            logger.debug("launch options: get_project failed", exc_info=True)
        prepared = await self.prepare_process_assets()
        instructions = prepared.instruction_assets.instructions if prepared.instruction_assets else None
        wanted_mode = permission_mode or (self.cli_config or {}).get("permission_mode") or "bypassPermissions"
        return started_with != self.turn_launch_options(wanted_mode, instructions)

    async def prompt(self, instruction: str) -> ApiSuccessResponse | ApiFailResponse:
        """Schedule a worker run with *instruction* and return immediately.

        Routing is on the transport intent ``pty_mode`` (NOT tab-visibility —
        ``visible`` only decides whether a tab is shown; see ``set-visible``):
          ``pty_mode=True`` + worker alive (PTY) → write to PTY stdin (continues session)
          ``pty_mode=True`` + worker dead        → ``start_pty(instruction)`` (PTY relaunch)
          ``pty_mode=False`` (headless)          → ``self.driver.headless_prompt(...)``
                                                  — vendor-specific print-mode that
                                                  handles multi-step tool sequences.

        ``pty_mode=True`` keeps the PTY path so the UI's interactive terminal
        continues to work; the print-mode driver is only used for headless
        invocations (tests, server-side automations).

        Args:
            instruction: The prompt text to send.
        """
        if self.status == ss.WAITING_PERMISSION:  # typed now, it would answer the permission prompt
            entry = await self._enqueue(instruction, source="prompt")
            return ApiSuccessResponse(data={"status": "queued", "entry_id": entry.get("id")})
        # A new turn answers (or moves past) any question the hook reported.
        if PENDING_USER_INPUT_KEY in (self.context_data or {}) and not self.launch_blocked():
            self._clear_pending_input()
            await self.save()
        if not self.pty_mode:
            if await self._deliver_to_parked_worker(instruction):
                return ApiSuccessResponse(data={"status": "started", "worker": self.driver.name})
            admission = try_admit_prompt(self.id)
            if admission is None:
                return ApiFailResponse(
                    message="another prompt turn is already in flight for this process",
                    status_code=409,
                )
            # Headless flow — no PTY/Shell. Driver decides how to spawn
            # its CLI, capture session_id, and manage lifecycle. Inline
            # cli_config + workdir is sufficient; the AP does NOT need
            # to be in DB. This unblocks bootstrap-time uses (e.g.
            # ``flow start`` spawning a migration agent before the
            # substrate is fully initialised).
            try:
                await self.reconcile_name(first_prompt=instruction)
                return await self.driver.headless_prompt(self, instruction)
            finally:
                # A successful driver call has already handed the slot to its
                # registered worker; this then becomes an owner-safe no-op.
                # Setup failures release the admission for a later turn.
                release_prompt_admission(self.id, admission)
        if not self.exist_in_db:
            return ApiFailResponse(message=f"AgenticProcess {self.id} not found in database")
        await self.reconcile_name(first_prompt=instruction)
        # A vendor whose PTY launch drops the prompt (copilot, codex read it from
        # stdin) boots to an empty composer and treats a raw paste+CR as literal
        # text, so its prompt is typed once the composer is ready instead.
        typed = getattr(self.driver, "pty_launch_drops_prompt", False)
        self._note_transcript_size_at_prompt()
        if await self.is_running():
            if typed:
                self._schedule_gated_pty_delivery(instruction)
            else:
                shell = await self.shell()
                if not shell:
                    raise ValueError("No shell linked — call start_pty() first")
                await shell.paste_then_submit(instruction)
            return ApiSuccessResponse(data={"status": "sent"})
        res = await self.start_pty(instruction=None if typed else instruction)
        if typed and not isinstance(res, ApiFailResponse):
            self._schedule_gated_pty_delivery(instruction)
        return res

    async def send_turn(self, instruction: str) -> "PromptResult":
        """``prompt``, answered as a ``PromptResult`` instead of an HTTP envelope.

        What a Python caller holds. Taking a turn is ADMISSION, not completion —
        the turn runs in the background, so ``OK`` means "accepted". A turn that
        was not taken — another is in flight, or the worker could not start —
        is ``NOT_YET`` with ``ran=False``: nothing ran, and trying later is
        right. ``detail`` keeps the process's own sentence (the UI matches on
        "already in flight"). The HTTP actions keep ``prompt``'s envelope; the
        409 is theirs.
        """
        from flow_sdk.schema.data_spec.returned_value_spec import PromptResult  # noqa: PLC0415

        executor = str(self.typeid)
        taken = await self.prompt(instruction)
        if isinstance(taken, ApiFailResponse):
            detail = taken.message or "The turn was not taken."
            if taken.status_code == 409:
                # Another turn is in flight: the slot is held — try later.
                return PromptResult.held(detail, executor=executor)
            # The worker could not take it at all — retrying changes nothing.
            return PromptResult.not_yet(detail, ran=False, executor=executor)
        return PromptResult.satisfied("The turn was accepted.", executor=executor)

    async def _is_live_pty(self) -> bool:
        """True iff this is a PTY transport with a worker currently alive — the
        single seam ``input``/``submit`` route on (write to the live PTY vs the
        headless queue), so the two can't drift."""
        return self.pty_mode and await self.is_running()

    async def _takes_typing(self) -> bool:
        """Its live PTY takes text as a message. On a permission prompt it would be the answer: it is queued."""
        return self.status != ss.WAITING_PERMISSION and await self._is_live_pty()

    async def input(self, text: str, options: dict[str, Any] | None = None) -> ApiSuccessResponse | ApiFailResponse:
        """Stage input WITHOUT submitting — "type" *text* into the input, no Enter.

        The submit-half of the pair is :meth:`submit`; ``input(x)`` then
        ``submit()`` is equivalent to ``submit(x)``. Separating the two mirrors
        how a PTY actually works (paste, then a discrete Enter) and is the seam
        the interactive submit path turns on.

          - PTY + running → writes the raw keystrokes to the live PTY with NO
            trailing ``\\r`` (``send(bytes)`` is raw; ``send(str)`` would append one).
          - headless / cold → enqueues onto the process's PERSISTED prompt queue,
            so the staged turn survives a reload / a separate ``submit`` request
            (a transient in-memory buffer would not). ``submit`` drains it.

        *options* is a generic per-call bag; ``options["queueOptions"]`` is passed
        through to the queue (e.g. ``{"source": "..."}``) for the headless path.
        """
        options = options or {}
        if await self._takes_typing():
            # A raw PTY write bypasses shell.write()'s readiness gate, so a
            # freshly-(re)booted TUI (e.g. right after switch→Interactive resumes
            # the session) would DROP these keystrokes. Wait for the prompt to be
            # ready HERE so callers — and submit(instruction), which types via
            # input() — never have to settle the PTY themselves.
            #
            # Ready means the vendor's composer marker, the same gate prompt()
            # types behind — not output quiescence. A resuming claude goes quiet
            # for ~300ms between its terminal probes and the transcript repaint,
            # and anything typed into that gap is discarded (the input handler
            # isn't attached yet): the first line typed after a Vibe→terminal
            # switch vanished. Quiescence stays the gate for a marker-less vendor.
            shell = await self.shell()
            if shell:
                pattern = getattr(self.driver, "pty_composer_ready_pattern", None)
                if pattern is None:
                    await shell.wait_for_input_ready()
                elif not await shell.wait_for_composer_ready(pattern):
                    return ApiFailResponse(message="the terminal closed before its input box was ready")
            await self.send(text.encode())  # raw bytes ⇒ no submit
            return ApiSuccessResponse(data={"status": "typed", "staged": False})
        # ``queue.enqueue`` persists the entry to its own file — durable without a
        # row save (the queue is not an entity field).
        qopts = dict(options.get("queueOptions") or {})
        entry = self.queue.enqueue(text, source=qopts.get("source", "input"))
        return ApiSuccessResponse(data={"status": "queued", "staged": True, "entry_id": entry.get("id")})

    async def submit(
        self, instruction: str | None = None, options: dict[str, Any] | None = None
    ) -> ApiSuccessResponse | ApiFailResponse:
        """Commit the current input as one turn. ``submit(x)`` == ``input(x)`` + ``submit()``.

        If *instruction* is given it is :meth:`input` first. Then:
          - PTY + running → a discrete Enter (``\\r``) submits the typed line.
          - headless / cold → drains the persisted prompt queue, running the
            staged head as one print-mode turn (the same path ``createProcess``'s
            seeded launch prompt uses, so it actually boots + runs the worker).

        Fire-and-forget by design: the turn's output is observed on the usual
        stream (``output()`` / ``flowDataStream``), not returned here. *options*
        is reserved for per-turn flags (e.g. permission_mode) — accepted now so
        the signature is stable.
        """
        if instruction is not None:
            await self.reconcile_name(first_prompt=instruction)
            staged = await self.input(instruction, options=options)
            if isinstance(staged, ApiFailResponse):
                return staged
        if await self._takes_typing():
            # Rich TUIs (``pty_submits_on_paste=False``: claude, codex, copilot) take an Enter glued to
            # the typed text as input, so the box settles first.
            if not self.driver.pty_submits_on_paste:
                await asyncio.sleep(_PTY_SUBMIT_SETTLE_S)
            turn_cut.note_press(str(self.shell_id))
            await self.send(b"\r")  # discrete Enter — submit the typed line
            return ApiSuccessResponse(data={"status": "submitted"})
        # Headless: run the staged queue head via the proven drain path.
        if self.queue.is_empty:
            return ApiFailResponse(message="nothing to submit (no input staged)")
        self._schedule_queue_drain("submit")
        return ApiSuccessResponse(data={"status": "submitted"})

    async def run_shell_command(self, command: str) -> ApiSuccessResponse | ApiFailResponse:
        """Run *command* in this session's own shell mode — Claude Code's ``! cmd``.

        Exactly what the person gets typing it: the command runs in the session's shell and its
        output joins the conversation (Claude Code may answer it). Typed in three steps — the
        escape key alone (the TUI switches to shell mode), the command as a bracketed paste, then
        a discrete Enter, each once the terminal has gone quiet. Not ``prompt``: that path also
        names the session after its first prompt and queues behind a running turn.
        """
        escape = self._shell_escape()
        if not escape:
            return ApiFailResponse(message=f"{self.driver.name} has no shell mode", status_code=409)
        if not await self._is_live_pty():
            return ApiFailResponse(message="the session has no live terminal to type into", status_code=409)
        # One command at a time per session, and the same one clicked again moments later (or while
        # still being typed) is a double click: typing takes seconds (each step waits for the
        # terminal to go quiet), and two runs typed at once interleave into one broken line --
        # ``!`` ``!`` paste paste Enter. Capture arrival time *before* waiting on the lock so slow
        # typing still deduplicates an overlapping double click without blocking a real re-run
        # seconds after the first command has already finished.
        received_at = time.monotonic()
        async with keyed_loop_lock(_SHELL_COMMAND_LOCKS, self.id):
            last = _last_shell_command.get(self.id)
            if last is not None and last[0] == command and received_at < last[1]:
                return ApiSuccessResponse(data={"status": "duplicate"})
            for stale in [k for k, (_, until) in _last_shell_command.items() if received_at >= until]:
                del _last_shell_command[stale]
            result = await self._type_shell_command(escape, command)
            if not isinstance(result, ApiFailResponse):
                _last_shell_command[self.id] = (command, max(received_at + _SHELL_COMMAND_REPEAT_S, time.monotonic()))
            return result

    async def _type_shell_command(self, escape: str, command: str) -> ApiSuccessResponse | ApiFailResponse:
        """The three typed steps of ``run_shell_command``, under its lock."""
        if is_turn_busy(self):
            # Keys typed while the agent answers are lost; the queue delivers it once the turn ends.
            prompt = f"{escape} {command}"
            if prompt in self.queue.prompts:  # the first click still waits: a second entry would run it twice
                return ApiSuccessResponse(data={"status": "duplicate"})
            entry = await self._enqueue(prompt, source="shell-command")
            return ApiSuccessResponse(data={"status": "queued", "entry_id": entry.get("id")})
        shell = await self.shell()
        typed = await self.input(escape)
        if isinstance(typed, ApiFailResponse):
            return typed
        await shell.paste_then_submit(command)
        return ApiSuccessResponse(data={"status": "ran"})

    @action.post(action_name="run-shell-command")
    async def _http_run_shell_command(self) -> ApiSuccessResponse | ApiFailResponse:
        """POST body ``{"command": "..."}`` — see :meth:`run_shell_command`."""
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        command = str(body.get("command", "")).strip()
        if not command:
            return ApiFailResponse(message="command is required")
        return await self.run_shell_command(command)

    async def send(self, data: str | bytes) -> None:
        """Write text or raw bytes to the live PTY stdin.

        - str: submitted as a prompt — ``shell.write()`` (text + \\r in one write), or
          ``shell.paste_then_submit()`` (a discrete Enter) for a vendor that does not submit on paste
        - bytes: sent directly to the PTY without modification (use for control
          sequences like b"\\x1b" where appending \\r would break the intent)

        Requires start_pty() to have been called first.
        """
        shell = await self.shell()
        if not shell:
            raise ValueError("No shell linked — call start_pty() first")
        if isinstance(data, bytes):
            await shell.write_raw(data)
        elif self.driver.pty_submits_on_paste:
            await shell.write(data)
        else:
            await shell.paste_then_submit(data)

    async def stream_transcript(self, timeout: float = 300, poll_interval: float = 0.2):
        """Async-iterate JSONL transcript entries as the worker writes them.

        Yields parsed dicts, one per transcript line. Stops when the worker's
        ``tail_status`` (driver-supplied) reaches a terminal state, with a
        small settling window to avoid racing late writes — BUT never while this
        process's turn worker is still live (``prompt_worker_active``). On a
        resumed multi-turn session the JSONL already ends with the PRIOR turn's
        terminal marker, so honoring it would exit before the new turn is
        written and the caller would capture the prior turn's reply (the
        multi-turn off-by-one). Gating on the live worker waits for THIS turn.

        Vendor specifics — where the transcript lives, how to interpret its
        tail — come from ``self.driver``; this method is otherwise vendor-
        neutral.

        Args:
            timeout: Seconds to wait for the turn to reach idle once its worker is no
                longer active. A live worker is never cut off: a long tool call (an
                install, a build) can write nothing for minutes, so the budget only
                starts counting when the worker stops.
            poll_interval: How often (seconds) to check for new transcript data.

        Raises:
            TimeoutError: if the process does not reach idle within ``timeout``.
        """
        from flow_sdk.transcript_analyzer.worker_status import (
            WorkerStatus as _WS,
        )
        from flow_sdk.transcript_analyzer.worker_status import (
            _has_pending_tool_use,
            _last_user_is_tool_result,
            _scan_reversed,
        )

        deadline = time.monotonic() + timeout
        # A driver whose worker writes synchronously can say how often looking is worth it.
        poll_interval = min(poll_interval, float(getattr(self.driver, "transcript_poll_seconds", poll_interval)))

        # Wait until the driver can locate a transcript (worker has been
        # spawned and produced — or pre-touched — a session JSONL).
        # The headless turn this stream follows (``None`` for a PTY turn). Read from
        # the process-global registry, so it holds on a hydrated copy too. Once it
        # has finished, nothing more is written: a worker that failed to spawn or
        # crashed mid-turn leaves no terminal marker, and waiting for one would only
        # delay the failure to the deadline — minutes, for nothing.
        turn_task = _PROMPT_TASKS.get(str(self.id))

        def _turn_ended() -> bool:
            return turn_task is not None and turn_task.done() and not prompt_worker_active(self.id)

        def _unfinished_turn() -> RuntimeError:
            # The worker's own error line (a refusal, a 429) is the reason every caller needs.
            said = getattr(self, "start_failure", None) or self._worker_status_detail(_WS.ERROR)
            return RuntimeError(getattr(said, "text", said) or "the worker exited without finishing its turn")

        transcript_path: Path | None = None
        while transcript_path is None:
            if _turn_ended():
                raise _unfinished_turn()
            if prompt_worker_active(self.id):
                deadline = time.monotonic() + timeout
            if time.monotonic() > deadline:
                raise TimeoutError("stream_transcript: transcript file did not appear within timeout")
            transcript_path = self.driver.transcript_path(self)
            if transcript_path is None or not transcript_path.exists():
                transcript_path = None
                await asyncio.sleep(poll_interval)

        # Settling windows.
        # ``_settle_seconds`` (terminal): the worker emitted a terminal marker
        # (Claude's ``last-prompt`` / Codex's ``turn.completed``) but tool
        # side-effects can lag the marker by ~1-2 s on disk. Wait for the
        # transcript to stop growing before exiting.
        # ``_post_tool_settle_seconds`` (post-tool-idle, Claude only — codex
        # never enters this state): claude can take 5-10 s after the final
        # tool_result before emitting ``last-prompt``. Treat the lull as
        # soft-terminal so heavy multi-tool turns finish within 28 s, but
        # leave enough room for a follow-up ``tool_use`` to grow the file
        # and reset the timer.
        # A driver whose worker writes its whole turn before it unregisters (nothing can land after
        # the marker) declares a shorter settle as ``transcript_settle_seconds``; the lag is a fact
        # about the vendor's CLI, so the vendor says it.
        _settle_seconds = float(getattr(self.driver, "transcript_settle_seconds", 2.0))
        _post_tool_settle_seconds = 8.0
        # ERROR is an abnormal END (the CLI gave up — retries mid-turn are API_ERROR), so it ends a turn too.
        _terminal_states = {_WS.COMPLETE, _WS.INTERRUPTED, _WS.INACTIVE, _WS.ERROR}
        # A driver whose interactive transcript never writes a terminal marker
        # (copilot) ends a turn on IDLE — but only once a user turn has landed since
        # the stream opened: a reused session's tail is the PRIOR turn's IDLE. Not
        # global: Claude's bare ``system:init`` is IDLE before its first turn lands.
        _is_user_turn = getattr(self.driver, "is_transcript_user_turn", None)
        # Count against the transcript as it stood when the turn was PROMPTED.
        # Copilot (1.0.88) creates its session record only with the first
        # user.message, so "the file as first read" already holds this turn and
        # the IDLE after it never ended the stream. The file as first read is the
        # fallback for a stream no prompt() of this process preceded.
        _prompt_offset = _TRANSCRIPT_SIZE_AT_PROMPT.pop(str(self.id), None)
        _user_turns_at_open: int | None = None if _prompt_offset is None else 0
        _user_turns_seen = 0
        _terminal_since: float | None = None
        _terminal_size: int | None = None
        _post_tool_since: float | None = None
        _post_tool_size: int | None = None
        _ended_since: float | None = None

        offset = 0
        while True:
            line_start = offset
            try:
                with open(transcript_path, "rb") as fh:
                    fh.seek(offset)
                    new_bytes = fh.read()
                    offset += len(new_bytes)
            except OSError:
                new_bytes = b""

            for raw_bytes in new_bytes.splitlines(keepends=True):
                starts_at = line_start
                line_start += len(raw_bytes)
                raw_line = raw_bytes.decode("utf-8", errors="replace").strip()
                if not raw_line:
                    continue
                try:
                    entry = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                # api_error means the LLM API is overloaded and the worker is
                # retrying. Extend the deadline so the retry can complete.
                if entry.get("type") == "system" and entry.get("subtype") == "api_error":
                    extended = time.monotonic() + 120
                    if extended > deadline:
                        logger.info(
                            "stream_transcript: api_error detected (attempt=%s), extending deadline by %.0fs",
                            entry.get("retryAttempt", "?"),
                            extended - deadline,
                        )
                        deadline = extended
                if (
                    _is_user_turn is not None
                    and (_prompt_offset is None or starts_at >= _prompt_offset)
                    and _is_user_turn(entry)
                ):
                    _user_turns_seen += 1
                yield entry
            if _user_turns_at_open is None:
                _user_turns_at_open = _user_turns_seen

            tail_status = self.driver.tail_status(transcript_path)
            # Resume-aware guard: while THIS process's turn worker is still live,
            # any terminal/soft-terminal marker in the JSONL is the PRIOR turn's
            # (a resumed session appends the new turn only after the worker has
            # run) — don't exit on it, or the caller captures the prior turn's
            # reply (the multi-turn off-by-one). The worker registry is
            # process-global, so this holds even when the watcher hydrated a
            # different AgenticProcess object than the one that launched the turn.
            # CONTRACT: this relies on the driver flushing the new turn's terminal
            # region to the JSONL BEFORE ``unregister_prompt_worker`` (which every
            # driver does in ``_run_turn``'s ``finally``, after the execute loop
            # drains). A driver that unregistered before the flush would let this
            # release while the tail still shows the prior marker — re-opening the
            # off-by-one.
            _worker_active = prompt_worker_active(self.id)
            if _worker_active:
                deadline = time.monotonic() + timeout
            _turn_idle = (
                _is_user_turn is not None and tail_status == _WS.IDLE and _user_turns_seen > _user_turns_at_open
            )
            _terminal = (tail_status in _terminal_states or _turn_idle) and not _worker_active
            # Post-tool-idle peek: only meaningful for Claude (Codex never
            # writes WORKING followed by tool_result without further events).
            # Only treat as soft-terminal when the last assistant turn ended with
            # ``stop_reason=end_turn``. ``stop_reason=tool_use`` means the model
            # is still planning the next call; sonnet routinely takes 9–17 s
            # between tool calls on multi-step flows, which exceeds the 8-s
            # post-tool settle window. Exiting then would drop the rest of the
            # work — the bug surfaced in test_agentic_process_fix_it_with_agent.
            # Skipped entirely while the worker is live (the guard suppresses it
            # anyway) — avoids a per-poll 4KB tail read for the turn's duration.
            _post_tool_idle = False
            if not _worker_active and tail_status == _WS.WORKING:
                try:
                    with open(transcript_path, "rb") as _fh:
                        _sz = transcript_path.stat().st_size
                        if _sz > 4096:
                            _fh.seek(_sz - 4096)
                        _tail_chunk = _fh.read().decode("utf-8", errors="replace")
                    _last_stop_reason = _scan_reversed(_tail_chunk)[2]
                    _post_tool_idle = (
                        _last_user_is_tool_result(_tail_chunk)
                        and not _has_pending_tool_use(_tail_chunk)
                        and _last_stop_reason == "end_turn"
                    )
                except OSError:
                    pass

            try:
                cur_size = transcript_path.stat().st_size
            except OSError:
                cur_size = offset
            now = time.monotonic()

            if _terminal:
                if _settle_seconds <= 0:
                    return  # nothing can land after the marker: no settle to wait out
                if _terminal_since is None or _terminal_size != cur_size:
                    _terminal_since = now
                    _terminal_size = cur_size
                elif now - _terminal_since >= _settle_seconds:
                    return
                _post_tool_since = None
                _post_tool_size = None
            elif _post_tool_idle:
                if _post_tool_since is None or _post_tool_size != cur_size:
                    _post_tool_since = now
                    _post_tool_size = cur_size
                elif now - _post_tool_since >= _post_tool_settle_seconds:
                    # Tell ``_discover_status_from_transcript`` to report
                    # COMPLETE — the JSONL still says WORKING (no terminal
                    # marker yet) but all the side effects are flushed.
                    object.__setattr__(self, "_post_tool_idle_complete", True)
                    return
                _terminal_since = None
                _terminal_size = None
            else:
                _terminal_since = None
                _terminal_size = None
                _post_tool_since = None
                _post_tool_size = None
                # The settle window still applies: a late flush may yet land the marker.
                if not _turn_ended():
                    _ended_since = None
                elif _ended_since is None:
                    _ended_since = now
                elif now - _ended_since >= _settle_seconds:
                    raise _unfinished_turn()

            if time.monotonic() > deadline:
                raise TimeoutError(f"stream_transcript: process did not reach idle within {timeout}s")

            await asyncio.sleep(poll_interval)

    def stream(self, instruction: str):
        """Stream live output as StreamEvent items from the JSONL transcript.

        Not yet implemented — requires async JSONL tailing (L effort).
        """
        raise NotImplementedError(
            "stream() is not yet implemented. "
            "For now: await proc.send(instruction); await proc.wait(); "
            "then read the transcript via ClaudeSessionRecord."
        )

    @action.post(action_name="input")
    async def _http_input(self) -> ApiSuccessResponse | ApiFailResponse:
        """POST body ``{"text": "...", "options"?: {"queueOptions"?: {...}}}`` —
        stage input, no submit. See :meth:`input`."""
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        return await self.input(str(body.get("text", "")), options=body.get("options"))

    @action.post(action_name="submit")
    async def _http_submit(self) -> ApiSuccessResponse | ApiFailResponse:
        """POST body ``{"instruction"?: "...", "options"?: {...}}`` — commit a turn.

        ``submit("hi")`` == ``input("hi")`` + ``submit()``. See :meth:`submit`.
        """
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        instruction = body.get("instruction")
        return await self.submit(
            instruction if instruction is None else str(instruction),
            options=body.get("options"),
        )

    @action.post(action_name="execute")
    async def _http_execute(
        self,
        instruction: str | None = None,
        session_id: str | None = None,
    ) -> ApiSuccessResponse | ApiFailResponse:
        """Execute an instruction on this process — the turn's ``PromptResult``.

        Called by the TS SDK's executeInstruction(). Goes through ``send_turn``,
        so the answer is the same one a Python caller holds: OK means the turn
        was ACCEPTED (it runs in the background), NOT_YET means it was not. Only
        ``busy`` — another turn in flight — is HTTP's 409; everything else is the
        dump with a 200, like every other call in the system.
        """
        if not instruction:
            return ApiFailResponse(message="instruction is required")
        if session_id:
            self.session_id = session_id
        answer = await self.send_turn(instruction)
        payload = answer.model_dump(mode="json")
        if answer.busy:
            return ApiFailResponse(message=answer.detail, status_code=409, data=payload)
        return ApiSuccessResponse(data=payload)

    # ── Print-mode streaming prompt ──────────────────────────────────────────
    #
    # POST /agentic_process/<id>/prompt
    #   body: { "message": "<text>" }
    # Response: chunked XML stream of FlowData elements (same wire format as
    # the legacy /completion). One endpoint, two transports keyed off
    # ``visible`` (the tabs/chat unification): ``visible=False`` streams a
    # print-mode worker's stdout; ``visible=True`` streams the PTY session
    # transcript (``_run_pty_prompt``) so the same chat surface drives the
    # interactive terminal tab. Both return 200.
    #
    # The driver-specific stream worker runs one print-mode turn; its events
    # map to FlowData and land on the shared
    # StreamingResponseHandler queue for streaming back to the caller.

    async def _inline_turn_context(self, *, permission_mode: str | None = None, resumable: bool = False):
        """The ``AgenticContext`` an inline print-mode turn (the ``prompt`` action) spawns with.

        Its own method so the system-prompt matrix proves what this path hands the
        stream worker, not a copy of it.
        """
        from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import (  # noqa: PLC0415
            stamp_api_model,
        )

        # Resolve the owning project and stamp its context folders onto the
        # transient cache so ``resolved_add_dirs`` mounts them this turn.
        try:
            await self.get_project()
        except Exception:
            logger.debug("prompt: get_project failed", exc_info=True)

        process_assets = await self.prepare_process_assets()

        try:
            env_vars = dict(self.driver.cli_options(self).env_vars)
        except Exception:
            env_vars = dict((self.cli_config or {}).get("env_vars") or {})
        apply_worker_env(env_vars, self)
        await apply_worker_secret_env(env_vars, self)

        # A fork with no transcript of its own yet branches off its parent; once the
        # first turn materialises it, ``resumable`` is true and it resumes itself.
        fork_source = None
        if not resumable and self.driver.pins_resume_cwd:
            fork_source = (self.cli_config or {}).get("fork_session_id")
        context = _AgenticContext(
            workdir=self.workdir,
            env_vars=env_vars,
            model=(self.cli_config or {}).get("model"),
            permission_mode=permission_mode or (self.cli_config or {}).get("permission_mode", "bypassPermissions"),
            effort=(self.cli_config or {}).get("effort"),
            add_dirs=list(self.resolved_add_dirs or []),
            session_id=self.session_id if (self.session_id and not resumable) else None,
            resume_session_id=fork_source or (self.session_id if resumable else None),
            fork_session=bool(fork_source),
            disallowed_tools=(self.cli_config or {}).get("disallowed_tools") or [],
            allowed_tools=(self.cli_config or {}).get("allowed_tools") or [],
            ignore_user_instructions=bool((self.cli_config or {}).get("ignore_user_instructions")),
            ignore_user_env=bool((self.cli_config or {}).get("ignore_user_env")),
            **self._process_asset_context_kwargs(process_assets),
        )

        # API-key auth (harness in "api" mode): override the model with the
        # provider slug and carry codex's -c overrides onto the context. The
        # env/token already landed via apply_worker_secret_env above. Same
        # helper as the visible-PTY path; no-op in device mode.
        await stamp_api_model(context, self)
        return context

    @action.post(action_name="prompt")
    async def _http_prompt(self) -> Any:
        from starlette.responses import StreamingResponse  # local import — starlette is an app-layer dep

        request_info = get_current_request_info()
        if not request_info:
            return ApiFailResponse(message="No request info")
        body = await request_info.get_post_data()
        if not isinstance(body, dict):
            return ApiFailResponse(message="Expected JSON object body")
        if self.hub_route:
            return await self._relay_stream("prompt", marks_busy=True)
        message = (body.get("message") or "").strip()
        if not message:
            return ApiFailResponse(message="message is required")

        # Per-turn permission-mode override (e.g. chat "plan mode"): the UI sends
        # ``permission_mode`` to make THIS turn read-only ("plan") or to run the
        # approved plan in the process's normal mode (no override). Whitelisted so
        # a client can't pass an arbitrary CLI flag value; ``None`` ⇒ fall back to
        # the persisted ``cli_config`` default below.
        _turn_permission_mode = body.get("permission_mode")
        if _turn_permission_mode is not None and _turn_permission_mode not in _VALID_PERMISSION_MODES:
            return ApiFailResponse(message=f"invalid permission_mode: {_turn_permission_mode!r}")

        if self.status == ss.CLOSING or ss.is_session_error(self.status):
            return ApiFailResponse(
                message=f"process not sendable (status={self.status})",
                status_code=409,
            )

        standby = self._deployment_in_standby()
        if standby and _turn_permission_mode is not None:
            # The queue carries text only: the turn would run in another mode.
            return ApiFailResponse(
                message="the agent is being updated: send this again when that is done", status_code=409
            )
        if standby or self.status == ss.WAITING_PERMISSION:  # typed now, it would answer the permission prompt
            await self._enqueue(message, source="ui")
            held = StreamingResponseHandler()
            await held.on_end()
            return _sse_response(held)  # no turn to follow yet: it runs, like any queued one, once that is over

        lock = keyed_loop_lock(_PROMPT_LOCKS, str(self.id))
        if lock.locked():
            return ApiFailResponse(
                message="another prompt turn is already in flight for this process",
                status_code=409,
            )

        # Two transports behind one action — the frontend always calls the same
        # ``prompt()``; the process's ``pty_mode`` (transport intent) picks the
        # path. NOT ``visible``: that flag only controls whether a tab is shown
        # (see ``set-visible``) and must never reroute a turn.
        #   pty_mode=True  → PTY-interactive worker; FlowData derived by polling
        #                    the session transcript (``_run_pty_prompt``).
        #   pty_mode=False → print-mode worker; FlowData from its stream-json
        #                    stdout (the body below).
        # For print mode we don't use ``is_ready_for_input``: it requires
        # a live session + an IDLE worker, which makes sense for PTY but
        # not here — print-mode processes have no persistent worker between
        # turns, so the only contention is the per-process lock above.
        if self.pty_mode:
            await self.reconcile_name(first_prompt=message)
            return self._run_pty_prompt(message)

        # A parked worker takes the message itself: the same process answers in about a
        # second while its work carries on. Only when there is none does a message start
        # a fresh worker below.
        delivery = StreamingResponseHandler()
        if await self._deliver_to_parked_worker(message, sink=delivery, permission_mode=_turn_permission_mode):
            return _sse_response(delivery)

        admission = try_admit_prompt(self.id)
        if admission is None:
            return ApiFailResponse(
                message="another prompt turn is already in flight for this process",
                status_code=409,
            )

        # Admission intentionally precedes every awaited setup step. A second
        # HTTP request (or a direct ``prompt`` call on another hydrated object)
        # therefore cannot pass a check-before-register gap while this request
        # resolves project context, instruction assets, or secret environment.
        try:
            await clear_spawn_latch(self)
            await self.reconcile_name(first_prompt=message)
            # Resume ONLY when the worker actually has a resumable session on
            # disk for this id — NOT merely "session_id is set".
            resumable = self.driver.has_resumable_session(self)
            if self._should_preassign_session_id():
                self.session_id = str(uuid4())
                try:
                    await self.save()
                except Exception:
                    logger.warning("prompt: preassigned session_id save failed", exc_info=True)

            context = await self._inline_turn_context(permission_mode=_turn_permission_mode, resumable=resumable)

            # Vendor hook retained for compatibility; embedded-agent/persona
            # instructions are materialized into process instruction assets.
            composed_prompt = self.driver.compose_prompt(message, self.get_agents_json())
            handler = StreamingResponseHandler()
            worker = self.driver.stream_worker(self)
            worker.launch_options = self.turn_launch_options(context.permission_mode, context.developer_instructions)
            turns = WorkerTurns(self, worker, log_prefix="prompt", lock=lock)
            # Attached before the task exists: whatever way the turn ends, this stream ends with it.
            turns.sink = handler
            register_prompt_worker(self.id, worker)
            turns.register()
        except WorkerSpawnError as e:
            # Refused before any subprocess (an unfunded harness, a size with no mapping): the
            # same latch and typed refusal as a refused spawn inside the turn -- a 400 the
            # person can act on, not a 500 "Internal server error".
            from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import cleanup

            cleanup(self)
            release_prompt_admission(self.id, admission)
            await latch_spawn_failure(self, e)
            return launch_refusal(str(e), self.launch_failure or {})
        except BaseException:
            release_prompt_admission(self.id, admission)
            from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import cleanup

            cleanup(self)
            raise

        async def _run_turn() -> None:
            """Drive the worker → handler pipeline. Runs as a background task.

            LOOKS like a duplicate of ``cli_drivers.headless_turn.run_headless_turn``
            and is not one worth folding: measured, the two differ in seven
            observable ways (lock, sink, end-of-stream sentinel, error path,
            save log level, where the worker is registered, task name), so
            unifying them costs a parameter per difference on the one function
            whose own docstring calls the slot protocol "four places to get it
            wrong". What is genuinely common is about six lines.

            The part that MUST stay aligned with it is the finally: both
            unregister the prompt worker and then ``turns.finish``, on
            every exit. Change one, change the other.
            """
            adopt_session = self.make_turn_session_adopter("prompt")
            try:
                # The lock spans the turn, not the process: a worker parked on
                # background work between turns holds none (see ``worker_turns``).
                await turns.begin(announce=False)
                # The turn is admitted: the status says so before the worker writes anything.
                if self.apply_status(StatusEvent.TURN_STARTED):
                    try:
                        await self.save()
                    except Exception:
                        # WARNING (not DEBUG) so headless / migration use
                        # cases can observe persistence failure. The catch
                        # is intentional: TestClient shutdown can pop the
                        # DB driver mid-turn (see project_testclient_close
                        # _db_split_brain memo) and we don't want to crash
                        # the turn over a transient race.
                        logger.warning("prompt: lifecycle save failed", exc_info=True)

                # Who the worker is goes on the row the moment it spawns (worker_identity).
                worker.on_spawn = functools.partial(worker_identity.record, self)
                async for fd in worker.execute(prompt=composed_prompt, context=context):
                    # Persist session_id on first capture so subsequent turns
                    # resume. Do this BEFORE forwarding the frame: the worker
                    # captures the id up-front (e.g. codex's leading
                    # ``thread.started``), but a client that breaks on the
                    # first flow frame closes the stream and cancels this turn
                    # — saving after ``on_flow_data`` races that disconnect and
                    # loses the id, breaking headless multi-turn resume.
                    # Adopt-on-change (not only when unset): workers report the id
                    # from structured CLI events, and the worker's actual id must
                    # win when a preassigned id failed to stick or the CLI rotates
                    # ids across resumed turns — a stale id points at a session
                    # that doesn't exist. Adoption (and the paired restart-
                    # snapshot re-pointing) is owned by ``adopt_worker_session``
                    # via the turn-scoped adopter, which trusts only the
                    # turn-INITIAL report (spurious-rotation guard).
                    await adopt_session(worker.get_session_id())
                    routed = await turns.route(fd)
                    if routed is not None:
                        await latch_turn_failure(self, worker, routed)
                    # Whoever sent the turn in flight listens to it; a turn nobody
                    # sent (the CLI's report of finished background work) has no
                    # stream — its transcript carries it, ``observe-turn`` shows it.
                    if routed is not None and turns.sink is not None:
                        await turns.sink.on_flow_data(routed)
            except WorkerSpawnError as e:
                # No subprocess ever started — end the process FAILED with the
                # start_failure latch. The worker already yielded the ERROR
                # frame onto the stream, so the client sees the message.
                await latch_spawn_failure(self, e)
            except Exception as e:
                logger.exception("prompt: worker error")
                await (turns.sink or handler).add_str_to_queue(Exception(f"prompt error: {e}"))
            finally:
                # Signal end-of-stream to downstream consumers: whichever stream is
                # attached now (the first turn's, or a later turn's message).
                from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import cleanup

                cleanup(self)
                await turns.close()
                turns.release_lock()
                unregister_prompt_worker(self.id, worker)
                await worker_identity.forget(self, worker)
                # Shared turn-end tail (broadcast, reindex, default-name stamp,
                # queue drain) — every exit lands here: complete, crash, AND
                # cancel-prompt kill, so the UI flips Stop→Send without polling
                # and mid-turn enqueued prompts don't park until the next edge.
                await turns.finish()

        try:
            turn_task = asyncio.create_task(_run_turn())
            register_prompt_task(self.id, turn_task, on_done=self.settle_ended_turn)
        except BaseException:
            turns.discard()
            unregister_prompt_worker(self.id, worker)
            from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import cleanup

            cleanup(self)
            raise

        async def _stream_body():
            try:
                async for xml_chunk in handler:
                    yield xml_chunk
            finally:
                if not turn_task.done() and not prompt_worker_between_turns(self.id):
                    # Client disconnected; let the turn finish to keep JSONL coherent,
                    # but don't block the HTTP handler beyond a short grace.
                    try:
                        # wait_for cancels its awaitable on timeout AND on outer
                        # cancellation (a hard reload closes this generator with
                        # CancelledError). Shield the background turn so a
                        # disconnect only stops the response stream — never the
                        # worker producing the durable transcript. The turn task
                        # owns its own teardown (_run_turn's finally deregisters
                        # the worker and notifies watchers) and Stop still works:
                        # cancel-prompt kills the subprocess, which ends the
                        # shielded turn naturally via stream EOF.
                        await asyncio.wait_for(asyncio.shield(turn_task), timeout=1.0)
                    except asyncio.TimeoutError:
                        pass  # expected: turn outlives the grace, keeps running shielded
                    except Exception:
                        # _run_turn traps its own errors; anything landing here is
                        # a harness-level anomaly worth a trace, not a crash.
                        logger.debug("prompt: post-disconnect turn wait failed", exc_info=True)

        return StreamingResponse(
            _stream_body(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @action.post(action_name="cancel-prompt")
    async def _http_cancel_prompt(self) -> ApiSuccessResponse | ApiFailResponse:
        """Cancel the in-flight turn — ONE stop interface for every transport.

        Print-mode (CLI) turn: kill the registered stream worker (SIGTERM → 5s
        → SIGKILL). PTY-transport turn (native xterm or chat-over-PTY, which
        never registers in ``_PROMPT_WORKERS``): route Ctrl-C into the live PTY
        — same effect as the frontend's xterm interrupt, so ``interruptTurn()``
        behaves identically for every agentic-process flavour.
        """
        if self.hub_route:
            return await self._relay_json("cancel-prompt", body={})
        # A worker whose turn is over has nothing to cancel: the answer stands, and its title may still come.
        worker = None if prompt_worker_finishing(self.id) else _PROMPT_WORKERS.get(self.id)
        if worker is not None:
            turn_cut.note_stop(str(self.id))
            await worker.close_session()
            # Durable abort record (issue D09): a KILLED CLI writes nothing to
            # its own transcript, so a history replay after reload would show
            # the interrupted tool call as still running. Persist a flowpad-owned
            # marker that ``get_history_action`` merges back in. Skipped when the
            # worker reports a graceful cancel (claude honoured the
            # ``control_request/interrupt`` and recorded the interrupted tool
            # calls in its own session JSONL — a marker would duplicate the
            # abort). The PTY branch below deliberately never writes one — the
            # vendor TUI records its own abort (codex ``event_msg.turn_aborted``;
            # claude interrupt result).
            if not worker.cancelled_gracefully:
                from flow_sdk.builtin.agentic_process.turn_abort import record_turn_abort  # noqa: PLC0415

                record_turn_abort(self._record_dir(), session_id=self.session_id)
            return ApiSuccessResponse(data={"cancelled": True, "transport": "cli"})
        if self.pty_mode and self.shell_id:
            # The interrupt keys are a VENDOR trait, not a constant: opencode quits
            # on Ctrl-C, so sending it here destroyed the session instead of
            # stopping the turn. Default stays Ctrl-C for every vendor that
            # doesn't declare otherwise. Each key press is its own write.
            turn_cut.note_press(str(self.shell_id))
            permission_wait.forget(str(self.id))  # the interrupt keys close it
            try:
                for key in getattr(self.driver, "pty_interrupt_sequence", (b"\x03",)):
                    await self.send(key)
            except ValueError:
                # No shell actually linked — fall through to the no-turn reply.
                pass
            except Exception as e:
                return ApiFailResponse(message=f"PTY interrupt failed: {e}")
            else:
                return ApiSuccessResponse(data={"cancelled": True, "transport": "pty"})
        return ApiFailResponse(message="no in-flight prompt turn")

    @action.post(action_name="stop-background")
    async def _http_stop_background(self) -> ApiSuccessResponse | ApiFailResponse:
        """End the background work a parked worker is waiting on (a dev server, a watcher).

        ``cancel-prompt`` stops a TURN; here no turn is running — the agent answered and left work
        behind, kept alive by its own process. Stopping it ends that process and the work with it.
        Nothing is stopped when no worker holds such work (409): the work may have just ended on its own.
        """
        if self.hub_route:
            return await self._relay_json("stop-background", body={})
        worker = _PROMPT_WORKERS.get(self.id)
        if worker is None or not prompt_worker_has_background_work(self.id) or not await worker.stop_parked():
            return ApiFailResponse(message="no background work to stop", status_code=409)
        return ApiSuccessResponse(data={"stopped": True})

    async def _typed_pty_delivery(self, message: str, *, landed: "asyncio.Event") -> bool:
        """Type ``message`` into the live PTY once it can actually receive it.

        The typed-delivery half of a PTY prompt turn for a vendor whose TUI
        reads prompts from the composer. When the driver declares a
        ``pty_composer_ready_pattern``, delivery is
        DEFERRED until that marker appears in the PTY output — a cold TUI can
        boot into a quiet blocking interstitial (codex directory-trust prompt,
        login screen), and typing on quiescence alone gets the prompt eaten or
        truncated while the process still reports ready (QA C09b). Warm PTYs
        pass the gate instantly (the marker is already in the accumulated
        output). Without a pattern, the legacy settle-then-type behaviour is
        kept for that vendor.

        ``landed`` is the turn's transcript-confirmation event — if the user
        turn landed while we waited (e.g. the launch-arg path already injected
        it), nothing is typed (no duplicate). Returns False when the gate could
        not confirm composer-readiness (no shell, or the PTY closed before the
        marker appeared) — the caller then decides where the undelivered prompt
        goes: a blind, last-resort delivery, or back to the queue.
        """
        shell = await self.shell()
        if shell is None:
            return False
        pattern = getattr(self.driver, "pty_composer_ready_pattern", None)
        if pattern is not None:
            if not await shell.wait_for_composer_ready(pattern):
                logger.warning(
                    "prompt-pty: composer never became ready for %s — gated delivery skipped",
                    self.id,
                )
                return False
        else:
            # No grounded marker for this vendor — legacy boot-settle delay.
            await asyncio.sleep(2.0)
        if landed.is_set():
            return True
        try:
            await self.send(message)
        except Exception:
            logger.debug("prompt-pty: typed delivery failed", exc_info=True)
        return True

    @staticmethod
    def _cold_pty_delivery_plan(driver, message: str) -> tuple[str | None, bool]:
        """Return ``(launch_instruction, needs_typed_delivery)`` for cold PTY.

        A vendor with a grounded composer marker must start with a blank input
        and receive the prompt through the same marker-gated delivery as a hot
        PTY. Passing the prompt as a launch argument and later nudging Enter
        would leave that Enter blind to a startup interstitial. Pattern-less
        legacy vendors retain their existing launch-argument behavior.
        """
        composer_gated = getattr(driver, "pty_composer_ready_pattern", None) is not None
        if composer_gated:
            return None, True
        return message, not driver.pty_submits_on_paste

    def _note_transcript_size_at_prompt(self) -> None:
        """Record where the transcript ends before this prompt lands.

        Only for a driver that ends a turn on IDLE after a new user turn
        (``is_transcript_user_turn``) — see ``stream_transcript``. No transcript
        yet (a fresh launch) is zero.
        """
        if getattr(self.driver, "is_transcript_user_turn", None) is None:
            return
        path = self.driver.transcript_path(self)
        try:
            size = path.stat().st_size if path else 0
        except OSError:
            size = 0
        _TRANSCRIPT_SIZE_AT_PROMPT[str(self.id)] = size

    def _schedule_gated_pty_delivery(self, message: str) -> None:
        """Type ``message`` once the composer is ready, without blocking ``prompt()``. When the terminal closes
        before that (a launch question whose fix restarts it), the next start takes it from the queue."""
        from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

        async def _deliver() -> None:
            if not await self._typed_pty_delivery(message, landed=asyncio.Event()):
                self._requeue_undelivered(
                    {"prompt": message}, reason="terminal closed before its composer was ready", first=True
                )

        create_detached_task(_deliver(), name=f"pty-prompt-delivery-{self.id}")

    # ── EXPERIMENT: PTY-transcript streaming prompt ─────────────────────────
    #
    # The PTY-interactive (visible=true) branch of the ``prompt`` action. The
    # FlowData is NOT produced by a print-mode stream worker — it is derived by
    # polling the session's JSONL transcript for new entries
    # (``AgentTranscriptFile``) and converting each one through the same
    # transcript-entry→FlowData mapper the history replay uses. The message is
    # routed into the live PTY (stdin, or worker relaunch); the stream closes
    # once the transcript shows no new entries for ``inactivity_timeout``
    # seconds. Admission (message non-empty, not STOPPING/FAILED, lock free) is
    # already enforced by ``_http_prompt`` before this is called.

    @staticmethod
    def _pty_turn_complete(
        entry: "Any",
        *,
        worker_type: str,
        active_turn_id: str | None,
        user_turn_landed: bool,
    ) -> bool:
        """Recognize a provider-owned terminal event for this PTY turn.

        The GATES are generic and live here: every candidate entry is newer
        than this prompt's transcript watermark, is a SYSTEM row, is not a
        sidechain, and is accepted only after its user row landed.

        WHICH row means "the turn ended" is a vendor fact, so each driver
        declares it as :meth:`pty_turn_complete` — the same optional-trait
        shape as ``is_transcript_user_turn``. A driver that omits it never
        completes on a marker, and inactivity remains the fallback for every
        vendor whose marker is absent or incomplete (opencode marks only a
        stopped turn).
        """
        from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: PLC0415
            get_driver,
        )
        from flow_sdk.transcript_analyzer.entry import EntryKind  # noqa: PLC0415

        if not user_turn_landed or entry.kind is not EntryKind.SYSTEM:
            return False
        if getattr(entry, "is_sidechain", False):
            return False
        marker = getattr(get_driver(worker_type), "pty_turn_complete", None)
        if marker is None:
            return False
        return bool(marker(entry, active_turn_id=active_turn_id))

    @staticmethod
    def _pty_inactivity_result(user_turn_landed: bool) -> "FlowData":
        """Classify a quiet PTY turn without manufacturing a false success.

        Transcript inactivity is a successful turn boundary only after the
        submitted user message has appeared in the provider transcript. If no
        user row landed, the quiet period means delivery failed (for example,
        because a startup interstitial still owns the terminal).
        """
        from flow_sdk.external_apis.llm.llm_drivers.flow_data import (
            FlowData as _FD,
        )
        from flow_sdk.external_apis.llm.llm_drivers.flow_data import (
            FlowDataType as _FDT,
        )
        from flow_sdk.external_apis.llm.llm_drivers.flow_data import (
            FlowElementType as _FET,
        )

        outcome = "success" if user_turn_landed else "error"
        subtype = "success" if user_turn_landed else "submission-error"
        reason = "transcript-inactivity" if user_turn_landed else "user-turn-not-landed"
        return _FD(
            flow_value={"subtype": subtype, "reason": reason},
            attributes={
                "element-type": _FET.RESULT,
                "data-type": _FDT.OBJECT,
                "outcome": outcome,
                "subtype": subtype,
                "observation-kind": "live",
            },
        )

    def _run_pty_prompt(self, message: str, inactivity_timeout: float = 15.0) -> Any:
        from starlette.responses import StreamingResponse  # local import — starlette is an app-layer dep

        from flow_sdk.builtin.agentic_process.cli_drivers.claude.session_history import (
            entry_to_flowdata,
        )
        from flow_sdk.transcript_analyzer.entry import EntryKind
        from flow_sdk.transcript_analyzer.follow import FollowedTranscript
        from flow_sdk.transcript_analyzer.resolver import transcript_change_signature

        poll_interval = 0.3
        lock = keyed_loop_lock(_PROMPT_LOCKS, str(self.id))
        worker_type = self.driver.name

        transcript = FollowedTranscript(worker_type, self.session_id or "")

        # The vendor writes an assistant message to its transcript only once that
        # message is COMPLETE, so the file is untouched for the whole time the
        # model is thinking, generating, or running a tool. Transcript silence is
        # therefore the normal state of a WORKING agent, not a turn boundary —
        # keying the inactivity fallback on it alone cut long turns off mid-flight
        # and reported them as successful (FLOWPAD-2034). The PTY is the missing
        # liveness signal: the vendor TUI paints continuously while it works, so a
        # change to its stream file means the worker is still busy.
        #
        # Named so the two fields can never be read positionally by mistake; it
        # still compares as a plain tuple, which is all the poller does with it.
        PtySignature = NamedTuple("PtySignature", [("size", int), ("mtime_ns", int)])

        def _pty_change_signature() -> "PtySignature | None":
            try:
                from flow_sdk.builtin.shell import get_shell_record, shell_pty_stream_path

                record = get_shell_record(self.shell_id) if self.shell_id else None
                if record is None:
                    return None
                st = shell_pty_stream_path(record.id, record.__dict__.get("pty_pid")).stat()
                return PtySignature(st.st_size, st.st_mtime_ns)
            except Exception:
                # No shell, no stream file yet, or an unreadable stat — fall back
                # to transcript-only liveness rather than holding the turn open.
                return None

        # Session bookkeeping that is not part of the conversation. Skipped from
        # the live stream so the chat + dense chips show only "what the agent
        # did", not the system prompt / session-start markers (which otherwise
        # render as noise chips like "system · system").
        _NOISE_KINDS = live_stream_noise_kinds()

        # Watermark BEFORE routing the message: a resumed/booted session already
        # has entries on disk (history, session.start). ``_run_turn`` counts them
        # first, so the loop streams only entries appended for THIS turn.
        wm_path, wm_fmt, wm_descriptor = _resolve_transcript(self)
        if wm_path is None or not wm_path.exists():
            wm_path = wm_descriptor = None

        handler = StreamingResponseHandler()

        async def _run_turn() -> None:
            emitted = 0
            # Set when the turn's user message shows up in the transcript —
            # the submission signal the cold-boot nudge loop waits for.
            user_turn_landed = asyncio.Event()
            nudge_task: asyncio.Task | None = None
            resolved_path: "Path | None" = wm_path
            resolved_fmt = wm_fmt
            resolved_derived = bool(getattr(wm_descriptor, "derived", False))
            last_sig: "tuple | None" = None
            last_pty_sig: "PtySignature | None" = None
            active_codex_turn_id: str | None = None
            try:
                if resolved_path is not None:
                    emitted = len(await transcript.entries(resolved_path, resolved_fmt, derived=resolved_derived))
                async with lock:
                    # A PTY vendor can mint its own durable session id (Codex
                    # does). Adopt it as soon as the canonical descriptor is
                    # available, before a client can observe a completed turn
                    # paired with Flowpad's provisional launch UUID.
                    if wm_descriptor is not None:
                        await self._persist_transcript_session_id(wm_descriptor)

                    # A TUI that does not submit a paste with a trailing \r (claude, codex, copilot)
                    # needs the discrete paste-settle-Enter path: a driver trait.
                    submits_on_paste = self.driver.pty_submits_on_paste
                    # ``needs_initial_type``: the nudge loop must TYPE the message
                    # before pressing Enter (copilot/codex cold start, whose CLI
                    # ignores the launch-arg instruction and reads from stdin).
                    # Otherwise the text is already delivered and retries are
                    # Enter-ONLY (never re-paste → no concatenation).
                    needs_initial_type = False
                    if await self.is_running():
                        # HOT path: the PTY is already live. Deliver the text once;
                        # the nudge loop below confirms submission. claude's
                        # ``--resume`` TUI (and any redraw-busy TUI) can swallow a
                        # single paste+\r, leaving the turn UNSUBMITTED — no user
                        # turn, no output, worker stuck PENDING_USER. The nudge
                        # guard (previously cold-start-only) closes that hole.
                        if getattr(self.driver, "pty_composer_ready_pattern", None) is not None:
                            # Composer-gated vendor: defer typing to the
                            # nudge task so a boot interstitial still on screen
                            # (RUNNING is not composer-ready — QA C09b) can never
                            # eat the prompt, and so the transcript poll loop
                            # below starts streaming while we wait. A warm
                            # composer passes the gate instantly.
                            needs_initial_type = True
                        else:
                            await self.send(message)
                    else:
                        launch_instruction, needs_initial_type = self._cold_pty_delivery_plan(
                            self.driver,
                            message,
                        )
                        res = await self.start_pty(instruction=launch_instruction)
                        if isinstance(res, ApiFailResponse):
                            raise RuntimeError(f"start_pty failed: {res.message}")
                        # Cold-boot delivery is vendor-specific:
                        # every grounded vendor launches blank and waits for its
                        # real composer before typing; only a pattern-less legacy
                        # argv vendor may keep a pre-filled launch instruction.

                    # Submission guard for BOTH paths: wait for the user turn to
                    # land in the transcript; if it doesn't, type-once (only when
                    # needed) then press Enter on a bounded retry. ``user_turn_
                    # landed`` is set by the poll loop below when the USER_MESSAGE
                    # entry appears.
                    # Set once the prompt has been typed WITHOUT the composer gate
                    # (the last-resort path). Guards against a double type: the
                    # poll-loop trigger and the inline gate-failed trigger share it.
                    blind_delivered = asyncio.Event()

                    async def _blind_deliver() -> None:
                        """Last-resort: type the prompt WITHOUT the composer gate.

                        Fires when the composer-ready marker never matched — the
                        gate returned False (PTY closed), or it is still pending
                        while the turn is about to fail as ``user-turn-not-landed``
                        (regex drift, or an unrecognized interstitial owns the
                        screen). Typing it once blindly is strictly better than
                        dead-ending the turn with the prompt never delivered.
                        """
                        blind_delivered.set()
                        if user_turn_landed.is_set():
                            return
                        try:
                            await self.send(message)
                        except Exception:
                            logger.debug("prompt-pty: blind delivery write failed", exc_info=True)

                    async def _nudge_enter_only() -> None:
                        # Preserve the established per-TUI nudge cadence even
                        # now that Claude's initial text also goes through the
                        # composer gate: paste-with-Enter vendors use the short
                        # cadence; discrete-Enter vendors use the long one.
                        delay = 1.5 if submits_on_paste else 3.0
                        attempts = 8
                        for attempt in range(1, attempts + 1):
                            try:
                                await asyncio.sleep(delay)
                                if user_turn_landed.is_set():
                                    return
                                # Retry: discrete Enter only — never re-paste
                                # (would concatenate). A \r on an empty/submitted
                                # input box is a harmless no-op.
                                await self.send(b"\r")
                            except asyncio.CancelledError:
                                # BaseException — never reaches ``except Exception``,
                                # so without this the cadence dies silently. Re-raised.
                                logger.warning(
                                    "prompt-pty: Enter-nudge CANCELLED for %s on attempt %d/%d "
                                    "(user_turn_landed=%s) — remaining nudges dropped; a prompt "
                                    "already typed into the composer stays unsubmitted",
                                    self.id,
                                    attempt,
                                    attempts,
                                    user_turn_landed.is_set(),
                                )
                                raise
                            except Exception as e:
                                # Which attempt failed is the diagnosis: #1 = the write
                                # path was never usable; later = the PTY died mid-cadence.
                                logger.warning(
                                    "prompt-pty: Enter-nudge send failed for %s on attempt %d/%d — "
                                    "abandoning remaining retries (message may be "
                                    "left typed but unsubmitted): %r",
                                    self.id,
                                    attempt,
                                    attempts,
                                    e,
                                    exc_info=True,
                                )
                                return
                        # Every nudge landed and no user turn appeared. Previously the
                        # loop just ended, so this left no trace despite nothing raising.
                        if not user_turn_landed.is_set():
                            logger.warning(
                                "prompt-pty: Enter-nudge exhausted for %s — %d Enter(s) sent over "
                                "~%.1fs with no exception and the user turn never landed; the bytes "
                                "reached the PTY but the TUI did not submit them",
                                self.id,
                                attempts,
                                attempts * delay,
                            )

                    async def _nudge_submit() -> None:
                        if needs_initial_type:
                            # Composer-gated typed delivery (QA C09b): waits for
                            # the vendor's composer-ready marker before typing
                            # (legacy settle-sleep for pattern-less vendors).
                            if not await self._typed_pty_delivery(message, landed=user_turn_landed):
                                # The gate could not confirm readiness (PTY closed,
                                # or marker never matched). Do NOT dead-end the
                                # turn: type the prompt once blindly so a booted-
                                # but-unrecognized composer still receives it,
                                # then fall through to the Enter-nudge cadence.
                                logger.warning(
                                    "prompt-pty: composer gate did not confirm readiness for %s "
                                    "(%s) — typing the prompt blindly as a last resort (process %s)",
                                    self.id,
                                    worker_type,
                                    self.id,
                                )
                                await _blind_deliver()
                        await _nudge_enter_only()

                    nudge_task = asyncio.create_task(_nudge_submit())

                    last_activity = time.monotonic()
                    while True:
                        # Resolve the transcript lazily — it may not exist until
                        # the worker writes its first line of this turn. A
                        # DERIVED transcript is re-resolved every tick: the
                        # projection only grows when the driver rebuilds it, so
                        # watching its mtime alone would never advance.
                        if resolved_path is None or not resolved_path.exists() or resolved_derived:
                            p, f, descriptor = _resolve_transcript(self)
                            resolved_derived = bool(getattr(descriptor, "derived", False))
                            if p is not None and p.exists():
                                resolved_path, resolved_fmt = p, f
                                last_sig = None  # force a read
                                if descriptor is not None:
                                    await self._persist_transcript_session_id(descriptor)

                        if resolved_path is not None and resolved_path.exists():
                            sig = transcript_change_signature(resolved_path)
                            # Only reparse when the file actually changed.
                            if sig is not None and sig != last_sig:
                                last_sig = sig
                                entries = await transcript.entries(
                                    resolved_path, resolved_fmt, derived=resolved_derived
                                )
                                if len(entries) > emitted:
                                    last_activity = time.monotonic()
                                    provider_turn_complete = False
                                    for entry in entries[emitted:]:
                                        # Codex rollouts expose a durable,
                                        # per-turn completion pair. Capture the
                                        # new turn id before SYSTEM entries are
                                        # filtered as timeline noise, then close
                                        # only on its matching terminal event.
                                        if (
                                            worker_type == "codex"
                                            and entry.kind is EntryKind.SYSTEM
                                            and getattr(entry, "subtype", "") == "event_msg.task_started"
                                        ):
                                            payload = getattr(entry, "payload", None)
                                            turn_id = (
                                                str(payload.get("turn_id") or "") if isinstance(payload, dict) else ""
                                            )
                                            active_codex_turn_id = turn_id or None
                                        # The client echoes the user turn
                                        # optimistically; skip the transcript's
                                        # copy. Its arrival also confirms
                                        # submission to the nudge loop.
                                        if entry.kind is EntryKind.USER_MESSAGE:
                                            if not user_turn_landed.is_set():
                                                # The worker took the prompt: the turn is in flight now,
                                                # not when its next line lands (a running tool writes none).
                                                await self.transition(StatusEvent.TURN_STARTED)
                                            user_turn_landed.set()
                                            # Framework-injected (isMeta) user lines — skill
                                            # bodies, command expansions — are not the client's
                                            # optimistic echo; fall through so the live chat
                                            # renders the same meta chips a reload does (the
                                            # prompt envelope is itself isMeta, but the client
                                            # filters it).
                                            if not getattr(entry, "is_meta", False):
                                                continue
                                        if self._pty_turn_complete(
                                            entry,
                                            worker_type=worker_type,
                                            active_turn_id=active_codex_turn_id,
                                            user_turn_landed=user_turn_landed.is_set(),
                                        ):
                                            provider_turn_complete = True
                                            continue
                                        if entry.kind in _NOISE_KINDS:
                                            continue

                                        for fd in entry_to_flowdata(entry, observation_kind="live"):
                                            await handler.on_flow_data(fd)
                                    emitted = len(entries)
                                    # A stopped turn has no completion marker (Claude, Codex): this stream
                                    # would hold its lock, and the session read ``working``, until inactivity.
                                    if (
                                        user_turn_landed.is_set()
                                        and self.fetch_worker_status() is WorkerStatus.INTERRUPTED
                                    ):
                                        provider_turn_complete = True
                                    if provider_turn_complete:
                                        logger.info(
                                            "prompt-pty: closing stream on %s terminal marker for turn %s (process %s)",
                                            worker_type,
                                            active_codex_turn_id or "current",
                                            self.id,
                                        )
                                        # Preserve the existing PTY success
                                        # frame contract; inactivity remains
                                        # the fallback when turn correlation is
                                        # absent or incomplete.
                                        await handler.on_flow_data(self._pty_inactivity_result(True))
                                        return

                        # A PTY paint is turn activity. Without this the fallback
                        # measures a busy worker as idle (see _pty_change_signature).
                        # NOTE this does not widen any budget: inactivity_timeout is
                        # unchanged, it now just starts from the last sign of life
                        # rather than the last transcript write.
                        pty_sig = _pty_change_signature()
                        if pty_sig is not None and pty_sig != last_pty_sig:
                            last_pty_sig = pty_sig
                            last_activity = time.monotonic()

                        if time.monotonic() - last_activity >= inactivity_timeout:
                            landed = user_turn_landed.is_set()
                            # LAST-RESORT delivery (no new timeout — the existing
                            # inactivity signal is the trigger): a composer-gated
                            # turn reached the inactivity boundary with the user
                            # row still absent AND the prompt was never typed
                            # blindly. The gated delivery is stuck (the composer
                            # marker never matched — regex drift, or an
                            # unrecognized interstitial owns the screen). Cancel
                            # the stuck gated delivery, type the prompt ONCE
                            # blindly, and give the poll loop one more inactivity
                            # window to observe the result before failing.
                            if not landed and needs_initial_type and not blind_delivered.is_set():
                                logger.warning(
                                    "prompt-pty: user turn never landed for %s (%s) — typing the "
                                    "prompt blindly as a last resort before submission-error. "
                                    "Either the prompt was never delivered (composer marker drift, "
                                    "or an unrecognized interstitial owns the screen) or it WAS "
                                    "delivered and the transcript never showed it — check the "
                                    "vendor's transcript resolution before blaming the regex "
                                    "(process %s)",
                                    self.id,
                                    worker_type,
                                    self.id,
                                )
                                if nudge_task is not None and not nudge_task.done():
                                    nudge_task.cancel()
                                    try:
                                        await nudge_task
                                    except BaseException:
                                        pass
                                await _blind_deliver()
                                nudge_task = asyncio.create_task(_nudge_enter_only())
                                last_activity = time.monotonic()
                                await asyncio.sleep(poll_interval)
                                continue
                            logger.info(
                                "prompt-pty: closing stream after %.1fs of transcript inactivity (process %s)",
                                inactivity_timeout,
                                self.id,
                            )
                            # Synthetic end-of-turn marker — wire-format parity
                            # with print mode, whose stream worker emits a real
                            # `result` event at turn end. The PTY transcript has
                            # no such event. Inactivity is a successful turn-end
                            # signal only after the provider transcript contains
                            # this turn's user row; otherwise surface delivery as
                            # an error instead of manufacturing a false success.
                            if not landed:
                                logger.warning(
                                    "prompt-pty: transcript went inactive before the user turn landed (process %s)",
                                    self.id,
                                )
                            await handler.on_flow_data(self._pty_inactivity_result(landed))
                            return
                        await asyncio.sleep(poll_interval)
            except asyncio.CancelledError:
                # ``_stream_body``'s finally cancels this on client disconnect — the
                # only exit here that logged nothing (every ``return`` above does).
                logger.warning(
                    "prompt-pty: turn CANCELLED for %s (%s) — client stream closed "
                    "(navigation / reload / tab close). user_turn_landed=%s, "
                    "nudge_task_done=%s. A prompt already delivered to the PTY but not "
                    "yet submitted is abandoned here with no further retries",
                    self.id,
                    worker_type,
                    user_turn_landed.is_set(),
                    nudge_task.done() if nudge_task is not None else None,
                )
                raise
            except Exception as e:
                logger.exception("prompt-pty: turn error")
                await handler.add_str_to_queue(Exception(f"prompt-pty error: {e}"))
            finally:
                if nudge_task is not None and not nudge_task.done():
                    nudge_task.cancel()
                # Signal end-of-stream to downstream consumers.
                await handler.on_flow_data(None)
                # Broadcast the entity's now-idle state. The lock released when
                # the ``async with lock`` block exited above, so ``is_turn_busy``
                # computes False now — but the readiness/toggle UIs read the AP
                # ENTITY (useEntity), NOT this content stream. Without an explicit
                # entity update the chat⇄terminal toggle stays disabled after a
                # PTY-prompt turn even though the turn is done (the switch_stress
                # "toggle never re-enabled" wedge at running/complete). Best-effort
                # so a client-disconnect cancellation can't mask the teardown.
                try:
                    # The lock is gone: how the turn ended is read now (a failed turn's tail was
                    # masked by the lock while it was held), then broadcast.
                    await self.follow_worker()
                    await self.notify_updated()
                except Exception:
                    logger.debug("prompt-pty: post-turn notify_updated failed", exc_info=True)

        turn_task = asyncio.create_task(_run_turn())
        # A server stop (``stop_prompt_workers``) and the worker's exit (``_end_pty_prompt_turn``) end it.
        _PTY_PROMPT_TURNS[str(self.id)] = turn_task

        def _forget_turn(task: asyncio.Task) -> None:
            if _PTY_PROMPT_TURNS.get(str(self.id)) is task:
                del _PTY_PROMPT_TURNS[str(self.id)]
            _follow_up(task, self.settle_ended_turn)

        turn_task.add_done_callback(_forget_turn)

        async def _stream_body():
            try:
                async for xml_chunk in handler:
                    yield xml_chunk
            finally:
                if not turn_task.done():
                    # Client disconnected — the PTY worker keeps running on its
                    # own; just stop the poller.
                    turn_task.cancel()

        return StreamingResponse(
            _stream_body(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @action.post(action_name="observe-turn")
    async def observe_turn(self, after_entry_id: str | None = None, from_start: bool = False) -> Any:
        """Stream an IN-FLIGHT turn's transcript entries to a client that did
        NOT start it.

        *after_entry_id* is the client's own position: "I already hold this
        transcript entry; send me what follows it". Omit it and the stream
        watermarks at open, which is the historical behaviour — see the
        watermark block below for why that default is wrong for a client that
        learns about a turn late. *from_start* is the position of a client that
        holds no entry at all: everything on disk is sent.

        A turn's content reaches the client that sent it through that client's
        own ``prompt`` response stream. Nobody else has a source: a turn typed
        into the xterm, watched from a second tab, or driven by a background
        worker leaves every other surface on a stale list until something
        force-reloads history at turn end. This is that missing source, and it
        is deliberately a PULL: it exists only while a surface is actually
        looking, so a session nobody is watching costs nothing at all.

        Read-only by construction. It takes no prompt lock, registers no worker,
        and mutates no state — so it can never 409, never delays the turn it is
        watching, and two observers cannot conflict.

        Ends on whichever signal is AUTHORITATIVE for this transport, plus the
        client hanging up (Starlette cancels the generator on disconnect,
        exactly as an aborted ``prompt`` is torn down). There is no duration
        argument — the turn's end is the signal:

        * **PTY** → a provider message-end marker (:meth:`_pty_turn_complete`)
          AND ``is_turn_busy`` false. Neither alone is sufficient: the marker
          fires per assistant message (a multi-step turn emits several), and the
          predicate falls through to the transcript tail for an interactive
          worker, which reads idle for a beat between a tool result and the next
          model output. Closing early is not merely cosmetic — the client
          re-opens, re-watermarks, and skips whatever landed in the gap.
        * **headless** → ``is_turn_busy`` alone, exact by construction for CLI
          mode: the prompt lock, the registered worker, or ``_turn_in_flight``
          spans the whole turn (see the predicate's own note on the tail signal
          being PTY-only). A headless turn writes no provider marker.
        """
        if self.hub_route:
            return await self._relay_stream("observe-turn")
        from starlette.responses import StreamingResponse  # local import — starlette is an app-layer dep

        from flow_sdk.builtin.agentic_process.cli_drivers.claude.session_history import (
            entry_to_flowdata,
        )
        from flow_sdk.transcript_analyzer.follow import FollowedTranscript
        from flow_sdk.transcript_analyzer.resolver import transcript_change_signature

        poll_interval = 0.3
        worker_type = self.driver.name
        noise = live_stream_noise_kinds()
        handler = StreamingResponseHandler()

        transcript = FollowedTranscript(worker_type, self.session_id or "")
        path, fmt, descriptor = _resolve_transcript(self)
        derived = bool(getattr(descriptor, "derived", False))
        # Where this stream starts.
        #
        # DEFAULT (no ``after_entry_id``) — watermark at open: the caller's pane
        # loads history on mount, so everything up to now is already on screen.
        # Stream only what the turn appends from here. That assumption holds
        # exactly when mount and open coincide (a second tab opening mid-turn).
        # It is FALSE for a client that learns about a turn late — a prompt
        # drained from the queue, say — where the pane mounted long before the
        # turn existed, so "everything up to now" silently includes content
        # nobody has ever seen. Measured: the drained prompt and the turn's
        # first output are always already on disk by the time ``busy`` reaches
        # the client (it is broadcast from the DEBOUNCED transcript flush), so
        # this watermark classifies the turn's own head as history (FLOWPAD-1981).
        #
        # ``after_entry_id`` fixes that by asking instead of guessing: the client
        # states the last entry it holds and the stream resumes after it. The
        # server has no way to know this on its own — only the client knows what
        # is on its screen.
        #
        # An UNKNOWN id degrades to the watermark-at-open default rather than
        # replaying from zero: a stale, rotated, or foreign id should behave like
        # today, never flood a pane with the whole session.
        entries_at_open = (
            await transcript.entries(path, fmt, derived=derived) if path is not None and path.exists() else []
        )
        emitted = len(entries_at_open)
        if from_start:
            # The client holds NOTHING of this session — it mounted before the transcript existed,
            # or on a session another process runs — so everything on disk is news to it.
            emitted = 0
        elif after_entry_id:
            # Scan from the tail: the client's position is far likelier to be
            # recent, and the last match wins if an id somehow repeats.
            for index in range(len(entries_at_open) - 1, -1, -1):
                entry = entries_at_open[index]
                if after_entry_id in (getattr(entry, "id", None), getattr(entry, "entry_id", None)):
                    emitted = index + 1
                    break

        async def _observe(*, live: bool) -> None:
            """Pump the transcript into the stream.

            ``live`` False means the stream was opened AFTER the turn ended and
            exists only to hand over the backlog the client is behind: flush one
            pass and close, never poll for a turn that is not coming.
            """
            nonlocal emitted
            try:
                last_sig: "tuple | None" = None
                saw_marker = False
                while True:
                    # A derived transcript is rebuilt by the driver, so it must
                    # be re-resolved every tick (see ``TranscriptDescriptor``).
                    if derived or path is None or not path.exists():
                        p, p_fmt, p_descriptor = _resolve_transcript(self)
                        p_derived = bool(getattr(p_descriptor, "derived", False))
                    else:
                        p, p_fmt, p_derived = path, fmt, derived
                    if p is not None and p.exists():
                        sig = transcript_change_signature(p)
                        if sig is not None and sig != last_sig:
                            last_sig = sig
                            entries = await transcript.entries(p, p_fmt, derived=p_derived)
                            fresh, emitted = entries[emitted:], max(emitted, len(entries))
                            for entry in fresh:
                                if entry.kind in noise:
                                    continue
                                if self._pty_turn_complete(
                                    entry,
                                    worker_type=worker_type,
                                    active_turn_id=None,
                                    user_turn_landed=True,
                                ):
                                    # A marker means "a message completed", not
                                    # "the turn is over" — claude writes one per
                                    # assistant segment, so a multi-step turn
                                    # emits several. Remember it and let the
                                    # liveness check below decide; returning here
                                    # ends the stream mid-turn and the client's
                                    # re-open re-watermarks past whatever lands
                                    # in the gap.
                                    saw_marker = True
                                    continue
                                for fd in entry_to_flowdata(entry, observation_kind="live"):
                                    await handler.on_flow_data(fd)
                    if not live:
                        # Backlog-only stream (see ``live``): the pass above just
                        # flushed everything after the client's stated position
                        # and there is no turn to follow. Closing here is what
                        # makes the short-turn case terminate — the liveness
                        # check below needs a provider marker, which a stream
                        # opened after the marker was already on disk never sees.
                        return
                    # Neither signal is sufficient alone for a PTY: the provider
                    # marker fires per message, and ``is_turn_busy`` falls through
                    # to the transcript tail, which reads idle for a beat between
                    # a tool result and the next model output. Together they are
                    # exact — a completed message AND nothing running. Headless
                    # writes no marker, but there ``is_turn_busy`` is exact on its
                    # own (lock / registered worker / ``_turn_in_flight`` span the
                    # whole turn; see the predicate's note on the tail being
                    # PTY-only).
                    if (saw_marker or not self.pty_mode) and not is_turn_busy(self):
                        return
                    await asyncio.sleep(poll_interval)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("AgenticProcess %s: observe-turn poller failed", self.id, exc_info=True)
            finally:
                await handler.on_flow_data(None)

        # ``busy`` gates whether there is a turn to FOLLOW — not whether there is
        # anything to SEND. A client that states ``after_entry_id`` can be behind
        # entries that are already on disk, and a SHORT turn is routinely over
        # before that client ever opens the stream: ``busy`` reaches it from the
        # DEBOUNCED transcript flush, so the open loses the race by construction.
        # Gating the whole stream on liveness threw the stated position away and
        # closed empty — the drained prompt and its answer then appeared only on
        # a manual refresh (PR #354 review). Serve the backlog first; only then
        # is "nothing running" also "nothing to say".
        busy_at_open = is_turn_busy(self)
        backlog = len(entries_at_open) - emitted
        if busy_at_open or backlog > 0:
            observe_task = asyncio.create_task(_observe(live=busy_at_open))
        else:
            # Nothing running and nothing unseen: hand back an empty,
            # already-closed stream rather than an error — a caller racing the
            # end of a turn is normal, not a fault.
            observe_task = None
            await handler.on_flow_data(None)

        async def _stream_body():
            try:
                async for xml_chunk in handler:
                    yield xml_chunk
            finally:
                if observe_task is not None and not observe_task.done():
                    # Client went away (unmounted / navigated). The worker keeps
                    # running; just stop watching it.
                    observe_task.cancel()

        return StreamingResponse(
            _stream_body(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # ── Plan mode ─────────────────────────────────────────────────────────────

    @action.post(action_name="execute-plan")
    async def execute_plan(
        self,
        file_path: str,
        clear_context: bool = False,
    ) -> ApiSuccessResponse | ApiFailResponse:
        """Tell Claude to execute the plan.

        If clear_context=True, inject '/clear' first. The ExitPlanMode
        permission prompt is answered by the user in the terminal — Flowpad does
        not pre-approve it.
        """
        if not file_path:
            return ApiFailResponse(message="file_path is required")

        try:
            if clear_context:
                await self.inject("/clear")
                await asyncio.sleep(1)

            prompt = f"Update the plan in {file_path} based on comments marked as <plan-note>...</plan-note>, if any, then execute plan"
            await self.inject(prompt)
            await asyncio.sleep(1.5)

            from flow_sdk.assets.document import DocumentPatch, update_document

            if Path(file_path).exists():
                update_document(Path(file_path), DocumentPatch(set_fields={"executed": True}))

            return ApiSuccessResponse(data={"injected": True})
        except Exception as e:
            logger.exception(f"AgenticProcess {self.id} execute-plan error: {e}")
            return ApiFailResponse(message=str(e))

    @action.post(action_name="update-plan")
    async def update_plan(
        self,
        file_path: str,
    ) -> ApiSuccessResponse | ApiFailResponse:
        """Tell Claude to update the plan based on <plan-note> annotations."""
        if not file_path:
            return ApiFailResponse(message="file_path is required")

        try:
            prompt = f"Update the plan in {file_path} based on comments marked as <plan-note>...</plan-note>"
            await self.inject(prompt)

            return ApiSuccessResponse(data={"ok": True})
        except Exception as e:
            logger.exception(f"AgenticProcess {self.id} update-plan error: {e}")
            return ApiFailResponse(message=str(e))

    @property
    def transcript(self):
        """Resolved transcript descriptor for this process, if one exists."""
        try:
            return self.driver.transcript_descriptor(self)
        except Exception:
            logger.debug("AgenticProcess %s transcript: driver lookup failed", self.id, exc_info=True)
            return None

    @property
    def transcript_path(self) -> Path | None:
        try:
            return transcript_cache.transcript_path(self)
        except Exception:
            logger.debug("AgenticProcess %s transcript_path: driver lookup failed", self.id, exc_info=True)
            return None

    def _load_transcript(self, descriptor=None, *, prompts_only: bool = False) -> "AgentTranscriptFile | None":
        """Worker-agnostic transcript loader.

        Resolves the JSONL via the vendor driver and parses it through the
        analyzer using the descriptor's native format. Returns None if no
        session is attached or the file is missing.

        Per-request load, and the parse is EAGER and linear in file size — ~1s
        for an 80MB session, on the caller's thread. Anything on the event loop
        wants :meth:`_current_transcript`, which reuses the streamer's copy.
        """
        from flow_sdk.transcript_analyzer import AgentTranscriptFile

        descriptor = descriptor or self.transcript
        if descriptor is None or not descriptor.path.exists():
            return None
        try:
            return AgentTranscriptFile(
                self.driver.name,
                descriptor.path,
                session_id=descriptor.session_id,
                transcript_format=descriptor.format,
                prompts_only=prompts_only,
            )
        except ValueError:
            # Parser DISPATCH failed — an unregistered worker/format, i.e. our
            # bug, not a bad file. It stays non-fatal (a transcript we cannot
            # read must not break the caller), but it is logged at WARNING with
            # the pair that missed: at debug level this was invisible, and a
            # silent None here surfaces as an agent that answered nothing.
            logger.warning(
                "AgenticProcess %s _load_transcript: no parser for worker=%r format=%r",
                self.id,
                self.driver.name,
                descriptor.format,
                exc_info=True,
            )
            return None
        except Exception:
            logger.debug("AgenticProcess %s _load_transcript: parse failed", self.id, exc_info=True)
            return None

    async def adopt_discovered_session(self, descriptor=None) -> str | None:
        """Discover this process's native session through its driver and adopt it.

        For a harness that mints its id after launch. Returns the adopted id, or
        None when the transcript is not discoverable yet. ``descriptor`` is what
        the caller already discovered.
        """
        descriptor = descriptor or await asyncio.to_thread(lambda: self.transcript)
        if descriptor is None or not descriptor.session_id:
            return None
        # Discovery can match by cwd and launch time, which finds a sibling's
        # session as readily as our own.
        if await self._another_process_owns(descriptor.session_id):
            return None
        await self._persist_transcript_session_id(descriptor)
        return self.session_id if self.session_id == descriptor.session_id else None

    async def _another_process_owns(self, session_id: str) -> bool:
        """A session another process already owns is never ours to adopt."""
        owners = await AgenticProcess.local_owners_of_session(session_id)
        return any(owner.id != self.id for owner in owners)

    async def live_session_id(self, shell: "Shell | None" = None) -> str | None:
        """The session this process's running worker reports now, or None when its harness does
        not say (``live_session_id`` is optional on a driver) or no worker runs."""
        report = getattr(self.driver, "live_session_id", None)
        if report is None:
            return None
        shell = shell or await self.shell()
        if shell is None or not shell.worker_pid:
            return None
        return await asyncio.to_thread(report, shell.worker_pid)

    async def adopt_live_session(self) -> None:
        """Follow the worker when its harness moved it to another session id.

        Claude does it by itself: resuming under another account, or a typed ``/branch``, copies
        the conversation into a new session and the worker goes on there. A process left on the
        old id shows a transcript that stopped, and its next ``--resume`` copies the session again.
        """
        live = await self.live_session_id()
        if not live or live == self.session_id or await self._another_process_owns(live):
            return
        if self.adopt_worker_session(live):
            await self.save()

    async def adopt_continued_session(self) -> None:
        """Before a launch, follow the conversation to the session its harness moved it to.

        A move is followed while its worker runs (``adopt_live_session``). One made while nothing
        followed it leaves the process on the old id, and ``--resume`` brings back the conversation
        as it was before the move.
        """
        report = getattr(self.driver, "continued_session_id", None)
        moved = await asyncio.to_thread(report, self) if report is not None and self.session_id else None
        if moved and not await self._another_process_owns(moved) and self.adopt_worker_session(moved):
            await self.save()

    async def _persist_transcript_session_id(self, descriptor) -> None:
        """Adopt a session id discovered in the on-disk transcript (PTY resume
        rotation). Routed through ``adopt_worker_session`` — the single owner
        of session-rotation restart bookkeeping — which patches only the
        session-derived snapshot fields. The previous inline version refreshed
        ``last_started_hash`` from the FULL live payload, silently blessing
        any genuine config drift (and leaving ``last_started_snapshot`` stale,
        so restart-info diffs contradicted the flag)."""
        if descriptor is None or not descriptor.session_id:
            return
        if not self.adopt_worker_session(descriptor.session_id):
            return
        try:
            await self.save()
        except Exception:
            # WARNING so resume-from-transcript regressions surface.
            logger.warning(
                "AgenticProcess %s transcript: session_id save failed",
                self.id,
                exc_info=True,
            )

    @action.post(action_name="transcript")
    async def transcript_action(self) -> ApiSuccessResponse | ApiFailResponse:
        """Generic transcript surface dispatched by sub-path.

        Reads what the sub-path needs, off the streamer's copy when one is live:

          * ``transcript/plan``   → resolve + persist + return latest plan.
          * ``transcript/prompts`` → return the user-prompt list.

        New sub-actions hang off the same loader without re-parsing.
        """
        request_info = get_current_request_info()
        sub_path_raw = (request_info.sub_path or "").strip("/").lower() if request_info else ""
        try:
            sub_path = TranscriptSubpath(sub_path_raw)
        except ValueError:
            sub_path = None

        descriptor = self.transcript
        await self._persist_transcript_session_id(descriptor)
        if sub_path is TranscriptSubpath.PLAN:
            return await self._transcript_plan(await self._caught_up_transcript(whole=False))
        if sub_path in {TranscriptSubpath.PROMPT, TranscriptSubpath.PROMPTS}:
            return self._transcript_prompts(await self._caught_up_prompts())
        if sub_path is TranscriptSubpath.FULL:
            return self._transcript_full(await self._caught_up_transcript(), descriptor)
        return ApiFailResponse(message=f"unknown transcript sub-path: {sub_path_raw!r}")

    async def _transcript_plan(
        self,
        transcript: "AgentTranscriptFile | None",
    ) -> ApiSuccessResponse | ApiFailResponse:
        """Resolve the latest plan, persist ``plan_path`` (existence-gated),
        make sure the file has its ``plan`` row, and return it as a Markdown.

        Resolution order for the path:
          1. ``transcript.latest_plan`` — an ``ExitPlanModeEntry`` emitted by
             either worker's parser (Claude from its ``ExitPlanMode`` tool;
             Codex synthesized from a ``<proposed_plan>`` marker).
             ``plan_file_path`` is the on-disk file the worker wrote — Claude
             writes directly; Codex's stream worker writes when it sees the
             marker on its JSONL stream.
          2. ``self.plan_path`` if already set (cache fallback).
          3. Most recent ``plan_mode`` attachment's ``planFilePath`` (Claude
             interactive PTY plan-mode).

        Existence on disk is the single gate for persisting ``plan_path`` —
        this keeps ``hasPlan = !!plan_path`` honest. Self-heals: clears a
        stale ``plan_path`` if the file is missing.
        """
        from flow_sdk.transcript_analyzer.entries.exit_plan_mode import ExitPlanModeEntry

        plan_file_path = ""

        if transcript is not None:
            latest = transcript.latest_plan
            if isinstance(latest, ExitPlanModeEntry):
                plan_file_path = latest.plan_file_path

        if not plan_file_path:
            plan_file_path = self.plan_path or ""

        if not plan_file_path:
            plan_file_path = self.plan_path_from_attachments(transcript)

        if not plan_file_path or not Path(plan_file_path).exists():
            if self.plan_path:
                self.plan_path = None
                try:
                    await self.save()
                except Exception:
                    logger.warning(
                        "AgenticProcess %s transcript/plan: clear stale plan_path failed", self.id, exc_info=True
                    )
            return ApiSuccessResponse(data={"markdown": None, "plan_path": None})

        if self.plan_path != plan_file_path:
            self.plan_path = plan_file_path
            try:
                await self.save()
            except Exception:
                logger.warning("AgenticProcess %s transcript/plan: save plan_path failed", self.id, exc_info=True)

        try:
            from flow_sdk.fs_store.fs_ref import FSRef as _FSRef
            from flow_sdk.fs_store.indexer.reconcile import reconcile
            from flow_sdk.fs_store.indexer.roots import classify_path
            from flow_sdk.fs_store.schema_registry import SchemaRegistry
            from flow_sdk.fs_store.transcript_indexer.handlers.plan_handler import resolve_plan

            await resolve_plan(plan_file_path)

            # extract_markdown requires a resolved id (capsule refactor 4f94fb92
            # made it a positional arg). Resolve it READ-ONLY (adopted
            # frontmatter id, else the stable uuid5(path)) — the plan file is a
            # transient Claude transcript artifact we must not mutate with an
            # identity write.
            info = SchemaRegistry.get("markdown")
            ref = _FSRef(Path(plan_file_path), read_only=True)
            rec = info.record_for(ref, reconcile(info, info.layout_for(ref), None, None, write=False, ref=ref))
            if rec is None:
                return ApiFailResponse(message=f"could not parse {plan_file_path}")
            # Read, never saved: a file has one id and an id has one row, so a saved
            # Markdown would re-type the plan's own row. The answer still carries
            # the fields a save fills in.
            source = rec.asset_ref.path
            rec.scope = getattr(rec, "scope", None) or classify_path(source)
            rec.updated_date = datetime.fromtimestamp(os.path.getmtime(source), tz=timezone.utc)
            rec.sync_from_entity(Entity._build_from_fs_record(rec))
            return ApiSuccessResponse(data={"markdown": rec.meta_dict(), "plan_path": plan_file_path})
        except Exception as e:
            logger.exception("AgenticProcess %s transcript/plan error: %s", self.id, e)
            return ApiFailResponse(message=str(e))

    def _transcript_prompts(self, prompts: "list[UserMessageEntry]") -> ApiSuccessResponse:
        """Return the user-prompt list straight from the transcript.

        Filters applied by ``AgentTranscriptFile.prompts`` (sidechain, empty,
        Claude Code synthetic markers). Output shape mirrors the entry's
        ``to_dict()`` envelope so the TS analyzer mirror's ``fromJson``
        factory can hydrate ``UserMessageEntry`` instances directly.
        """
        return ApiSuccessResponse(data={"prompts": [e.to_dict() for e in prompts]})

    def _transcript_full(
        self,
        transcript: "AgentTranscriptFile | None",
        descriptor=None,
    ) -> ApiSuccessResponse:
        if transcript is None or descriptor is None:
            return ApiSuccessResponse(
                data={
                    "worker_type": self.driver.name,
                    "session_id": self.session_id,
                    "path": None,
                    "transcript_path": None,
                    "transcript_format": None,
                    "transcript_source": None,
                    "header": {},
                    "entries": [],
                }
            )
        path = str(descriptor.path)
        return ApiSuccessResponse(
            data={
                "worker_type": self.driver.name,
                "session_id": transcript.session_id or descriptor.session_id,
                "path": path,
                "transcript_path": path,
                "transcript_format": descriptor.format.value,
                "transcript_source": descriptor.source.value,
                "header": self._transcript_header(transcript),
                "entries": [e.to_dict() for e in transcript.entries],
            }
        )

    @staticmethod
    def plan_path_from_attachments(transcript: "AgentTranscriptFile | None") -> str:
        """Newest ``plan_mode`` attachment's ``planFilePath``, or ``""``.

        Claude Code announces the plan file on a ``plan_mode`` ATTACHMENT when the
        turn ENTERS plan mode; the later ``ExitPlanMode`` tool_use carries only the
        ``plan`` prose and no ``planFilePath`` at all. So for an ordinary plan-mode
        turn this attachment is the only place the path ever appears.

        Both plan-detection paths resolve through here — the pull action
        (``transcript/plan``) and the live streamer flush
        (``_process_transcript_entries``). They used to disagree: the pull path had
        this fallback and the push path did not, so a plan detected mid-session
        never persisted ``plan_path`` and the ribbon's Open-Plan chip only appeared
        after a reload (FLOWPAD-1972).
        """
        return transcript.announced_plan_path if transcript is not None else ""

    def _transcript_header(self, transcript: "AgentTranscriptFile") -> dict[str, Any]:
        meta = transcript._session_meta_payload()
        if not meta:
            return {}
        out: dict[str, Any] = {}
        for key in ("cwd", "cli_version", "originator", "model_provider"):
            value = meta.get(key)
            if value:
                out[key] = value
        git = meta.get("git")
        if isinstance(git, dict):
            out["git"] = {k: v for k, v in git.items() if k in {"branch", "commit_hash", "repository_url"} and v}
        return out

    @action.post(action_name="get-plan")
    async def get_plan(self) -> ApiSuccessResponse | ApiFailResponse:
        """Back-compat alias for ``transcript/plan`` — delegates to the new
        action so existing TS callers (``process.getPlan()``) keep working.
        """
        descriptor = self.transcript
        await self._persist_transcript_session_id(descriptor)
        return await self._transcript_plan(await self._caught_up_transcript(whole=False))

    # ── State ─────────────────────────────────────────────────────────────────

    @action.post(action_name="load-embedded-subagent")
    async def load_embedded_subagent_action(
        self, asset_ref: str = "", set_ap_persona: bool = False
    ) -> "ApiSuccessResponse | ApiFailResponse":
        return await self.asset_workspace.load_embedded_subagent_action(
            asset_ref=asset_ref, set_ap_persona=set_ap_persona
        )

    @action.post(action_name="load-embedded-skill")
    async def load_embedded_skill_action(self, asset_ref: str = "") -> "ApiSuccessResponse | ApiFailResponse":
        return await self.asset_workspace.load_embedded_skill_action(asset_ref=asset_ref)

    async def load_skill(self, skill: "Any") -> "ApiSuccessResponse | ApiFailResponse":
        return await self.asset_workspace.load_skill(skill=skill)

    def load_embedded_subagent(self, agent: "Any") -> None:
        return self.asset_workspace.load_embedded_subagent(agent=agent)

    def get_agents_json(self) -> "dict | None":
        return self.asset_workspace.get_agents_json()

    # ── Embedded assets ────────────────────────────────────────────────────────
    # Unified attach/detach for agents, skills, and any future file-backed entity.
    # Materializes the entity's files under <record_dir>/assets/.claude/<type>/… so
    # Claude discovers them via `--add-dir <record_dir>/assets`.

    @property
    def asset_workspace(self) -> ProcessAssets:
        return ProcessAssets(self)

    @property
    def embedded_assets(self) -> AssetDir | None:
        return self.asset_workspace.embedded_assets

    @property
    def process_assets(self) -> AssetDir | None:
        """Canonical process-owned asset workspace (lazy)."""
        return self.embedded_assets

    def ensure_embedded_assets(self) -> AssetDir:
        return self.ensure_process_assets()

    def ensure_process_assets(self) -> AssetDir:
        return self.asset_workspace.ensure_process_assets()

    @property
    def instructions(self) -> str | None:
        value = (self.context_data or {}).get("instructions")
        return str(value) if value is not None else None

    @instructions.setter
    def instructions(self, value: str | None) -> None:
        context = dict(self.context_data or {})
        if value is None:
            context.pop("instructions", None)
        else:
            context["instructions"] = value
        self.context_data = context

    async def prepare_process_assets(self) -> PreparedProcessAssets:
        return await self.asset_workspace.prepare_process_assets()

    async def prepare_system_instruction_assets(self) -> SystemInstructionAssets | None:
        """Compatibility instruction-only preparation entry point."""
        return await self.asset_workspace._prepare_system_instruction_assets()

    @cached_property
    def hooks(self) -> "ProcessHooksManager":
        """This process's hooks — the ``HooksManager`` for Process scope.

        Its global counterpart is ``get_hook_manager(worker_type)``. Same
        interface; the difference is only the target and which cells the harness
        declares.
        """
        from flow_sdk.builtin.hooks.process_manager import ProcessHooksManager

        return ProcessHooksManager(self)

    def resolved_mcp_servers(self) -> tuple["McpSpec", ...]:
        """The MCP servers this process launches with, deduped by name.

        An agent's servers are COPIED onto ``mcp_servers`` when the process is
        created (``Deployment.create_process``), not unioned in here — so a
        process keeps the set its agent had at creation, and editing the agent
        afterwards does not silently re-arm a running process. A process may add
        its own on top; first wins on a name clash, so the agent's survives.
        """
        from flow_sdk.builtin.agentic_process.cli_drivers.mcp_projection import (  # noqa: PLC0415
            dedupe_by_name,
        )

        return tuple(dedupe_by_name([*(self.mcp_servers or []), *self.asset_workspace.embedded_mcp_specs()]))

    def _require_mcp_support(self) -> None:
        driver = self.driver
        if not bool(getattr(driver, "supports_process_mcp", False)):
            raise NotImplementedError(
                f"{getattr(driver, 'name', self.worker_type)} does not support per-process MCP servers"
            )

    async def add_mcp(self, spec: "McpSpec") -> bool:
        """Attach one MCP server to this process; return whether it changed.

        Does NOT restart. MCP is resolved once at worker boot, so a running
        worker keeps the tool set it launched with — the caller sees
        ``restart_required`` flip and decides when to bounce. On the headless
        vendors the next turn is a fresh exec, so it costs nothing there.
        """
        self._require_mcp_support()
        # Render once here so a spec this harness cannot express (e.g. a dotted
        # name under codex) is refused at attach time rather than at spawn.
        self.driver.prepare_process_mcp([spec])
        current = list(self.mcp_servers or [])
        if any(existing == spec for existing in current):
            return False
        self.mcp_servers = [s for s in current if s.name != spec.name] + [spec]
        await self.save()
        return True

    async def remove_mcp(self, name: str) -> bool:
        """Detach one MCP server by name; return whether it changed."""
        self._require_mcp_support()
        current = list(self.mcp_servers or [])
        remaining = [s for s in current if s.name != name]
        if len(remaining) == len(current):
            return False
        self.mcp_servers = remaining
        await self.save()
        return True

    async def set_hook(self, event: HookEventType | str) -> bool:
        """Persist one process-local hook intent; return whether it changed."""
        return await self.hooks._set(event, enabled=True, scope=None)

    async def remove_hook(self, event: HookEventType | str) -> bool:
        """Remove one process-local hook intent; return whether it changed."""
        return await self.hooks.remove(event)

    def register_callback(self, callback) -> Callable[[], None]:
        """Subscribe to every hook delivered to this process."""
        return self.hooks.set_callback(callback)

    def enable_worker_report_hooks(self) -> None:
        """Have the worker report what its transcript does not show in time, where
        its driver can: the moment it blocks on a question (``PreToolUse`` for
        ``USER_INPUT_TOOLS``) or on a permission prompt (``PermissionRequest``), and the
        background work still running when a turn ends (``Stop``).

        Set by every launch of a person's session (``prepare_process_assets``),
        before the restart snapshot is taken, so it never flips ``restart_required``.
        """
        from flow_sdk.builtin.hooks.types import HookScope  # noqa: PLC0415

        supported = self.hooks.supported_events(HookScope.PROCESS)
        wanted = {e.value for e in (HookEventType.PRE_TOOL_USE, HookEventType.STOP) if e in supported}
        if HookEventType.PERMISSION_REQUEST in supported and self._may_ask_permission():
            wanted.add(HookEventType.PERMISSION_REQUEST.value)
        events = set(self.process_hook_events or [])
        if not wanted <= events:
            self.process_hook_events = sorted(events | wanted)

    async def _note_pending_user_input(self, raw: dict) -> None:
        """Record the question a ``PreToolUse`` hook reports the worker is blocked on."""
        tool_name = raw.get("tool_name")
        tool_use_id = raw.get("tool_use_id")
        if tool_name not in USER_INPUT_TOOLS or not tool_use_id:
            return
        pending = {
            "tool_use_id": tool_use_id,
            "tool_name": tool_name,
            "input": raw.get("tool_input") or {},
            "session_id": self.session_id,  # its answer lands in this session's transcript, not a later one's
        }
        path = self.transcript_path
        try:
            pending["offset"] = path.stat().st_size if path is not None else 0  # the answer lands after this
        except OSError:
            pending["offset"] = 0
        await self._note_in_context(PENDING_USER_INPUT_KEY, pending)
        # The hook is the moment it asks: the status says so now, not at the next transcript flush.
        await self.transition(self._asked_event())

    def _may_ask_permission(self) -> bool:
        """Its worker can stop on a permission prompt: always with Claude, whose safety check asks even with full
        access; the others only without it."""
        full_access = (self.cli_config or {}).get("permission_mode", "bypassPermissions") == "bypassPermissions"
        return not full_access or getattr(self.driver, "asks_with_full_access", False)

    async def permission_asked(self, tool_name: str, tool_input: dict) -> None:
        """The worker shows a permission prompt in its terminal. A question or a plan raises the same signal, and
        is told by its own (``_note_pending_user_input``)."""
        if tool_name in USER_INPUT_TOOLS or not (self.pty_mode and self.shell_id):
            return
        permission_wait.note(self, tool_name, tool_input)
        await self.transition(StatusEvent.PERMISSION_ASKED)

    @classmethod
    async def permission_key(cls, shell_id: str, data: bytes) -> None:
        """What the person typed in this terminal. A key that answers its permission prompt sends the worker back
        to work: a command that runs for long writes nothing until it ends."""
        process_id = permission_wait.answered_by(shell_id, data)
        process = await cls.get_by_id(process_id) if process_id else None
        if process is not None:
            await process.transition(StatusEvent.TURN_STARTED)

    async def _note_background_tasks(self, raw: dict) -> None:
        """Record the background work a ``Stop`` hook says is still running.

        Every turn end reports the whole current list, and the end of each piece
        of work wakes the worker for a turn of its own, so the list empties by
        itself. It is stamped with the worker that reported it: work never
        outlives its worker. What the worker lists but is not its work in progress
        (a ``!`` command the person left hanging, an idle teammate) must not keep a
        finished session out of "Needs you", or make closing its tab ask.
        """
        tasks = [
            {
                "id": str(t.get("id") or ""),
                "type": str(t.get("type") or ""),
                "description": str(t.get("description") or ""),
            }
            for t in raw.get("background_tasks") or []
            if isinstance(t, dict) and t.get("status") == "running"
        ]
        if tasks:
            tasks = await asyncio.to_thread(self._work_in_progress, tasks)
        if tasks == self.background_tasks():
            return
        started_at = (self.context_data or {}).get(AgenticProcessContextKey.WORKER_STARTED_AT.value)
        # Notifies: the worker status just changed with no transcript row.
        await self._note_in_context(
            BACKGROUND_TASKS_KEY, {"worker_started_at": started_at, "tasks": tasks} if tasks else None
        )

    async def _note_in_context(self, key: str, value: dict | int | None) -> None:
        """Write the one ``context_data`` key a hook reported (None removes it) and announce the row as it is then.

        Never a whole-row save: every other field on this copy may be older than the row, and the save
        keeps the database writer through the record mirror and the search index.
        """
        context = {k: v for k, v in (self.context_data or {}).items() if k != key}
        self.context_data = context if value is None else {**context, key: value}
        await self.save_fields({f"context_data.{key}": value})

    def background_tasks(self) -> list[dict]:
        """The background work the CURRENT worker last reported as still running."""
        reported = (self.context_data or {}).get(BACKGROUND_TASKS_KEY)
        if not isinstance(reported, dict):
            return []
        started_at = (self.context_data or {}).get(AgenticProcessContextKey.WORKER_STARTED_AT.value)
        if reported.get("worker_started_at") != started_at:
            return []
        return list(reported.get("tasks") or [])

    def pending_user_input(self) -> dict | None:
        """The question or permission prompt still waiting for its answer, or None.

        Waiting means the transcript has no result for the call yet — an answer
        typed in the terminal lands there, and so does Claude's own
        ``[Tool call interrupted]`` once a resumed session moves past it.
        """
        pending = (self.context_data or {}).get(PENDING_USER_INPUT_KEY)
        if self.launch_blocked():
            return pending  # waits until the screen watcher sees the prompt leave
        if (permission := permission_wait.open_for(self)) is not None:
            return permission
        if not isinstance(pending, dict) or not pending.get("tool_use_id"):
            return None
        # Asked in an earlier session (or before the stamp existed): the next session never answers it.
        if pending.get("session_id") != self.session_id:
            return None
        path = self.transcript_path
        if path is not None:
            needle, offset = f'"tool_use_id":"{pending["tool_use_id"]}"'.encode(), pending.get("offset", 0)
            if transcript_cache.settled_read(
                path, ("answered", needle, offset), lambda: _transcript_has_after(path, needle, offset)
            ):
                return None
        return {k: pending[k] for k in ("tool_use_id", "tool_name", "input") if k in pending}

    async def on_hook(self, data: AgentHookData):
        """Emit and dispatch one canonical, process-targeted hook event.

        Returns whatever a callback answered (``None`` when nobody has an
        opinion, which is the common observer case).
        """
        from flow_sdk.builtin.hooks.manager import normalize_event

        if data.agentic_process_id != str(self.id):
            raise ValueError("agent hook target does not match process")
        event = normalize_event(data.hook_data.get("hook_event_name"))
        self.hooks.require(event)
        if event.value not in (self.process_hook_events or []):
            raise ValueError(f"process hook event is not configured: {event.value}")
        if event is HookEventType.PRE_TOOL_USE:
            await self._note_pending_user_input(data.hook_data.get("raw_hook_data") or {})
        elif event is HookEventType.PERMISSION_REQUEST:
            raw = data.hook_data.get("raw_hook_data") or {}
            await self.permission_asked(str(raw.get("tool_name") or ""), raw.get("tool_input") or {})
        elif event is HookEventType.STOP:
            raw = data.hook_data.get("raw_hook_data") or {}
            idle_rest.note_turn_end(self.id)
            await self._note_background_tasks(raw)
            schedules = len(raw.get("session_crons") or [])
            if schedules != (self.context_data or {}).get(idle_rest.SCHEDULES_KEY):
                await self._note_in_context(idle_rest.SCHEDULES_KEY, schedules)

        payload = data.model_dump(mode="python")
        try:
            from flow_sdk.external_apis.llm.llm_drivers.flow_data import (
                FlowData,
                FlowDataSource,
                FlowDataType,
                FlowElementType,
            )

            flow_data = FlowData(
                flow_value=payload,
                attributes={
                    "element-type": FlowElementType.STATUS,
                    "data-type": FlowDataType.OBJECT,
                    "source": FlowDataSource.WEBSOCKET,
                    "kind": "process_hook",
                    "subtype": event.value,
                },
            )
            await self.emit_flow_data(flow_data.model_dump(mode="python"))
        except Exception:
            logger.exception("process hook FlowData emission failed for %s", self.id)
        answer = await self.hooks.deliver(data)
        if answer is None and event is HookEventType.USER_PROMPT_SUBMIT:
            answer = await self._display_context_for_prompt()
        return answer

    async def _display_context_for_prompt(self):
        """Built-in ``UserPromptSubmit`` answer: hand the agent a changed display context.

        Runs after registered callbacks, so an explicit answer wins. Marks the
        context delivered (an authoritative display save) so the same page state
        is not re-sent on every turn.
        """
        from flow_sdk.builtin.hooks.types import ContextResponse  # noqa: PLC0415

        text, recorded = take_prompt_context(self.context_data)
        if text is None:
            return None
        self.context_data = recorded
        try:
            await self._save_display_authoritative()
        except Exception:
            logger.warning("display context: delivered-mark persist failed", exc_info=True)
        return ContextResponse(additional_context=text)

    @action.post(action_name="set-hook")
    async def _http_set_hook(self) -> ApiSuccessResponse | ApiFailResponse:
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        try:
            changed = await self.set_hook(body.get("event"))
        except NotImplementedError as exc:
            # An unsupported (harness, scope, event) cell. 501 rather than 400:
            # the request is well-formed, this harness simply cannot serve it.
            return ApiFailResponse(message=str(exc), status_code=501)
        except (TypeError, ValueError) as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"changed": changed})

    @action.post(action_name="remove-hook")
    async def _http_remove_hook(self) -> ApiSuccessResponse | ApiFailResponse:
        body = await _read_json_body()
        if isinstance(body, ApiFailResponse):
            return body
        try:
            changed = await self.remove_hook(body.get("event"))
        except NotImplementedError as exc:
            # An unsupported (harness, scope, event) cell. 501 rather than 400:
            # the request is well-formed, this harness simply cannot serve it.
            return ApiFailResponse(message=str(exc), status_code=501)
        except (TypeError, ValueError) as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"changed": changed})

    @staticmethod
    def _apply_system_instruction_assets(
        cmd: AgentOptions,
        assets: SystemInstructionAssets | None,
    ) -> None:
        if assets is None:
            return
        # One seam, owned by the argv class — see ``AgentOptions``.
        cmd.apply_instruction_assets(assets)

    @classmethod
    def _apply_process_assets(cls, cmd: AgentOptions, prepared: PreparedProcessAssets, process_id: str = "") -> None:
        # Order is no longer load-bearing: opencode's generated config is written
        # lazily at spawn (``_sync_config_env``), so every contribution is on
        # ``cmd`` by the time anything is rendered.
        cmd.apply_process_mcp(prepared.mcp_runtime, process_id)
        cmd.browser_extension = prepared.browser.extension
        cls._apply_system_instruction_assets(cmd, prepared.instruction_assets)
        runtime = prepared.hook_runtime
        if runtime.plugin_dirs:
            cmd.plugin_dirs = [
                *list(getattr(cmd, "plugin_dirs", []) or []),
                *runtime.plugin_dirs,
            ]
        if runtime.config_overrides:
            cmd.extra_config_overrides = [
                *list(getattr(cmd, "extra_config_overrides", []) or []),
                *runtime.config_overrides,
            ]
        if runtime.bypass_hook_trust:
            cmd.bypass_hook_trust = True

    @staticmethod
    def _instruction_context_kwargs(
        assets: SystemInstructionAssets | None,
    ) -> dict[str, Any]:
        if assets is None:
            return {}
        return {
            "instructions": None,
            "system_prompt_file": assets.system_prompt_file,
            "developer_instructions": assets.instructions,
            "custom_instruction_dirs": [str(assets.assets_dir)],
        }

    def _process_asset_context_kwargs(self, prepared: PreparedProcessAssets) -> dict[str, Any]:
        from flow_sdk.builtin.agent_run import DEFINITION  # noqa: PLC0415

        return {
            **self._instruction_context_kwargs(prepared.instruction_assets),
            "follows_definition": DEFINITION in (self.context_data or {}),
            "plugin_dirs": list(prepared.hook_runtime.plugin_dirs),
            "extra_config_overrides": [
                *prepared.hook_runtime.config_overrides,
                *prepared.mcp_runtime.config_overrides,
            ],
            "bypass_hook_trust": prepared.hook_runtime.bypass_hook_trust,
            "mcp_config_json": prepared.mcp_runtime.mcp_config_json,
            "mcp_strict": prepared.mcp_runtime.strict,
            "browser_extension": prepared.browser.extension,
            "mcp_config_fragment": dict(prepared.mcp_runtime.config_fragment),
        }

    @action.post(action_name="attach-embedded-asset")
    async def attach_embedded_asset(self, entity_ref: str = "") -> "ApiSuccessResponse | ApiFailResponse":
        return await self.asset_workspace.attach_embedded_asset(entity_ref=entity_ref)

    @action.post(action_name="detach-embedded-asset")
    async def detach_embedded_asset(self, entity_ref: str = "") -> "ApiSuccessResponse | ApiFailResponse":
        return await self.asset_workspace.detach_embedded_asset(entity_ref=entity_ref)

    @action.get(action_name="list-embedded-assets")
    async def list_embedded_assets(self) -> "ApiSuccessResponse":
        """Return the current embedded_asset_refs as serialized TypeId strings."""
        refs = [str(r) for r in (self.embedded_asset_refs or [])]
        return ApiSuccessResponse(data={"refs": refs})

    # ── Asset descriptors (read-only unified view) ────────────────────────────

    async def get_asset_folders(self, *, sources=None) -> list[AssetFolder]:
        from flow_sdk.assets.catalog import folders_for_sources
        from flow_sdk.builtin.agentic_process.asset_usage import process_asset_sources

        sources = sources if sources is not None else await process_asset_sources(self)
        return folders_for_sources(sources, str(self.project_id) if self.project_id else None)

    async def get_embedded_assets(self) -> list[Asset]:
        return await self.asset_workspace.get_embedded_assets()

    async def get_used_assets(self, *, transcript=None, bindings=None) -> list[AssetUsage]:
        from flow_sdk.assets.usage import InvocationBinding, resolve_usage, usage_project_context

        transcript = transcript if transcript is not None else self._load_transcript()
        if bindings is None:
            # Only a binding captured with this run can attribute a name-only call.
            bindings = [
                InvocationBinding.model_validate(value)
                for value in (self.context_data or {}).get("asset_invocation_bindings", [])
            ]
        entries = transcript.entries if transcript is not None else []
        return usage_project_context(
            resolve_usage(entries, workdir=self.workdir, bindings=bindings), await self.get_asset_folders()
        )

    async def get_asset_descriptors(self, *, usages=None) -> list[AssetDescriptor]:
        return (await self.get_asset_catalog(usages=usages)).assets

    async def get_asset_catalog(self, *, usages=None):
        from flow_sdk.assets.catalog import EXECUTABLE_ASSET_TYPES, descriptor_from_asset, scan_catalog
        from flow_sdk.assets.usage import apply_usage
        from flow_sdk.builtin.agentic_process.asset_usage import process_asset_sources

        sources = await process_asset_sources(self)
        catalog = await scan_catalog(await self.get_asset_folders(sources=sources), sources, EXECUTABLE_ASSET_TYPES)
        descriptors = list(catalog.assets)
        descriptors.extend(descriptor_from_asset(asset, attached=True) for asset in await self.get_embedded_assets())
        return catalog.model_copy(
            update={
                "assets": apply_usage(
                    descriptors, usages if usages is not None else await self.get_used_assets(), sources=sources
                )
            }
        )

    # ── Restart-required tracking ─────────────────────────────────────────────

    #: Worker-section snapshot fields that describe the ACTIVE TRANSPORT, not
    #: user launch config. PTY⇄CLI switches intentionally change them without
    #: requiring a restart (codex: interactive TUI runs without ``--json`` /
    #: ``--ephemeral``; claude: without ``--output-format`` / ``--verbose``),
    #: so BOTH restart comparators — the ``_restart_snapshot`` hash behind
    #: ``restart_required`` and the ``_diff_snapshot_fields`` diff behind
    #: ``restart-info`` — must ignore them, or a transport switch lights
    #: a phantom restart glow (QA issue R03). Kept beside the snapshot builders
    #: so a new transport-derived field is added here, not inside a comparator.
    TRANSPORT_DERIVED_WORKER_FIELDS: ClassVar[frozenset[str]] = frozenset(
        {"ephemeral", "json_stream", "output_format", "verbose"}
    )

    @classmethod
    def _comparable_restart_payload(cls, payload: dict[str, Any] | None) -> dict[str, Any]:
        """Normalize a ``{generic, worker}`` snapshot payload into the form the
        restart comparators agree on: values canonicalized via
        ``_normalize_restart_value`` and transport-derived worker fields
        stripped. Single choke point shared by the hash and the diff so they
        can never disagree about which fields count as launch config."""
        normalized = cls._normalize_restart_value(payload) or {}
        worker = normalized.get("worker")
        if isinstance(worker, dict):
            normalized["worker"] = {k: v for k, v in worker.items() if k not in cls.TRANSPORT_DERIVED_WORKER_FIELDS}
        return normalized

    @staticmethod
    def _normalize_restart_value(value: Any) -> Any:
        """Canonicalize values before hashing restart snapshots.

        Entity serialization may prune null optional fields while in-memory
        CLI option objects often include them. Dict-level ``None`` removal
        makes explicit null and missing optional keys equivalent.
        """
        if isinstance(value, Enum):
            return value.value
        if isinstance(value, TypeId):
            return str(value)
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, dict):
            normalized: dict[str, Any] = {}
            for key, item in value.items():
                normalized_item = AgenticProcess._normalize_restart_value(item)
                if normalized_item is not None:
                    normalized[str(key)] = normalized_item
            return normalized
        if isinstance(value, (list, tuple)):
            return [AgenticProcess._normalize_restart_value(item) for item in value]
        if isinstance(value, set):
            return sorted(AgenticProcess._normalize_restart_value(item) for item in value)
        return value

    async def set_llm_endpoint(self, endpoint) -> "AgenticProcess":
        """Pin this process to a local key, device login, or hub ``LLMEndpoint``.

        Accepts an ``LLMEndpoint``, a typeid, or ``None`` to restore normal source resolution.
        Unsupported local sources are refused, never reinterpreted as hub endpoints.
        All the bookkeeping that matters lives in
        the save hook: ``llm_endpoint_typeid`` is part of the restart snapshot, so changing it on a
        RUNNING process flips ``restart_required`` and the existing Restart affordance handles the
        rest. A headless process needs no restart -- its next turn re-spawns and re-resolves auth.
        """
        typeid = getattr(endpoint, "typeid", endpoint)
        self.llm_endpoint_typeid = str(typeid) if typeid else None
        await self.save()
        return self

    def _restart_driver(self) -> WorkerDriver | None:
        """Resolve the driver from the current worker_type value."""
        try:
            return get_driver(self.worker_type)
        except ValueError:
            return None

    def _finalized_restart_cli_options(self) -> AgentOptions:
        """Launch-options snapshot for restart-comparison hashing. Excludes
        runtime env injection + resume-gated transcript cwd lookup — those are
        derived from transcript state that drifts between start-time and
        save-time, which would light a phantom restart glow. The live launch
        path applies them; the hash strips ``resume`` via ``restart_payload_from_cli_options``.
        """
        driver = self._restart_driver()
        if driver is None:
            raise ValueError(f"No WorkerDriver registered for worker_type={self.worker_type!r}")
        cmd = driver.cli_options(self)

        # Server-restart resume: process had a shell but cli_config didn't
        # encode resume. Effective launch shape; stripped from the hash.
        # Worker-aware — claude/codex have separate transcript stores, so a
        # codex restart must check codex sessions (not claude's), else a
        # recovered codex relaunches fresh and silently drops its context.
        if not getattr(cmd, "resume", False) and self.session_id:
            cmd.resume = self._is_exist_resume_session(self.session_id)

        return cmd

    def adopt_worker_session(self, session_id: str) -> bool:
        """Adopt the durable session identity a live worker reported.

        SINGLE OWNER of the restart-FSM bookkeeping for session rotation —
        every path that learns a new session id from a running worker (the
        headless turn stream in ``_run_turn``, the PTY transcript watcher in
        ``_persist_transcript_session_id``) routes through here instead of
        touching ``last_started_snapshot`` / ``last_started_hash`` itself.

        A legitimate rotation (first adoption on a fresh process, or the CLI
        minting a new id when resuming — ``claude -p --resume`` rotates the
        session id every resumed turn) must not light the restart glow: the
        running worker WAS launched from the current config, only its session
        identity moved. So the captured launch snapshot is re-pointed at the
        new id — and ONLY the session-derived fields are patched. Re-capturing
        the whole live payload here (the previous behavior) would silently
        bless any genuine config drift the user made mid-turn, clearing a
        ``restart_required`` that should stay on.

        ``restart_required`` itself is deliberately NOT written here: the
        ``save()`` hook is its single author and recomputes it from the
        patched hash on the very next save.

        Returns True when the id changed (callers persist), False on no-op.
        The mid-turn spurious-rotation guard (a misbehaving extractor flapping
        ids WITHIN one turn) lives at the turn scope — turn loops route
        through :meth:`make_turn_session_adopter`, which trusts only the
        turn-INITIAL report. This method itself assumes the rotation is
        legitimate.
        """
        if not session_id or session_id == self.session_id:
            return False
        if self.session_id:
            logger.warning(
                "adopt_worker_session: worker rotated session_id %s -> %s (process %s)",
                self.session_id,
                session_id,
                self.id,
            )
        self.session_id = session_id
        if self.last_started_snapshot:
            # Shallow per-section copies (deepcopy would choke on immutable
            # TypeId values inside the payload); only the section dicts we
            # patch are re-created, nested values stay shared.
            snapshot = dict(self.last_started_snapshot)
            generic = snapshot.get("generic")
            if isinstance(generic, dict):
                snapshot["generic"] = {**generic, "session_id": session_id}
            worker = snapshot.get("worker")
            # Driver CLI-option payloads always carry worker_type (and a
            # session_id that may have been None-pruned by DB serialization);
            # the driverless {"cli_config": ...} shape has neither and is
            # left untouched.
            if isinstance(worker, dict) and ("session_id" in worker or "worker_type" in worker):
                snapshot["worker"] = {**worker, "session_id": session_id}
            self.last_started_snapshot = snapshot
            self.last_started_hash = self._restart_snapshot(snapshot)
        else:
            # Never started via start_pty (pure headless process): the running
            # worker's launch config IS the current config, so first adoption
            # establishes the full baseline snapshot.
            snapshot = self._restart_snapshot_payload()
            self.last_started_snapshot = snapshot
            self.last_started_hash = self._restart_snapshot(snapshot)
        return True

    def make_turn_session_adopter(self, log_prefix: str) -> Callable[[str | None], Any]:
        """Turn-scoped wrapper around :meth:`adopt_worker_session`.

        Every turn loop (the HTTP ``prompt`` stream in ``_run_turn`` and each
        driver's ``headless_prompt``) calls the returned coroutine function
        once per streamed frame with ``worker.get_session_id()``. Only the
        turn-INITIAL session report is adopted: a CLI establishes its session
        identity once, at turn start (claude ``system:init``, codex
        ``thread.started``), so any LATER differing id within the same turn is
        a misbehaving extractor — it is logged once and ignored, never adopted
        (previously each driver hand-rolled this and claude/copilot adopted
        every flap, churning ``session_id`` and the restart snapshot on
        garbage)."""
        turn_session_id: str | None = None
        warned_spurious = False

        async def adopt(sid: str | None) -> None:
            nonlocal turn_session_id, warned_spurious
            if not sid:
                return
            if turn_session_id is None:
                turn_session_id = sid
                try:
                    if self.adopt_worker_session(sid):
                        await self.save()
                    # A preassigned id is unchanged at init, but this is still
                    # the first evidence of its native session: reconcile once.
                    # Later titles arrive as transcript events.
                    await self.reconcile_name()
                except Exception:
                    logger.warning("%s: session adoption failed", log_prefix, exc_info=True)
            elif sid != turn_session_id and not warned_spurious:
                warned_spurious = True
                logger.warning(
                    "%s: ignoring spurious mid-turn session_id rotation %s -> %s (process %s)",
                    log_prefix,
                    turn_session_id,
                    sid,
                    self.id,
                )

        return adopt

    def _generic_restart_snapshot_payload(self, driver: WorkerDriver | None) -> dict[str, Any]:
        worker_type: Any = driver.name if driver is not None else self.worker_type
        hook_events = tuple(sorted(set(self.process_hook_events or [])))
        from flow_sdk.builtin.agentic_process.browser_choice import unapplied  # noqa: PLC0415
        from flow_sdk.builtin.agentic_process.cli_drivers.mcp_projection import (  # noqa: PLC0415
            mcp_snapshot as _mcp_snapshot,
        )

        hook_snapshot = {}
        # Vendor-neutral by construction, so no driver seam: attaching or
        # detaching must move the hash on every harness identically.
        mcp_snapshot = _mcp_snapshot(self.resolved_mcp_servers())
        if driver is not None:
            snapshot = getattr(driver, "process_hook_snapshot", None)
            if snapshot is not None:
                hook_snapshot = snapshot(hook_events)

        return {
            "worker_type": worker_type,
            "shell_mode": self.shell_mode,
            "workdir": self.workdir,
            "session_id": self.session_id,
            "additional_dirs": sorted(self.additional_dirs or []),
            "embedded_asset_refs": sorted(str(r) for r in (self.embedded_asset_refs or [])),
            "embedded_subagent_ids": sorted(self.embedded_subagent_ids or []),
            "process_hook_events": list(hook_events),
            "process_hooks": hook_snapshot,
            "mcp_servers": mcp_snapshot,
            # Baked into the worker's spawn env, so a live worker keeps spending the endpoint it
            # started with until it is restarted -- same contract as mcp_servers above.
            "llm_endpoint_typeid": self.llm_endpoint_typeid,
            "browser": unapplied(self),
        }

    def _restart_snapshot_payload(self) -> dict[str, Any]:
        driver = self._restart_driver()
        if driver is None:
            return {
                "generic": self._generic_restart_snapshot_payload(driver),
                "worker": {"cli_config": self.cli_config or {}},
            }
        options = self._finalized_restart_cli_options()
        worker_snapshot = driver.restart_snapshot(self, options)
        # The canonical process-assets mount is a derived implementation path,
        # not persisted user launch intent. Hook semantics are represented by
        # generic.process_hooks; generated path presence/absence must not alter
        # restart identity. The run's input folder is the same kind of path: it is
        # mounted once it exists, and the terminal's ``input-dir`` GET creates it
        # as soon as a live process is on screen — counting it lit a phantom
        # Restart glow that no revert could put out.
        from flow_sdk.builtin.agentic_process.process_io import input_dir  # noqa: PLC0415

        input_folder = str(input_dir(self))
        add_dirs = worker_snapshot.get("add_dirs")
        if isinstance(add_dirs, list):
            worker_snapshot = {
                **worker_snapshot,
                "add_dirs": [
                    directory
                    for directory in add_dirs
                    if not self.asset_workspace._is_process_assets_path(directory) and directory != input_folder
                ],
            }
        return {
            "generic": self._generic_restart_snapshot_payload(driver),
            "worker": worker_snapshot,
        }

    def _restart_reference_hash(self) -> str:
        """The hash the running worker's config SHOULD have, by today's algorithm.

        Pure — it computes, it does not assign. ``save()`` decides whether to
        write the result back.

        ``last_started_hash`` is only as trustworthy as the build that wrote
        it: the hashed payload is normalized before hashing, and that
        normalization has changed (929f9b0e9 began stripping
        ``TRANSPORT_DERIVED_WORKER_FIELDS``). Recomputing from
        ``last_started_snapshot`` — the payload itself, persisted alongside the
        hash — yields the value today's algorithm would have produced for the
        very same launch, which is what the live snapshot must be compared
        against.

        Falls back to the stored hash when there is no snapshot to recompute
        from (rows predating ``last_started_snapshot``): nothing better is
        available, and the old behaviour is the safe answer there.
        """
        if not self.last_started_snapshot:
            return self.last_started_hash or ""
        return self._restart_snapshot(self.last_started_snapshot)

    def _restart_snapshot(self, payload: dict[str, Any] | None = None) -> str:
        """Stable hash over finalized generic + worker launch inputs.

        Mismatch against ``last_started_hash`` (captured at last successful
        ``start_pty()``) means the live worker is running with stale config —
        ``restart_required`` flips True via the ``save()`` hook below.

        Callers that already built the payload (e.g. start_pty's capture site,
        which also persists it as ``last_started_snapshot``) can pass it in so
        snapshot and hash are derived from a single evaluation.
        """
        import hashlib
        import json as _json

        if payload is None:
            payload = self._restart_snapshot_payload()
        comparable = self._comparable_restart_payload(payload)
        return hashlib.md5(_json.dumps(comparable, sort_keys=True, default=str).encode()).hexdigest()

    def _set_start_lifecycle(self, value: bool) -> None:
        """Mark whether ``start_pty()`` is currently mutating this entity.

        While True the ``save()`` hook skips the auto-flag-flip so intermediate
        saves inside ``start_pty()`` (status, session_id) don't trip the detector.
        """
        object.__getattribute__(self, "__dict__")["_in_start_lifecycle"] = bool(value)

    def _is_in_start_lifecycle(self) -> bool:
        return bool(object.__getattribute__(self, "__dict__").get("_in_start_lifecycle", False))

    def _set_display_authoritative(self, keys: tuple[str, ...]) -> None:
        """Mark that THIS save carries a freshly-computed value for these display ``keys``.

        ``on_show`` is the sole authoritative writer of ``display_stack`` /
        ``last_shown`` (it unions + dedups against the freshest DB row). While
        a key is named here the ``save()`` guard trusts it in memory verbatim;
        every OTHER key, and every other save, mirrors the DB instead (see
        ``_preserve_latest_display_pin``).
        """
        object.__getattribute__(self, "__dict__")["_display_authoritative"] = keys

    def _authoritative_display_keys(self) -> tuple[str, ...]:
        return object.__getattribute__(self, "__dict__").get("_display_authoritative", ())

    async def _save_display_authoritative(self, keys: tuple[str, ...] = SHOW_KEYS) -> None:
        """Save with the in-memory value of ``keys`` trusted over the DB's.

        For the writers that own them: ``on_show`` (stack, pin, context binding),
        ``set-display-context`` and the prompt hook's delivered mark own what a show
        owns; ``propose_form`` owns its own key, so neither can lose the other's write.
        """
        self._set_display_authoritative(keys)
        try:
            await self.save()
        finally:
            self._set_display_authoritative(())

    async def propose_form(self, fields: dict, automation: str | None = None) -> dict:
        """Put ``fields`` in the form of ``automation`` (None: a new one) beside this chat. The page shows them unsaved."""
        self.context_data = with_proposed_form(self.context_data, fields, automation)
        await self._save_display_authoritative((AUTOMATION_FORM_KEY,))
        return self.context_data[AUTOMATION_FORM_KEY]

    async def set_icon_drafts(self, drafts: "IconDraftsSpec") -> None:
        """What this chat drew, for the Icon Builder page beside it (``icons.drafts`` is the one writer)."""
        self.context_data = {**(self.context_data or {}), ICON_DRAFTS_KEY: drafts.model_dump(mode="json")}
        await self._save_display_authoritative((ICON_DRAFTS_KEY,))

    async def settle_on(self, entity: TypeId, context_key: str, beside: dict | None = None) -> None:
        """What this chat worked on is now ``entity``: the chat links it and is found by ``context_key`` from here on,
        what it proposed is spent, and ``beside`` (a display target) replaces the page beside it."""
        linked = self.add_shared_context_entities(entity, via="user")
        renamed = self.context_key != context_key
        if renamed:  # stored first: a whole save keeps the stored key (``preserved_fields_on_save``)
            self.context_key = context_key
            await self.save_fields({"context_key": context_key})
        if linked or renamed or (self.context_data.get(AUTOMATION_FORM_KEY) or {}).get("form"):
            self.context_data = with_proposed_form(self.context_data, None)
            await self._save_display_authoritative((AUTOMATION_FORM_KEY,))
        if beside:
            await self.on_show(beside, trigger="form")

    async def _preserve_latest_display_pin(self) -> None:
        """Keep the display state (``context_data.display_stack`` + ``last_shown``)
        from being lost — or corrupted — by a stale whole-row save.

        ``on_show`` is the SOLE authoritative writer of the display state: it
        unions + dedups the new target against the freshest DB row, then saves
        with its keys named authoritative, and this guard trusts those keys
        verbatim. EVERY OTHER save (status, session, transcript bookkeeping) must
        NOT write its own copy of the display: an object loaded before a later
        ``flow show`` still carries the pre-show stack in memory, and a naive
        whole-row save would write that stale value back and drop the newer show
        (the trailing-show clobber — a `flow show` with nothing after it never
        gets a repair pass). So a non-authoritative save MIRRORS the DB's current
        display, overwriting whatever it holds in memory. Costs one PK read per
        such save — cheaper than a lost show, and shows are rare vs saves."""
        if not getattr(self, "exist_in_db", False):
            return
        authoritative = self._authoritative_display_keys()
        mirrored = [k for k in DISPLAY_KEYS if k not in authoritative]
        current_context = self.context_data if isinstance(self.context_data, dict) else {}
        latest = await AgenticProcess.get_by_id(self.id)
        if latest is None or latest is self:
            return
        latest_context = latest.context_data if isinstance(latest.context_data, dict) else {}
        # Drop any stale in-memory display, then re-attach the DB's authoritative
        # copy — so this save can neither clobber a newer show nor resurrect an
        # entry ``on_show`` already deduped away.
        rebuilt = {k: v for k, v in current_context.items() if k not in mirrored}
        for k in mirrored:
            if k in latest_context:
                rebuilt[k] = latest_context[k]
        self.context_data = rebuilt

    async def take_stored_links(self) -> None:
        """Take the context links stored meanwhile. A turn holds this row from its start and saves it at
        its end; a callback the session set during the turn linked itself to the STORED row, and the
        tail's save would drop that link (``flow process schedules`` then shows nothing)."""
        try:
            stored = await type(self).get_by_id(self.id)
        except Exception:  # noqa: BLE001 — keep what we hold
            logger.debug("take_stored_links: could not read %s", self.id, exc_info=True)
            return
        if stored is not None:
            self.shared_context_entities = stored.shared_context_entities

    def _hold_enforced_model(self) -> None:
        """A session as an agent that enforces its model runs on it, whoever asked for another."""
        from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import enforced_model  # noqa: PLC0415

        model = enforced_model(self)
        if model and (self.cli_config or {}).get("model") != model:
            self.cli_config = {**(self.cli_config or {}), "model": model}

    async def save(self, owner=None, notify: bool = True):
        """Override to maintain ``restart_required`` automatically.

        On every save, if the process is RUNNING and the worker-relevant
        snapshot differs from ``last_started_hash``, flip the flag. Skipped
        during ``start_pty()`` itself (intermediate saves there are bookkeeping,
        not config drift) — see ``_set_start_lifecycle``.

        The flag tracks the snapshot-hash contract symmetrically: it flips ON
        when the live config drifts from ``last_started_hash`` and clears again
        when the config is reverted back to the running worker's hash (so a
        change-then-undo doesn't leave a phantom "restart needed" glow). A
        successful ``start_pty()`` also clears it by re-capturing the hash.
        """
        await self._preserve_latest_display_pin()
        await self._take_given_tab()
        self._hold_enforced_model()
        if (
            not self.hub_route  # a route row's hash belongs to the worker's own tier
            and not self._is_in_start_lifecycle()
            and ss.worker_up(self.status)
            and not self.resting  # it starts with today's config
            and self.last_started_hash
        ):
            # Compare against a hash RECOMPUTED from the persisted snapshot,
            # not the stored one. The hashed payload is normalized by
            # `_comparable_restart_payload`, which began stripping
            # TRANSPORT_DERIVED_WORKER_FIELDS in 929f9b0e9. A row whose
            # `last_started_hash` was written before that build hashed those
            # fields IN, so it can never equal today's hash of the same config
            # — the restart glow lit on a process nobody had touched, while
            # `restart-info` reported changed=[] because `_diff_snapshot_fields`
            # compares payloads rather than hashes. The two comparators
            # disagreed; this makes them agree.
            reference = self._restart_reference_hash()
            if reference != self.last_started_hash:
                # Refresh explicitly, so the skew is corrected once and visibly
                # rather than being re-derived on every save. `adopt_worker_session`
                # already does the same recompute on session rotation — this is
                # the same move for a process that has not rotated yet.
                self.last_started_hash = reference
            payload = self._restart_snapshot_payload()
            self.restart_required = self._restart_snapshot(payload) != reference
            changes = self._diff_snapshot_fields(self.last_started_snapshot, payload) if self.restart_required else []
            self.restart_changes = [
                {
                    "field": c["field"],
                    "loaded": _value_preview(c["loaded"]),
                    "current": _value_preview(c["current"]),
                    "summary": _change_summary(c["loaded"], c["current"]),
                }
                for c in changes
            ]
        return await super().save(owner=owner, notify=notify)

    @action.get(action_name="get-assets")
    async def get_assets_action(self) -> "ApiSuccessResponse":
        """Report worker-available assets, joined to catalog identity and usage."""
        from flow_sdk.assets.asset_inventory import AssetInventoryError
        from flow_sdk.assets.folder import AssetScanError
        from flow_sdk.assets.inventory import inventory_payload, reconcile_assets
        from flow_sdk.assets.usage import apply_usage
        from flow_sdk.builtin.agentic_process.asset_availability import inventory_process_view
        from flow_sdk.builtin.agentic_process.asset_usage import process_asset_sources

        if self.hub_route:
            return await self._relay_json("get-assets", method="GET", refresh=False)
        usages = await self.get_used_assets()
        if self.pty_mode and self.restart_required and self.shell_id and not self.last_started_snapshot:
            return ApiSuccessResponse(
                data=inventory_payload(
                    apply_usage([], usages, sources=await process_asset_sources(self)),
                    usages,
                    assistant_enabled=self.assistant_enabled,
                    error="Worker has pending restart changes; current configuration does not describe the running worker",
                )
            )
        inspection = await inventory_process_view(self)
        sources = await process_asset_sources(inspection)
        try:
            catalog = await inspection.get_asset_catalog(usages=usages)
            items = catalog.assets
        except AssetScanError as error:
            return ApiSuccessResponse(
                data=inventory_payload(
                    apply_usage([], usages, sources=sources),
                    usages,
                    assistant_enabled=self.assistant_enabled,
                    error=str(error),
                )
            )
        if not inspection.workdir:
            return ApiSuccessResponse(
                data=inventory_payload(
                    items,
                    usages,
                    assistant_enabled=self.assistant_enabled,
                    error="Worker has no working directory yet",
                    scan_issues=catalog.issues,
                )
            )
        try:
            observations = await inspection.driver.available_assets(inspection)
            items = reconcile_assets(items, observations, sources=sources)
        except (AssetInventoryError, AssetScanError, FileNotFoundError, ValueError, LookupError) as error:
            return ApiSuccessResponse(
                data=inventory_payload(
                    items,
                    usages,
                    assistant_enabled=self.assistant_enabled,
                    error=str(error),
                    scan_issues=catalog.issues,
                )
            )
        return ApiSuccessResponse(
            data=inventory_payload(items, usages, assistant_enabled=self.assistant_enabled, scan_issues=catalog.issues)
        )

    @action.get(action_name="get-history")
    async def get_history_action(self, limit: int | str = 0) -> "ApiSuccessResponse | JSONResponse":
        """Return this process's transcript as a list of FlowData dicts.

        Driver-supplied. Stateless — works for processes that have exited
        (no live worker required). Empty result is a success with
        ``history=[]``, not a 404.

        ``limit`` > 0 returns only the newest ``limit`` rows; ``total`` says how many there are.
        A long chat's transcript runs to megabytes (9.2 MB on prod) and the pane rendered
        nothing until all of it arrived.
        """
        if self.hub_route:
            return await self._relay_json("get-history", method="GET", refresh=False)
        from starlette.responses import JSONResponse  # noqa: PLC0415 -- starlette is an app-layer dep

        from flow_sdk.builtin.agentic_process.turn_abort import (  # noqa: PLC0415
            history_start_time,
            load_abort_marker_frames,
            merge_abort_markers,
        )

        def read() -> JSONResponse:
            history = self.driver.load_history(self)
            # Merge flowpad-authored durable abort markers (written by
            # ``cancel-prompt``) so a cancelled turn replays as terminated instead
            # of leaving its last tool call rendered as still running. Worker-
            # generic: the vendor transcript is vendor-owned and never contains
            # these; the sidecar in the process record dir does.
            # ``history_start`` scopes sid-less markers (written before the worker
            # reported a session id) to rollouts they chronologically overlap — a
            # rotated session must not inherit them as a phantom index-0 abort.
            history = merge_abort_markers(
                history,
                load_abort_marker_frames(
                    self._record_dir(),
                    session_id=self.session_id,
                    history_start=history_start_time(history),
                ),
            )
            total = len(history)
            # A query parameter: it arrives as a string ("200"), not the annotated int.
            newest = int(limit or 0)
            if newest > 0:
                history = history[-newest:]
            rows = [fd.model_dump(mode="python", exclude=_DERIVED_TEXT) for fd in history]
            data = {
                "session_id": self.session_id,
                "use_worker_history": True,
                "count": len(rows),
                "total": total,
                "history": rows,
            }
            # The same envelope and renderer the graph route would apply (``_rendered_once``),
            # built here so the encode of these freshly-made dicts runs off the loop too.
            return JSONResponse(content=ApiSuccessResponse(data=data).model_dump())

        # Off the loop: reading, encoding and rendering a multi-MB transcript held the loop
        # 0.3-0.4 s, and every other request waited behind each chat open (perf hunt 2026-11-07).
        return await asyncio.to_thread(read)

    @action.get(action_name="continuation-prompt")
    async def continuation_prompt_action(
        self,
    ) -> "ApiSuccessResponse | ApiFailResponse":
        """Return deterministic extractive context for a different worker."""
        from flow_sdk.transcript_analyzer import worker_continuation_prompt

        try:
            descriptor = self.driver.transcript_descriptor(self)
            if descriptor is None:
                return ApiFailResponse(
                    message="No readable transcript available for continuation",
                    status_code=404,
                )
            prompt = worker_continuation_prompt(
                descriptor.path,
                self.driver.name,
                self.driver.name.capitalize(),
                transcript_format=descriptor.format,
            )
            return ApiSuccessResponse(data={"prompt": prompt})
        except Exception:
            logger.debug(
                "AgenticProcess %s continuation prompt unavailable",
                self.id,
                exc_info=True,
            )
            return ApiFailResponse(
                message="No readable transcript available for continuation",
                status_code=404,
            )

    @staticmethod
    def _diff_snapshot_fields(
        loaded: dict[str, Any] | None,
        current: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Return per-field differences between two ``{generic, worker}`` payloads.

        Normalizes both sides through ``_comparable_restart_payload`` so
        equality matches the hash semantics in ``_restart_snapshot`` exactly —
        including the shared exclusion of transport-derived worker fields
        (``TRANSPORT_DERIVED_WORKER_FIELDS``). Keys present on only one side
        are reported with the missing side as None.
        """
        if not loaded:
            return []
        norm_loaded = AgenticProcess._comparable_restart_payload(loaded)
        norm_current = AgenticProcess._comparable_restart_payload(current)
        changes: list[dict[str, Any]] = []
        for section in ("generic", "worker"):
            l_section = norm_loaded.get(section) or {}
            c_section = norm_current.get(section) or {}
            for field_name in sorted(set(l_section) | set(c_section)):
                l_val = l_section.get(field_name)
                c_val = c_section.get(field_name)
                if l_val != c_val:
                    changes.append(
                        {
                            "section": section,
                            "field": field_name,
                            "loaded": l_val,
                            "current": c_val,
                        }
                    )
        return changes

    @action.get(action_name="restart-info")
    async def restart_info_action(self) -> "ApiSuccessResponse":
        """Read-only diff between the live worker's launch payload and the
        current entity snapshot. Powers the 'Command Status' debug viewer.

        ``loaded`` is the payload captured at last successful ``start_pty()``
        (None before first start). ``current`` is computed live from the
        entity's current fields. ``changed`` lists the field paths that
        differ — empty when nothing has drifted since last start.
        """
        current = self._restart_snapshot_payload()
        loaded = self.last_started_snapshot
        changed = self._diff_snapshot_fields(loaded, current)
        return ApiSuccessResponse(
            data={
                "restart_required": self.restart_required,
                "running": bool(self.shell_id) and ss.worker_up(self.status) and not self.resting,
                "worker_type": current.get("generic", {}).get("worker_type"),
                "loaded": loaded,
                "current": current,
                "changed": changed,
            }
        )

    async def get_current_model(self) -> str | None:
        """Best available observation for this process. Never feed it into a launch."""
        if self.hub_route:
            return self.resolved_model_slug
        try:
            return await self.driver.get_current_model(self)
        except Exception:
            logger.debug("AgenticProcess %s: model unavailable", self.id, exc_info=True)
            return None

    @action.get(action_name="current-model")
    async def current_model_action(self) -> ApiSuccessResponse:
        return ApiSuccessResponse(data={"model": await self.get_current_model()})

    @action.get(action_name="cmd-line")
    async def cmd_line_action(self) -> "ApiSuccessResponse":
        """Live launch command for this process, computed on demand.

        Deliberately an explicit per-process read, NOT a serialized field:
        resolving ``cmd_line`` walks cli_options -> transcript_descriptor ->
        get_claude_session (disk I/O), which must never run inside model_dump().
        The UI fetches this only for the one process whose run drawer / session
        info popover is open. Failure-tolerant: returns ``cmd_line: None`` if a
        driver isn't wired or the cli_config is malformed.
        """
        try:
            return ApiSuccessResponse(data={"cmd_line": self.cmd_line})
        except Exception:
            return ApiSuccessResponse(data={"cmd_line": None})

    @cached_property
    def driver(self) -> WorkerDriver:
        """The vendor-specific driver for this process's ``worker_type``.

        Resolved via ``get_driver(worker_type)`` — defaults to the value of
        ``FLOWPAD_DEFAULT_WORKER`` (``claude`` if unset) when ``worker_type``
        is ``None``. Cached on the entity instance so we don't re-import
        the driver module on every property access.
        """
        return get_driver(self.worker_type)

    async def _drop_callbacks(self) -> None:
        """A deleted session takes the callbacks it has waiting with it (never blocks the delete)."""
        try:
            from flow_sdk.builtin.trigger import drop_callbacks  # noqa: PLC0415

            await drop_callbacks(self)
        except Exception:
            logger.exception("delete: could not drop the callbacks of process %s", self.id)

    @classmethod
    async def delete_by_id(cls, eid: str):
        """The HTTP delete route comes here and bypasses the instance ``delete()``."""
        row = await cls.get_by_id(eid)
        if row is not None:
            await row._release_own_tabs()
            await row._drop_callbacks()
        return await super().delete_by_id(eid)

    async def _release_own_tabs(self) -> None:
        """A session that is gone closes the tabs it held; a channel's tabs are the channel's, never touched."""
        from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415
        from flow_sdk.core import browser_tabs  # noqa: PLC0415

        for tab in await BrowserTab.owned_by(str(self.typeid)):
            try:
                await browser_tabs.terminate(tab)
            except Exception:  # noqa: BLE001 -- a tab that cannot be closed must not keep the session alive
                logger.info("browser tab %s of %s was not released", tab.id, self.id, exc_info=True)

    async def delete(self, *, delete_chats: bool = True):
        """Release the tabs the session held, tombstone the on-disk session transcript, then delete the entity.

        Project deletion can pass ``delete_chats=False`` to discard only the
        index row while keeping the native chat available for rediscovery.

        The AgenticProcess DB row is only an index. Both on-disk read paths —
        ``worker_history``'s Claude/Codex/Copilot collectors (the Chats
        side-menu) and ``scan_actions._resolve_session_record`` behind
        ``getByWorkerId`` (``terminals/get_by_worker_id``) — re-derive a session
        straight from its ``<session_id>.jsonl`` on disk. Deleting only the
        entity leaves that file, so a "deleted" chat re-appears in the list and
        stays resolvable by its worker session id (effectively undeletable).

        So the transcript is REMOVED, not renamed. A ``<name>.deleted`` rename
        hid the file from the discovery globs but left every byte of the
        conversation readable on disk, which is not what the Chats trash button
        promises the user ("This cannot be undone"). A delete that leaves the
        content recoverable is a delete only to the code that globs for it.
        Best-effort — a failure to unlink never blocks the entity delete.

        Also ends the process's Activity: a deleted process never reaches ``close``,
        and an unended root stays on the footer chip as live work. An in-flight
        headless turn is stopped first: its CLI child would otherwise outlive
        the row, and keep writing the transcript this delete removes.
        """
        await self._release_own_tabs()
        end_process_activity(self.id, message="deleted")
        await self._drop_callbacks()
        if self.hub_route:
            # The hub removes the process on the machine and its own route; a
            # failure there keeps this handle so the delete can be retried —
            # the hub applies the same rule one tier down.
            relayed = await self._relay_json(None, method="DELETE", refresh=False)
            if isinstance(relayed, ApiFailResponse):
                raise RuntimeError(f"deployed agent process delete failed: {relayed.message}")
        else:
            await self._stop_headless_turn(source="delete")
        if delete_chats and not self.hub_route:  # a route row owns no transcript here
            self._delete_session_transcript()
        result = await super().delete()
        transcript_cache.invalidate(self.id)
        clear_process_hook_callbacks(str(self.id))
        # The dedup key outlives the instance by design (module-level, keyed by
        # process id), so the row has to be dropped explicitly here or it leaks
        # for the lifetime of the server — and a recycled id would start out
        # deduping against a dead process's last broadcast.
        _release_process_transcript_state(self)
        return result

    def _delete_session_transcript(self) -> None:
        """Remove this process's on-disk transcript so the on-disk read paths
        stop re-deriving the deleted session AND the conversation stops being
        readable. No-op when there is no session id or no transcript on disk.

        A tombstone left by an earlier build (``<name>.deleted``) is removed
        too: those files are exactly the content this delete is meant to
        destroy, and the user was told it was already gone.
        """
        if not self.session_id:
            return
        try:
            path = self.driver.transcript_path(self)
        except Exception as e:
            logger.debug("delete: transcript_path lookup failed for %s: %s", self.session_id, e)
            return
        if path is None:
            return
        for victim in (path, path.with_name(path.name + ".deleted")):
            if not victim.exists():
                continue
            try:
                victim.unlink()
                logger.info("deleted session transcript %s", victim.name)
            except OSError as e:
                logger.warning("delete of %s failed: %s", victim, e)

    def _shell_escape(self) -> str | None:
        """The driver's shell-mode key (``pty_shell_escape``); a driver predating the trait has none."""
        return getattr(self.driver, "pty_shell_escape", None)

    def _supports_plan_mode(self) -> bool:
        """Driver capability flag surfaced on the entity for the chat plan
        toggle. Defensive: a driver predating the capability resolves False
        rather than 500-ing the serializer."""
        try:
            fn = getattr(self.driver, "supports_plan_mode", None)
            return bool(fn(self)) if fn else False
        except Exception:
            return False

    @property
    def cli_options(self) -> "AgentOptions":
        """Deserialize cli_config into a live ``AgentOptions`` via the driver.

        The concrete class depends on ``self.worker_type`` (claude/codex/copilot),
        but callers only use the shared ``AgentOptions`` base contract
        (``workdir``, ``env_vars``, ``add_dirs``, ``fork_session_id``,
        ``cli_cmd``/``to_shell_string``) — no vendor type leaks out.
        """
        return get_driver(self.worker_type).cli_options(self)

    @property
    def agent_options(self) -> "AgentOptions":
        """The launch bundle for this process — prompt, model, skills, dirs,
        permissions. Preferred spelling; ``cli_options`` stays as the alias the
        driver layer is named after."""
        return self.cli_options

    @property
    def cmd_line(self) -> str:
        """Return the full CLI command string that would be used to launch this process."""
        return self.cli_options.to_shell_string()

    # ── remote route rows ─────────────────────────────────────────────────
    # A process opened on a REMOTE deployment lives on that machine; the local
    # row (``hub_route=True``, adopted at the hub's id by ``adopt_route``) only
    # carries the hub's PROJECTION of it and relays every action there, on the
    # shared hub verbs and the request forwarder (``HubProxy``).
    # Caller-less sweeps go through ``local_rows`` so they never see one.

    #: The derived axes a route row persists instead of computing.
    REMOTE_PROJECTION_KEYS: ClassVar[tuple[str, ...]] = (
        "worker_status",
        "worker_status_detail",
        "worker_status_detail_id",
        "goal_met",
        "busy",
        "ready_for_input",
        "queue",
        "total_cost_usd",
    )

    @classmethod
    async def local_rows(cls, *args, **kwargs) -> list["AgenticProcess"]:
        """``get_all`` minus the route rows — the ONE entry point for every
        caller-less mechanism that acts on process rows (boot sweeps, drains,
        headless reuse, transcript routing): a route row has no local worker."""
        return [row for row in await cls.get_all(*args, **kwargs) if not row.hub_route]

    @classmethod
    async def of_shells(cls, shell_ids: Iterable[str]) -> list["AgenticProcess"]:
        """The sessions of this machine that run in one of these terminals."""
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp

        ids = list(shell_ids)
        match = ExpressionNode(op=QueryOp.IN, operands=["shell_id", ids])
        return await cls.local_rows(entities_filter=QueryFilter(match=match)) if ids else []

    @classmethod
    async def adopt_route(cls, *, process_id: str, deployment, agent, owner=None) -> "AgenticProcess":
        """Adopt the hub's process for ``deployment`` AT THE HUB'S ID — never
        re-minted, the ``Deployment.adopt_from_hub`` rule — as a route row."""
        from flow_sdk.builtin.agent import worker_type_value  # noqa: PLC0415

        route = cls(
            id=process_id,
            hub_route=True,
            remote=True,
            name=agent.display_name,
            process_type=ProcessKind.CHAT.value,
            visible=True,
            pty_mode=False,
            worker_type=worker_type_value(agent.worker_type),
            project_id=agent.project_id,
            target_typeid_str=str(agent.typeid),
            deployment_id=deployment.id,
            context_data={"launched_by_agent": agent.name},
        )
        route.apply_remote_projection(await route._read_remote_projection() or {})
        await route.save(owner)
        return route

    @property
    def remote_projection(self) -> dict:
        value = (self.context_data or {}).get("remote_projection")
        return dict(value) if isinstance(value, dict) else {}

    def apply_remote_projection(self, descriptor: dict) -> bool:
        """Adopt the hub's descriptor; True when something changed. Real fields
        land on the row, the derived axes in ``context_data["remote_projection"]``."""
        changed = False
        if "status" in descriptor and ss.from_remote(descriptor["status"]) != self.status:
            self._project_status(
                ss.from_remote(descriptor["status"]), False
            )  # a new status, not looked at yet; the worker's machine decided it
            changed = True
        for name in ("session_id", "last_active_at"):
            if name in descriptor and getattr(self, name, None) != descriptor[name]:
                setattr(self, name, descriptor[name])
                changed = True
        projection = {k: descriptor.get(k) for k in self.REMOTE_PROJECTION_KEYS if k in descriptor}
        if (self.context_data or {}).get("remote_projection") != projection:
            self.context_data = {**(self.context_data or {}), "remote_projection": projection}
            changed = True
        return changed

    def _dump_remote_projection(self, data: dict) -> dict:
        """The serializer's answer for a route row: the projection, no local I/O."""
        data.update(self.remote_projection)
        for key in self.REMOTE_PROJECTION_KEYS:
            data.setdefault(key, None)
        data["queue"] = data.get("queue") or {"enabled": True, "entries": []}
        data["supports_plan_mode"] = False
        data["supports_shell_command"] = False
        return data

    def _remote_refusal(self, verb: str) -> ApiFailResponse:
        """A verb that only makes sense next to the worker (PTY open, restart)."""
        return ApiFailResponse(
            message=f"this process runs on a remote deployment; {verb} is not available from here",
            status_code=409,
        )

    async def _read_remote_projection(self) -> dict | None:
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        descriptor = await HubProxy.try_call("GET", self.get_type(), self.id)
        return descriptor if isinstance(descriptor, dict) else None

    async def _refresh_remote_projection(self) -> None:
        """Re-read the hub's projection and broadcast it if it moved — that save
        is the WS ``data_op`` the chat panel keys busy/ready on."""
        descriptor = await self._read_remote_projection()
        if descriptor is not None and self.apply_remote_projection(descriptor):
            await self.save(notify=True)

    async def _relay_json(
        self, action: str | None, *, method: str = "POST", body: dict | None = None, refresh: bool = True
    ):
        """Forward one JSON action to the hub, unchanged. ``refresh`` re-reads the
        projection afterwards — off for pure reads and for verbs after which the
        row is idle or gone."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        etype, eid = self.get_type(), self.id
        try:
            if method == "GET":
                data = await HubProxy.try_call("GET", etype, eid, action)
                if data is None:
                    raise HubError(503, "hub unreachable or refused")
            elif method == "DELETE":
                data = await HubProxy.call("DELETE", etype, eid, action)
            else:
                data = await HubProxy.call("POST", etype, eid, action, payload=body or {})
        except HubError as exc:
            status = exc.status_code if 400 <= (exc.status_code or 0) < 600 else 503
            return ApiFailResponse(message=f"deployed agent process: {exc.reason}", status_code=status)
        if refresh:
            await self._refresh_remote_projection()
        return ApiSuccessResponse(data=data)

    async def _relay_stream(self, action: str, *, marks_busy: bool = False):
        """Forward a streaming action through ``HubProxy.forward`` (the incoming request,
        verbatim, hub-authenticated by the shared client). ``marks_busy`` makes the
        projection say busy for the life of the stream; the projection is re-read
        when the response finishes, disconnects included — a background task."""
        from starlette.background import BackgroundTask  # noqa: PLC0415 — app-layer dep

        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.transport import hub_http  # noqa: PLC0415

        request_info = get_current_request_info()
        if request_info is None or request_info.request is None:
            return ApiFailResponse(message="No request info")
        if marks_busy and self.apply_remote_projection(
            {**self.remote_projection, "busy": True, "ready_for_input": False}
        ):
            await self.save(notify=True)
        response = await HubProxy.forward(
            request_info.request, hub_http.hub_graph_url(self.get_type(), self.id, action)
        )
        release = response.background

        async def _finish() -> None:
            try:
                if release is not None:
                    await release()
            finally:
                await self._refresh_remote_projection()

        response.background = BackgroundTask(_finish)
        return response

    @model_serializer(mode="wrap")
    def api_json_serializer(self, nxt, info: SerializationInfo):
        data = super().api_json_serializer(nxt, info)
        if info.context and info.context.get("skip_api_serializer"):
            return data
        if data is None:
            return None
        if self.hub_route:
            return self._dump_remote_projection(data)
        # Emit all three status axes fresh (nothing here is persisted — the
        # skip_api_serializer path took the early-return above). See
        # docs/agent/agentic_process_statuses.md for the model.
        computed = self.fetch_worker_status()
        data["worker_status"] = str(computed) if computed else None
        # The CLI's own sentence behind a bare ERROR ("Not logged in · Please
        # run /login"). Only resolved for the error status — it costs a second
        # tail read, and there is nothing to say for any other state.
        detail = self._worker_status_detail(computed)
        data["worker_status_detail"] = detail.text if detail else None
        # WHICH refused turn this is, so a consumer can tell a re-read of the
        # same entry from a genuinely new failure. The sentence cannot: every
        # signed-out turn writes the identical one, so the harness-login modal
        # keyed on it never re-opened after the user dismissed it once.
        data["worker_status_detail_id"] = detail.entry_id if detail else None
        data[PENDING_USER_INPUT_KEY] = self.pending_user_input()
        data["goal_met"] = self._goal_met()
        data["status"] = self.status
        data["dismissed"] = self.dismissed
        busy = ss.is_working(self.status)
        data["busy"] = busy
        # A worker parked on background work: not a turn (``busy`` is false) but the agent's process
        # is alive and holds the work. The UI offers to end it; see ``stop-background``.
        data["background_work"] = prompt_worker_has_background_work(self.id)
        data["subagents"] = [agent.model_dump(mode="json") for agent in listed_subagents(str(self.id))]
        data["ready_for_input"] = (
            ss.accepts_prompt(self.status, pty_mode=bool(self.pty_mode), has_session=bool(self.session_id))
            and not self.launch_blocked()
        )
        data["queue"] = self._queue_state()
        data["supports_plan_mode"] = self._supports_plan_mode()
        # A command link can run in this session's own shell mode (``run_shell_command``).
        data["supports_shell_command"] = bool(self._shell_escape() and self.pty_mode)
        data["additional_dirs"] = [
            path
            for path in (data.get("additional_dirs") or [])
            if not self.asset_workspace._is_process_assets_path(path)
        ]
        # NOTE: cmd_line is intentionally NOT computed here. Resolving it walks
        # cli_options -> transcript_descriptor -> get_claude_session, i.e. live
        # worker work with disk I/O — which must never run inside a model_dump()
        # (the universal currency for persistence, query-filter, WS broadcast and
        # REST response). The launch command is fetched explicitly, per-process,
        # via the "cmd-line" action below, only when the UI actually needs it.
        # Derive per-process execution folders when absent from the row.
        # Rows synced before this field existed have no folder dicts; the
        # record's on-disk layout is deterministic from (type, id), so we
        # resolve folders via a bare record + its default_path.
        missing = [a for a in ("exe_folder", "input_folder", "output_folder", "assets_folder") if not data.get(a)]
        if missing and self.id:
            try:
                base = self._record_dir()
                folder_map = {
                    "exe_folder": base / "execution",
                    "input_folder": base / "execution" / "input",
                    "output_folder": base / "execution" / "output",
                    "assets_folder": base / "execution" / "assets",
                }
                for attr in missing:
                    p = folder_map.get(attr)
                    if p is not None:
                        folder_ref = FSRef(p).to_dict()
                        # The path may be intentionally unmaterialized. These
                        # four projections are directories by contract, so do
                        # not let filesystem existence mislabel them as files.
                        folder_ref["ref_type"] = "folder"
                        data[attr] = folder_ref
            except Exception:
                pass
        return data

    def fetch_worker_status(self) -> WorkerStatus | None:
        """Public accessor for the live worker status.

        Derives the status from the worker's session transcript tail (via the
        driver) plus liveness reconciliation — see
        :meth:`_discover_status_from_transcript` for the projection rules.
        This is the supported entry point; call it instead of the private
        projection. Each call is a transcript tail-read, so a path that needs
        the value more than once should fetch once and pass it along (e.g.
        ``is_ready_for_input(self, worker_status=...)``).
        """
        if self.hub_route:
            raw = self.remote_projection.get("worker_status")
            try:
                return WorkerStatus(raw) if raw else None
            except ValueError:
                return None
        if ss.is_session_error(self.status):
            return WorkerStatus.ERROR
        t0 = time.monotonic()
        discovered = transcript_cache.terminal_status(self, self._discover_status_from_transcript)
        took_ms = (time.monotonic() - t0) * 1000
        # Synchronous file discovery on the event loop, run for EVERY process a
        # response serializes: a list of N processes stalls the loop N times this.
        if took_ms >= 25:
            toplog.log(
                "agentic_process.load",
                "worker status discovery slow ms=%.0f process=%s driver=%s status=%s",
                took_ms,
                self.id,
                self.driver.name,
                self.status,
            )
        # A question the hook reported outranks a mid-turn tail: the worker is
        # waiting on the user, not working (see ``pending_user_input``).
        if discovered is not WorkerStatus.ERROR and self.pending_user_input() is not None:
            return WorkerStatus.PENDING_USER
        if self.status in (ss.CLOSING, ss.CLOSED):
            return discovered if discovered and is_worker_terminal(discovered) else None
        # The turn ended, the work it launched did not: the session is not done.
        if discovered is WorkerStatus.COMPLETE and self.background_tasks():
            return WorkerStatus.BACKGROUND_WORK
        return discovered

    def warm_transcript_reads(self) -> None:
        """The transcript reads a send makes, made now so their caches are warm (``transcript_cache.warm``).
        Kept beside those reads so the warm-up cannot drift from what a send asks for."""
        if self.hub_route:
            return
        status = self.fetch_worker_status()
        self._goal_met()
        self.pending_user_input()
        self._worker_status_detail(status)

    def _work_in_progress(self, tasks: list[dict]) -> list[dict]:
        """The reported *tasks* that are the session's own work, still going. Only Claude answers."""
        check = getattr(self.driver, "work_in_progress", None)
        path = transcript_cache.transcript_path(self) if check else None
        return check(path, tasks) if path else tasks

    def _goal_met(self) -> bool:
        """The worker's ``/goal`` was judged met. Only vendors with goals (Claude) answer."""
        check = getattr(self.driver, "goal_met", None)
        path = transcript_cache.transcript_path(self) if check else None
        return bool(path) and check(path)

    def _worker_status_detail(self, worker_status: "WorkerStatus | None") -> "StatusDetail | None":
        """The CLI's own error entry — its sentence and its entry id — when the
        worker status is ERROR.

        Best-effort and never raising: a missing transcript, an unreadable file
        or a driver without a detail hook all yield ``None``, and the surface
        falls back to the plain status label.
        """
        if worker_status != WorkerStatus.ERROR:
            return None
        try:
            read = getattr(self.driver, "status_detail", None)  # the vendor's own reader
            path = transcript_cache.transcript_path(self) if read else None
            return transcript_cache.settled_read(path, "detail", lambda: read(path)) if path else None
        except Exception:
            logger.debug("worker_status_detail lookup failed", exc_info=True)
            return None

    def _discover_status_from_transcript(self) -> WorkerStatus | None:
        """Derive the RAW worker status from the worker's transcript via the driver.

        "What we found" — the raw vendor state, in worker lingo, with NO logical
        projection. The logical process status (``ready``/``busy``) and the dead-PTY
        / aged-terminal meanings are derived elsewhere: ``status_predicates`` for
        busy/ready, the OS-liveness axis (``pty_recovery`` + ``_on_pty_exit``) for
        dead PTYs. This method must never synthesize a status the transcript didn't
        show.

        Internal — do NOT call directly from outside this class; use
        :meth:`fetch_worker_status`. (Tests monkeypatch THIS method as the single
        implementation point; the public accessor delegates here.)

        The one reconciliation kept is ``_post_tool_idle_complete``: when
        ``stream_transcript`` exited via the post-tool-idle settle (the worker
        finished its tool work but hasn't written its terminal marker yet), the
        transcript *will* show COMPLETE — this just agrees with the early settle
        rather than briefly reporting a stale WORKING. It is transcript-consistency,
        not a projection.

        Returns ``None`` when there is no transcript to read (nothing found); the
        busy predicate keys on the prompt lock / ``_turn_in_flight`` for the
        spin-up gap, so a null worker status does not mask an in-flight turn.
        """
        if getattr(self, "_post_tool_idle_complete", False):
            return WorkerStatus.COMPLETE
        path = transcript_cache.transcript_path(self)
        if path is None:
            # No transcript on disk yet. Report the raw boot state (INITIALIZING)
            # only while the lifecycle is STARTING; a RUNNING worker with no
            # transcript is spawned-and-idle (nothing found → None, which the
            # serializer surfaces as a null worker_status and the wire status
            # resolves to ``ready`` unless a turn is in flight).
            if not (self.session_id or self.shell_id):
                return None
            if self.status == ss.STARTING:
                return WorkerStatus.INITIALIZING
            return None
        return transcript_cache.settled_read(path, "status", lambda: self.driver.tail_status(path))

    @action.all(action_name="status")
    async def get_status(self):
        """Return the status axes: lifecycle ``status`` (FSM, verbatim), the
        derived ``busy`` boolean (turn-in-flight), raw ``worker_status``
        (nullable), and the derived ``ready_for_input``. Same derivation the
        serializer applies, so an on-demand poll and a broadcast can never
        disagree."""
        if self.hub_route:
            relayed = await self._relay_json("status", method="GET", refresh=False)
            if isinstance(relayed, ApiSuccessResponse) and self.apply_remote_projection(relayed.data or {}):
                await self.save(notify=True)  # the status payload IS the projection
            return relayed
        worker_status = self.fetch_worker_status()
        return ApiSuccessResponse(
            data={
                "status": self.status,
                "dismissed": self.dismissed,
                "busy": ss.is_working(self.status),
                "worker_status": str(worker_status) if worker_status else None,
                "ready_for_input": ss.accepts_prompt(
                    self.status, pty_mode=bool(self.pty_mode), has_session=bool(self.session_id)
                ),
            }
        )

    @property
    def is_idle(self) -> bool:
        """True when the session has no worker and none is coming up or going down."""
        return not (bool(self.shell_id) or not self.pty_mode) or not ss.has_worker(
            self.status, pty_mode=bool(self.pty_mode), resting=self.resting
        )

    async def is_detached(self) -> bool:
        """Whether this session's worker runs with no terminal attached; keeps ``detached`` current."""
        shell = await self.shell()
        found = shell is not None and await shell.is_detached()
        await self._set_detached(found)
        return found

    async def _set_detached(self, value: bool) -> None:
        if self.detached != value:
            self.detached = value
            await self.save()
            await self.notify_updated()

    async def end_detached(self) -> bool:
        """End a detached worker (Run now on a missed trigger). True when one was running."""
        shell = await self.shell()
        if shell is None or not await shell.is_detached():
            return False
        await shell.terminate_worker()
        await self._set_detached(False)
        return True

    async def is_running(self) -> bool:
        """True when the Claude CLI worker process is actively running in the PTY."""
        if str(self.id) in _GOING_TO_REST:
            return False  # a prompt starts it again, once it is down (``_OPEN_LOCKS``), instead of being typed into it
        shell = await self.shell()
        if shell is None:
            return False
        return await shell.worker_alive()

    # ── Advanced API ──────────────────────────────────────────────────────────

    async def shell(self) -> "Shell | None":
        """The Shell entity for this process. None until start_pty() is called.

        Async method — requires Shell.get_by_id() DB lookup.
        Use for reading raw PTY output, attaching WS viewers, inspecting worker PID.
        """
        if not self.shell_id:
            return None
        from flow_sdk.builtin.shell import Shell

        return await Shell.get_by_id(self.shell_id)

    async def get_compute_node(self):
        """Return the linked shell's compute node, or None when no shell exists."""
        shell = await self.shell()
        return shell.compute_node if shell else None

    async def link_node(self):
        """A link in this process's turns names a path on its shell's machine."""
        shell = await self.shell()
        return await shell.link_node() if shell else None

    async def link_roots(self) -> list[str]:
        """Where the worker IS (its shell) first, then its own workdir and project."""
        shell = await self.shell()
        if shell:  # the shell already adds this process's mounted dirs
            return [*await shell.link_roots(), *await super().link_roots()]
        return [*await super().link_roots(), *await self.mounted_dirs()]

    async def mounted_dirs(self) -> list[str]:
        """The ``--add-dir`` folders the worker reads from; its output names paths under them."""
        await self.get_project()  # stamps the project context dirs resolved_add_dirs reads
        return list(self.resolved_add_dirs)

    async def set_session_id(self, session_id: str) -> None:
        """Bind this process to an existing Claude session before start_pty()."""
        self.session_id = session_id
        await self.save()
        # Binding an EXISTING session (resume/adopt) means its subject is already
        # on disk — stamp the history-style default name immediately so the row
        # reads right before the worker even starts. Non-pinning, best-effort.
        try:
            await self.stamp_default_name()
        except Exception:
            logger.debug("AgenticProcess %s: default-name stamp on bind failed", self.id, exc_info=True)

    async def inject(self, message: str) -> None:
        """Inject a message directly into the live PTY, bypassing prompt() routing.

        Sends Escape first (200ms wait) to dismiss any active numeric prompt,
        then sends message as keystrokes.
        Use for: /clear, /rename, custom slash commands, debugging PTY state.
        """
        if not self.shell_id:
            logger.warning("AgenticProcess %s: no active shell, cannot inject message", self.id)
            return

        await self.send(b"\x1b")
        await asyncio.sleep(0.2)

        logger.info("AgenticProcess %s: injecting message: %s", self.id, message[:80])
        await self.send(message)

    @property
    def assistant_enabled(self) -> bool:
        """Whether the Flowpad Assistant project is mounted for this process.

        The per-process ``load_flowpad_assistant`` flag wins when explicitly
        set (True/False); otherwise it inherits the global
        ``ServiceConfig.load_flowpad_assistant`` default. The driver reads
        THIS (not the global) when building the worker's ``--add-dir`` set.
        """
        if self.load_flowpad_assistant is not None:
            return self.load_flowpad_assistant
        from flow_sdk.config import default_service_config  # noqa: PLC0415

        return default_service_config.load_flowpad_assistant

    @property
    def resolved_add_dirs(self) -> list[str]:
        """The ``--add-dir`` set the driver should mount for this process.

        ``additional_dirs`` plus the owning project's ``include_dirs`` (context
        folders) plus the Flowpad Assistant project root prepended when
        :attr:`assistant_enabled` (all de-duped so a dir listed twice doesn't
        double). Both the PTY and print-mode driver paths read this so they
        mount the same surface.

        The project's context folders are read from the ``_project_context_dirs``
        cache stamped by :meth:`get_project` (this property is sync and cannot
        await a project fetch). Launch paths call ``get_project`` first, so the
        cache is fresh as of launch.
        """
        additional = [d for d in (self.additional_dirs or []) if not self.asset_workspace._is_process_assets_path(d)]
        context = [d for d in (self.__dict__.get("_project_context_dirs") or []) if d not in additional]
        dirs = additional + context
        assets_path = self.asset_workspace._process_assets_path()
        hook_assets_active = bool(self.process_hook_events and getattr(self.driver, "process_hooks_use_assets", False))
        process_assets_active = bool(
            hook_assets_active
            or self.embedded_asset_refs
            or self.embedded_subagent_ids
            or self.get_agents_json()
            or self.instructions
            or self.instruction_content
        )
        if process_assets_active:
            assets_str = str(assets_path)
            if assets_str not in dirs:
                dirs.append(assets_str)
        # The skills of the plugins this session has, for an agent that reads folders of them.
        dirs += [d for p in self.__dict__.get("_plugins") or () for d in p.skill_roots]
        # The run's input folder — pasted files and a ``run(input=…)`` DataSpec — is mounted, not just
        # named in a prompt, so the worker can read it under its own permissions.
        from flow_sdk.builtin.agentic_process.process_io import input_dir  # noqa: PLC0415

        input_folder = input_dir(self)
        if input_folder.is_dir() and str(input_folder) not in dirs:
            dirs.append(str(input_folder))
        if not self.assistant_enabled:
            return dirs
        from flow_sdk.builtin.agentic_process.assistant_view import assistant_mount  # noqa: PLC0415

        core_dir = str(assistant_mount(self.assistant_skills))
        return [core_dir] + [d for d in dirs if d != core_dir]

    def enable_assistant(self) -> "AgenticProcess":
        """Mount the Flowpad Assistant for this process (skills/agents discoverable).

        Currently just flips the per-process ``load_flowpad_assistant`` flag
        on; the driver picks it up via :attr:`assistant_enabled` when building
        the worker command. Returns ``self`` for chaining — the caller persists
        via ``save()``.
        """
        self.load_flowpad_assistant = True
        return self

    def _resolve_always_use_skills_block(self) -> str:
        """The project's ``always_use_skills`` as a system-prompt directive.

        A project's skills are otherwise only OFFERED — their name and
        description are listed in context and the model decides whether to
        invoke one. Measured on a freshly cloned help-desk project: a prompt
        that did not name the skill produced ZERO ``Skill`` invocations and an
        improvised answer that merely *looked* like the skill's schema, because
        the description alone is enough to fake the shape. Naming the skill in
        the prompt invoked it properly. So "the skill is available" and "the
        skill is applied" are two different things, and only the second is what
        a project author sharing a help desk actually means.

        Read from the repo's own ``.flowpad/bootstrap.json`` rather than from
        local settings, because the declaration has to survive the trip: someone
        who received the project over git gets the author's intent with it.

        Best-effort by construction — no workdir, no manifest, or a manifest that
        declares nothing all mean "no directive", never a failed launch.

        Cached in ``context_data``, and it is not an optimization worth
        skipping: this resolves on EVERY headless/print turn, not once per
        launch, so an uncached read re-opens and re-parses the manifest on every
        message the worker receives. The manifest is a file in the project the
        process is already pinned to; it does not change under a running
        session. ``""`` is cached as readily as a directive — "this project
        declares nothing" is an answer, and re-deriving it per turn is the same
        waste.
        """
        data = self.context_data or {}
        cached = data.get("always_use_skills_block")
        if cached is not None:
            return cached
        block = self._read_always_use_skills_block()
        self.context_data = {**data, "always_use_skills_block": block}
        return block

    def _read_always_use_skills_block(self) -> str:
        """The uncached read behind :meth:`_resolve_always_use_skills_block`."""
        workdir = (self.workdir or "").strip()
        if not workdir:
            return ""
        try:
            from pathlib import Path as _Path  # noqa: PLC0415

            from flow_sdk.assets.flow_json import read_always_use_skills  # noqa: PLC0415

            skills = read_always_use_skills(_Path(workdir))
        except Exception:  # noqa: BLE001 -- a manifest must never fail a launch
            return ""
        if not skills:
            return ""
        listed = ", ".join(f"`{name}`" for name in skills)
        return (
            f"This project declares that the following skill(s) apply to every request: {listed}. "
            "Use them without being asked — treat each turn as though the user had named them. "
            "Follow the skill's own instructions rather than inferring its shape from its description."
        )

    @action.post(action_name="set-display-context")
    async def set_display_context_action(self, data: dict | None = None) -> "ApiResponse":
        """The shown page reports its live state (TS ``process.setDisplayContext``).

        Bound to the target on display now; quiet — no turn starts. See
        ``display_context.py`` for how the agent receives it.
        """
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        if not isinstance(data, dict):
            return ApiFailResponse(message="data must be a JSON object", status_code=400)
        try:
            updated = with_display_context(self.context_data, data)
        except NothingShown as e:
            return ApiFailResponse(message=str(e), status_code=409)
        except DisplayContextTooLarge as e:
            return ApiFailResponse(message=str(e), status_code=413)
        if updated is not None:  # None: the page reported what is already stored
            self.context_data = updated
            await self._save_display_authoritative()
        return ApiSuccessResponse(data=describe_display_context(self.context_data))

    @action.get(action_name="display-context")
    async def display_context_action(self) -> "ApiResponse":
        """``{fresh, target, version, updated_at, data}`` — ``flow context display``."""
        from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

        return ApiSuccessResponse(data=describe_display_context(self.context_data))

    @action.post(action_name="add-dir")
    async def add_dir(self, path: str) -> "ApiResponse":
        """Append a directory to additional_dirs (passed to Claude via --add-dir).

        Also kicks off a one-shot indexer scan over the new path so any skills
        / agents living under it become discoverable via ``get_asset_descriptors``
        without requiring a manual ``flow record index``.
        """
        from flow_sdk.responses.response import ApiSuccessResponse

        if path not in (self.additional_dirs or []):
            self.additional_dirs = list(self.additional_dirs or []) + [path]
            await self.save()
            await _index_additional_dir(path)
        return ApiSuccessResponse()

    @action.post(action_name="remove-dir")
    async def remove_dir(self, path: str) -> "ApiResponse":
        """Remove a directory from additional_dirs. No-op if not present."""
        from flow_sdk.responses.response import ApiSuccessResponse

        if path in (self.additional_dirs or []):
            self.additional_dirs = [d for d in (self.additional_dirs or []) if d != path]
            await self.save()
        return ApiSuccessResponse()

    # ── Timeout handling ──────────────────────────────────────────────────────

    async def _on_timeout(self) -> None:
        """Called when API_TIMEOUT is detected (no transcript line for API_TIMEOUT_SECONDS after the last prompt).

        Invisible processes: kills the worker (SIGTERM → SIGKILL) so they don't
        linger consuming resources. The JSONL will eventually go stale → INACTIVE.

        Visible processes: worker is left alive (API may recover); a warning is
        logged here and in the browser console.
        """
        if self.visible:
            return
        shell = await self.shell()
        if shell:
            await shell.terminate_worker()

    # ── Close ─────────────────────────────────────────────────────────────────

    # ── Tab integration (docs/tab-management.md) ──────────────────────────────
    async def teardown_for_tab(self) -> None:
        """``Tab.close`` dispatch hook: closing a process tab tears down the
        worker + linked shell (today's terminal-close semantics)."""
        await self.close()

    async def rename(self, name: str) -> None:
        """An explicit user choice always pins, including a same-text rename."""
        from .naming.service import reconcile_name

        # Snapshot native cursors before the user's edit so already-existing
        # manual metadata cannot later replay over this newer explicit choice.
        driver = self._restart_driver()
        baseline = await asyncio.to_thread(driver.naming_adapter.read, self) if driver else ()
        result = await reconcile_name(str(self.id), user_name=name, baseline_observations=baseline)
        if result.process is not None:
            self.name = result.process.name
            self.naming_state = result.process.naming_state
            self.auto_rename = result.process.auto_rename

    async def reconcile_name(self, *, first_prompt: str | None = None):
        from .naming.runtime import refresh_process_name

        current = await refresh_process_name(self, first_prompt=first_prompt)
        if current is not None:
            self.name = current.name
            self.naming_state = current.naming_state
            self.auto_rename = current.auto_rename
        return current

    @action.get(action_name="report_event")
    async def report_event_action(self):
        """Shared first-input fallback with optional provider event handling."""
        from .events import AgenticProcessEventName

        request_info = get_current_request_info()
        raw_name = (request_info.sub_path or "").strip("/") if request_info else ""
        try:
            event = AgenticProcessEventName(raw_name)
            data = json.loads(request_info.get_param("data") or "{}")
        except (ValueError, TypeError):
            return ApiFailResponse(message="Invalid process event")
        if not isinstance(data, dict):
            return ApiFailResponse(message="Event data must be an object")
        prompt = data.get("prompt")
        if (
            event is AgenticProcessEventName.FIRST_PROMPT
            and isinstance(prompt, str)
            and not prompt.lstrip().startswith("/")
        ):
            await self.reconcile_name(first_prompt=prompt)
        driver = self._restart_driver()
        handler = getattr(driver, "report_event", None)
        result = await handler(self, event, data) if callable(handler) else {"handled": False}
        return ApiSuccessResponse(
            data={
                **result,
                "accepted": True,
                "scheduled": False,
                "process_id": self.id,
                "worker_type": self.worker_type,
                "event_name": event.value,
                "event_data": data,
                "session_id": self.session_id,
            }
        )

    async def stamp_default_name(self) -> bool:
        """Compatibility entry point for shared name reconciliation on lifecycle edges."""
        before = self.name
        await self.reconcile_name()
        return self.name != before

    async def close(self) -> bool:
        """Terminate this process and close its linked shell entity.

        The Shell row is deleted by ``shell.close()``, but ``shell_id`` stays
        reserved on the process so a future open reuses the same process-owned
        tab identity instead of allocating a second shell from a stale opener.

        Returns True on success, False if already terminated or on error.
        """
        logger.info(f"AgenticProcess {self.id}: close")

        # End the process's activity here, not only when a terminal worker status happens
        # to arrive on a flush: a process closed or deleted mid-turn produces no further
        # flush, and its row would sit on the footer chip as live work forever.
        end_process_activity(self.id, message="closed")

        try:
            shell_id = self.shell_id
            self.apply_status(StatusEvent.EXIT_REQUESTED)
            self.visible = False
            await self.save()

            if shell_id:
                from flow_sdk.builtin.shell import Shell

                shell: Shell = await Shell.get_by_id(shell_id)
                if shell:
                    await shell.close()

            await self._stop_headless_turn(source="close")
            from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import cleanup

            cleanup(self)

            self.sidecar_shell_id = None
            self.apply_status(StatusEvent.WORKER_EXITED)
            await self.save()

            # Soft-close this process's terminal Tab(s). close() is a full
            # teardown but does NOT delete the AgenticProcess row (it persists
            # as ``stopped``), so the generic delete → orphan-Tab cleanup in
            # Entity.delete never fires and the chip would linger. Hide the Tab
            # directly (membership-only — teardown is already happening here).
            try:
                from flow_sdk.builtin.tab import hide_tabs_for_target

                await hide_tabs_for_target(self.type, str(self.id))
            except Exception as tab_exc:
                logger.warning(f"AgenticProcess {self.id}: tab hide on close failed: {tab_exc}")
            return True

        except Exception as e:
            logger.exception(f"AgenticProcess {self.id} close error: {e}")
            self.apply_status(StatusEvent.CRASHED)
            await self.save()
            return False

        finally:
            # Drop the process-scoped broadcast dedup key: it lives in a
            # module-level dict, so nothing else releases it when the process
            # goes down. Clearing on BOTH exits (closed / failed-to-close) also
            # means a later re-open starts with no history and broadcasts its
            # first key instead of silently deduping against the pre-close one.
            _release_process_transcript_state(self)

    # ── HTTP actions ──────────────────────────────────────────────────────────

    @action.post(action_name="open")
    async def _http_open(self) -> ApiSuccessResponse | ApiFailResponse:
        """HTTP: invoke :meth:`start_pty` and move lifecycle status to starting/running.

        Action name kept as ``open`` for back-compat with existing UI / TS SDK
        clients; the underlying behaviour is PTY spawn (``start_pty``).

        POST body: {instruction?, visible?, session_id?, retry?, theme?}

        ``retry: true`` is the explicit user-retry signal — it clears the
        ``start_failure`` latch so a failed-to-start process relaunches.
        """
        if self.hub_route:
            return self._remote_refusal("open")
        toplog.log("agentic_process.load", "open request received process=%s", self.id)
        request_info = get_current_request_info()
        # Capture the WebSocket connection ID so the worker can target this tab explicitly
        if request_info and request_info.request_connection_id:
            self.connection_id = request_info.request_connection_id
        body = await request_info.get_post_data() if request_info else {}
        # Palette of the terminal the client is rendering this worker into.
        # Anything other than the two known values leaves the previous value
        # in place rather than un-pinning the worker's theme.
        theme = body.get("theme")
        if theme not in ("light", "dark"):
            theme = None
        instruction = body.get("instruction")
        visible = body.get("visible")
        retry = bool(body.get("retry"))
        # Support legacy worker_session_id in POST body for older clients
        session_id_override = body.get("session_id") or body.get("worker_session_id")
        return await self.start_pty(
            instruction=instruction,
            visible=visible,
            retry=retry,
            session_id_override=session_id_override,
            terminal_theme=theme,
        )

    async def reap_if_orphaned(self, *, grace_seconds: int = 10) -> bool:
        """Force-complete a stuck STOPPING transition when the worker is gone.

        Same liveness predicates ``os_status`` exposes (``has_attachable_pty``
        + ``worker_alive``). Writes ``STOPPED`` only when the row is
        ``STOPPING``, has been in that state for at least ``grace_seconds``
        (don't race live transitioners), and the worker is demonstrably gone.

        Returns True iff the persisted status was advanced. Idempotent —
        calling on a non-STOPPING row is a cheap no-op.
        """
        from datetime import datetime, timedelta, timezone

        if self.status != ss.CLOSING:
            return False
        updated = self.updated_date
        if updated and isinstance(updated, str):
            try:
                updated = datetime.fromisoformat(updated.replace("Z", "+00:00"))
            except Exception:
                updated = None
        cutoff = datetime.now(tz=timezone.utc) - timedelta(seconds=grace_seconds)
        if updated and updated > cutoff:
            return False
        shell = await self.shell() if self.shell_id else None
        has_pty = False
        alive = False
        if shell is not None:
            try:
                has_pty = bool(await shell.has_attachable_pty())
            except Exception:
                has_pty = False
            try:
                alive = bool(await shell.worker_alive())
            except Exception:
                alive = False
        if has_pty or alive:
            return False
        self.apply_status(StatusEvent.WORKER_EXITED)
        await self.save()
        return True

    async def _collect_os_status_payload(self) -> dict:
        """Build the os-status payload for this process. Pure data-collection;
        no lifecycle side effects. Shared by the per-process ``os-status``
        action and the compute_node-level ``os-status-batch`` endpoint —
        both surface the exact same wire shape per-process.
        """
        shell = await self.shell() if self.shell_id else None

        pty_alive = False
        worker_is_alive = False
        has_attachable = False
        pty_pid: int | None = None
        worker_pid: int | None = None
        worker_name: str | None = None
        shell_status: str | None = None

        if shell is not None:
            shell_status = shell.status
            worker_pid = shell.worker_pid
            worker_name = shell.worker_name
            try:
                has_attachable = await shell.has_attachable_pty()
            except Exception as exc:
                logger.warning("os_status: has_attachable_pty failed for %s: %s", self.id, exc)
                has_attachable = False
            try:
                pty_alive = bool(shell.is_alive)
            except Exception:
                pty_alive = False
            try:
                worker_is_alive = await shell.worker_alive()
            except RuntimeError:
                # ``worker_alive`` raises when the PTY exists but its session
                # is dead — for a status read we treat that as "not alive".
                worker_is_alive = False
            except Exception as exc:
                logger.warning("os_status: worker_alive failed for %s: %s", self.id, exc)
                worker_is_alive = False
            if shell.compute_node_id:
                try:
                    cn = shell.compute_node
                    pty_pid_val = cn.compute_provider.get_pty_shell_pid(cn.node_provider_id, shell.id)
                    pty_pid = int(pty_pid_val) if pty_pid_val is not None else None
                except Exception:
                    pty_pid = None

        ready = has_attachable and worker_is_alive

        if ready:
            reason = None
        elif not self.shell_id:
            reason = "no shell linked to process"
        elif shell is None:
            reason = f"shell {self.shell_id} not found"
        elif not has_attachable:
            reason = "pty session not attachable"
        elif not worker_is_alive:
            reason = "worker pid not alive or cmdline mismatch"
        else:
            reason = None

        return {
            "process_id": self.id,
            "process_status": self.status,
            "shell_id": self.shell_id,
            "shell_status": shell_status,
            "session_id": self.session_id,
            "pty_pid": pty_pid,
            "worker_pid": worker_pid,
            "worker_name": worker_name,
            "pty_alive": pty_alive,
            "worker_alive": worker_is_alive,
            "has_attachable_pty": has_attachable,
            "ready": ready,
            "reason": reason,
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }

    @action.get(action_name="os-status")
    async def os_status(self) -> ApiSuccessResponse:
        """OS-level status snapshot for this AgenticProcess.

        Single source of truth for "is this thing alive?". Combines:
          - Persisted entity status (process + linked shell records).
          - In-memory PTY-session liveness on the bound compute node.
          - Real PID liveness check on the worker (psutil + cmdline match).

        ``ready`` is the headline: True iff the PTY session is alive AND the
        worker PID matches the recorded ``--session-id``/``--resume`` value.
        It's the answer the frontend ``AgenticProcess.isAlive()`` returns.

        Read-only with respect to lifecycle. ``has_attachable_pty`` /
        ``worker_alive`` may opportunistically rebind a stale compute-node
        link (self-healing), but never spawns or kills anything.

        For multi-process callers (the SDK's auto-recovery sweep) prefer the
        compute_node-level ``os-status-batch`` action — one request, same
        per-process payload, gathered concurrently server-side.
        """
        if self.hub_route:
            # No PTY, no PID, no shell on this machine. ``ready`` keys on the
            # projected lifecycle so the SDK's relaunch loop leaves the row alone.
            alive = self.status == ss.STARTING or ss.worker_up(self.status)
            return ApiSuccessResponse(
                data={
                    "process_id": self.id,
                    "process_status": self.status,
                    "shell_id": None,
                    "shell_status": None,
                    "session_id": self.session_id,
                    "pty_pid": None,
                    "worker_pid": None,
                    "worker_name": None,
                    "pty_alive": False,
                    "worker_alive": alive,
                    "ready": alive,
                    "remote": True,
                }
            )
        return ApiSuccessResponse(data=await self._collect_os_status_payload())

    @action.post(action_name="close")
    async def _http_close(self) -> ApiSuccessResponse | ApiFailResponse:
        """HTTP: Permanent teardown — kill worker + delete shell entity.

        Keeps ``shell_id`` on the AgenticProcess as the reserved tab identity.

        Delegates to close(), then returns an ApiResponse for the HTTP layer.
        """
        if self.hub_route:
            return self._remote_refusal("close")
        if not await self.close():
            return ApiFailResponse(message="Process already terminated or close failed")

        return ApiSuccessResponse(
            data={
                "id": self.id,
                "status": self.status,
                "terminated": True,
            }
        )

    # ── Project ───────────────────────────────────────────────────────────────

    async def get_project(self) -> None:
        """Resolve project_id and workdir from DB ancestry."""
        from flow_sdk.builtin.project import Project
        from flow_sdk.plugins.package import folders_only  # noqa: PLC0415

        if not self.project_id:
            if self.context_data.get("project_id"):
                self._bind_project_id(self.context_data["project_id"])
            else:
                ancestor = await Project.get_ancestor(self.typeid)
                if ancestor:
                    self._bind_project_id(ancestor.id)

        # Before the @local catch-all, derive the project from this process's
        # own workdir (received/recovered processes have a cwd but no DB
        # ancestry). Reuses the same cwd→Project primitive as the indexer stamp
        # and recover_project_action, so a worker binds the real project that
        # owns its directory instead of falling through to @local.
        if not self.project_id and self.workdir:
            project = await Project.recover_by_path(self.workdir, mint_in_temp=False)
            if project:
                self._bind_project_id(project.id)

        # Fall back to @local project when no ancestor project is found
        if not self.project_id:
            local_project = await Project.get_by_uname("local")
            if not local_project:
                raise RuntimeError("No project found for agentic process and no @local project available")
            self._bind_project_id(local_project.id)

        # Single fetch of the owning project: derive workdir (when unset) and
        # cache its context folders (``include_dirs``) so the sync
        # ``resolved_add_dirs`` can fold them into the worker's --add-dir set
        # without an async fetch. Refreshed every call, so later edits to
        # ``project.include_dirs`` take effect on the next launch.
        context_dirs: list[str] = []
        locale = None
        if self.project_id:
            project = await Project.get_by_id(self.project_id)
            if project:
                if not self.workdir and project.fs_storage_mount_path:
                    self.workdir = str(project.fs_storage_mount_path)
                # A plugin it uses is loaded as one (``plugins.session``), not as a folder of files.
                context_dirs = list(getattr(project, "include_dirs", []) or [])
                context_dirs = await asyncio.to_thread(folders_only, context_dirs) if context_dirs else []
                locale = getattr(project, "locale", None)
        object.__setattr__(self, "_project_context_dirs", context_dirs)
        # Same fetch, same lifetime: the LANGUAGE system-prompt layer reads it
        # (``resolve_worker_language``) instead of fetching the project again.
        object.__setattr__(self, "_project_locale", locale)

    @action.get(action_name="input-dir")
    async def get_input_dir(self):
        """The process's one input folder (``<record>/execution/input``), created if needed — where pasted
        files and ``run(input=…)`` land, and what ``resolved_add_dirs`` mounts."""
        from flow_sdk.builtin.agentic_process.process_io import input_dir as _input_dir  # noqa: PLC0415

        input_dir = _input_dir(self)
        input_dir.mkdir(parents=True, exist_ok=True)

        shell = await self.shell()
        compute_node_id = await shell.resolve_compute_node_typeid_str() if shell else "compute_node-@local"

        return ApiSuccessResponse(
            data={
                "abs_path": str(input_dir),
                "compute_node_id": compute_node_id,
            }
        )

    # ── Internals ─────────────────────────────────────────────────────────────

    def _is_exist_resume_session(self, session_id: str | None) -> bool:
        """Worker-aware resumable-session check.

        Each vendor keeps its own transcript store, so the existence probe must
        match the worker — using claude's probe for a codex process is why a
        recovered codex used to relaunch fresh and lose its conversation. The
        per-vendor lookup lives on the driver (``has_resumable_session``) so
        this stays a single call with no ``if worker_type ==`` ladder.
        """
        if not session_id:
            return False
        try:
            return self.driver.has_resumable_session(self)
        except Exception:
            return False

    def _is_exist_claude_resume_session(self, session_id: str | None) -> bool:
        """Check if there's a resumable Claude session for this agentic process."""
        return self._discover_claude_record_session(session_id) is not None

    def _discover_claude_record_session(self, session_id: str | None) -> "FSRecord | None":
        """Discover the Claude session Record associated with this agentic process's session_id."""
        if not session_id:
            return None
        return get_claude_session(session_id)

    # Bursty turn writes ~10-50 entries in 1s; cap at 1000 so a pathological
    # writer can't grow the buffer without bound.
    _DEBOUNCE_BUFFER_CAP = 1000
    # Coalesce a burst of JSONL writes into one flush so the FE gets at most
    # one entity-update broadcast per second per AP.
    _DEBOUNCE_SECONDS = 1.0

    async def on_transcript_change(self, jsonl_path: "Path", entries: list) -> None:
        """TranscriptStreamer subscriber entry-point on this AP.

        Buffers entries and arms a 1-second debounce timer; the streamer fires
        at filesystem speed but the FE only sees one broadcast per quiescent
        window per AP. The flush (:meth:`_flush_transcript_change`) handles
        plan detection, status transition detection, and notify_updated.

        ``jsonl_path`` is informational only — the canonical path is resolved
        by :meth:`_discover_status_from_transcript` via the driver, which also
        carries the headless ``_turn_in_flight`` short-circuit and visible-PTY
        liveness reconciliation that ``driver.tail_status`` alone misses.
        """
        key = str(self.id)
        pending = _PENDING_ENTRIES.setdefault(key, [])
        pending.extend(entries)
        if len(pending) > self._DEBOUNCE_BUFFER_CAP:
            overflow = len(pending) - self._DEBOUNCE_BUFFER_CAP
            del pending[:overflow]
            logger.warning(
                "AgenticProcess %s: on_transcript_change buffer overflow (dropped %d entries)",
                self.id,
                overflow,
            )

        # Keyed by process id, NOT by instance: the next event lands on a
        # different object, and an instance-held task always read back None —
        # so every event armed its own timer and coalescing never happened.
        task = _DEBOUNCE_TASKS.get(key)
        if task is None or task.done():
            _DEBOUNCE_TASKS[key] = asyncio.create_task(
                self._flush_transcript_change(),
                name=f"ap-flush-{key[:8]}",
            )
        await self._broadcast_pty_turn_start()

    async def _announce_turn_that_ran_unseen(self, entries: list, current: "WorkerStatus | None") -> None:
        """A terminal turn that started AND ended since the last look: broadcast its start now.

        The session file can arrive seconds late and all at once (measured ~13s on macOS), so the
        leading edge in :meth:`_broadcast_pty_turn_start` already reads a finished tail and sends
        nothing. On a session resting after an earlier turn the end then moves nothing either
        (``ready.done`` -> ``ready.done``), and a client waiting for this turn waits forever.
        The end of background work starts such a turn too, and it is a short one.
        """
        from flow_sdk.transcript_analyzer.entry import EntryKind  # noqa: PLC0415

        key = str(self.id)
        last_look = _LAST_TRANSCRIPT_LOOK.get(key, _SERVER_STARTED_AT)
        _LAST_TRANSCRIPT_LOOK[key] = datetime.now(timezone.utc)
        if not self.pty_mode or ss.is_working(self.status):
            return

        def prompted_since_last_look(entry: Any) -> bool:
            if entry.kind is not EntryKind.USER_MESSAGE or (entry.is_meta and not wakes_the_agent(entry.text)):
                return False
            try:
                return datetime.fromisoformat(str(entry.timestamp)) > last_look
            except ValueError:
                return False

        # The entry scan first: most flushes carry no prompt, and the busy check reads far more.
        if not any(prompted_since_last_look(entry) for entry in entries) or is_turn_busy(self, current):
            return
        await self._broadcast_turn_started(current)

    async def _broadcast_turn_started(self, current: "WorkerStatus | None") -> None:
        """Move to working and tell every client, recording that the start edge is out."""
        await self.transition(StatusEvent.TURN_STARTED, notify=False)
        self._last_broadcast_key = _BroadcastKey(self.status, True, str(current) if current is not None else None)
        await self.notify_updated()

    async def _broadcast_pty_turn_start(self) -> None:
        """Leading edge of a PTY turn: broadcast ``busy=True`` now, not after the debounce.

        A PTY turn's busy edges come from the flush alone, and the flush only
        reads the tail once the window closes. A turn that starts AND ends inside
        one window therefore never broadcast ``busy=True``: every client kept
        ``busy=false`` while the server's ``is_turn_busy`` said true. A
        ``switch-mode`` sent in that gap is 409'd, and the client's reconcile —
        which retries on the busy→idle edge — never saw an edge to retry on, so
        the session stayed on the PTY (vibe_return_from_terminal_reconcile,
        chat_terminal_switch_stress). Broadcasting the start edge here gives
        every turn both edges, in order, on the same socket.

        Only the idle→busy edge, and only while the last broadcast said idle:
        once the key reads busy this returns before touching the transcript, so
        a turn costs one tail read per event until its start is out. The end
        edge stays with the flush.
        """
        if not self.pty_mode or not ss.worker_up(self.status):
            return
        previous = self._last_broadcast_key
        if previous is not None and previous.busy:
            return
        current = self.fetch_worker_status()
        if not is_turn_busy(self, current):
            return
        await self._broadcast_turn_started(current)

    async def _apply_transcript_names(self, durable: "AgenticProcess", entries: list) -> None:
        from .naming.runtime import apply_transcript_names

        try:
            await apply_transcript_names(durable, entries)
        except Exception:
            logger.debug("AgenticProcess %s: transcript naming failed", self.id, exc_info=True)

    async def _process_transcript_entries(self, entries: list) -> None:
        """Per-flush entry side effects: live reindex + plan/file events.

        Extracted from :meth:`_flush_transcript_change` so unit tests can drive
        the loop without manipulating the AP's lifecycle ``status`` field.
        Every FileWriteEntry/FileEditEntry path is deduplicated and scheduled
        for reindex immediately at this transcript flush. FileEditEntry maps to
        ``file.write`` (semantically: contents changed). ``file.write`` is
        emitted for every file type so open raw/binary-backed viewers can
        invalidate immediately; markdown cross-links, ``file.read``, and docs
        tracking remain markdown-only.
        """
        from flow_sdk.core.entity.cross_link import cross_link_entities
        from flow_sdk.transcript_analyzer.entries.exit_plan_mode import ExitPlanModeEntry
        from flow_sdk.transcript_analyzer.entries.file_edit import FileEditEntry
        from flow_sdk.transcript_analyzer.entries.file_read import FileReadEntry
        from flow_sdk.transcript_analyzer.entries.file_write import FileWriteEntry

        # Dedup cross-link calls per (path) within one flush — Claude/Codex
        # often write+read the same .md file multiple times in a turn, and the
        # helper hits the DB once per call (5 markdown-subclass lookups each).
        cross_linked: set[str] = set()
        touched: list[str] = []
        touched_set: set[str] = set()
        plan_announced: str | None = None  # resolved once per flush, on the first write
        for entry in entries:
            if isinstance(entry, ExitPlanModeEntry):
                # The tool_use input carries only the ``plan`` prose — the path
                # lives on the earlier ``plan_mode`` attachment. Resolve through
                # the same helper the pull path uses so a live plan and a reloaded
                # one agree on where the plan is.
                plan_file_path = entry.plan_file_path or self.plan_path_from_attachments(self._current_transcript())
                if not plan_file_path:
                    continue
                # Order matters: cross-link save first so the entity-update
                # WS broadcast precedes plan.create. Consumers reading
                # AP.private_context_entities on the event see the link.
                await self.on_plan_created(entry, plan_file_path=plan_file_path)
                await self.emit_entity_event(
                    "plan.create",
                    {"plan_file_path": plan_file_path, "session_id": self.session_id},
                )
                continue

            if isinstance(entry, (FileWriteEntry, FileEditEntry)):
                path = getattr(entry, "path", None)
                if path and path not in touched_set:
                    touched_set.add(path)
                    touched.append(path)
                # Writing the plan file the ``plan_mode`` attachment announced IS the plan.
                # Claude Code 2.1.x defers ``ExitPlanMode`` and persists its tool_use only
                # once the person answers the approval prompt, so waiting for it left
                # ``plan_path`` unset — and the Open-Plan chip hidden — for exactly the
                # stretch the plan sits awaiting approval.
                if path and path != self.plan_path:
                    if plan_announced is None:
                        plan_announced = self.plan_path_from_attachments(self._current_transcript())
                    if path == plan_announced:
                        await self.on_plan_created(entry, plan_file_path=path)
                        await self.emit_entity_event(
                            "plan.create",
                            {"plan_file_path": path, "session_id": self.session_id},
                        )

            if isinstance(entry, (FileReadEntry, FileWriteEntry, FileEditEntry)):
                path = getattr(entry, "path", None)
                if not path:
                    continue
                is_markdown = path.endswith(".md")
                if isinstance(entry, FileReadEntry) and not is_markdown:
                    continue
                # Cross-link save before the file.{op} broadcast — WS messages
                # are delivered in send order, so a consumer subscribed to both
                # sees the cross-link applied before acting on file.{op}.
                if is_markdown and path not in cross_linked:
                    md = await Entity.get_by_asset_ref(path)
                    if md is not None:
                        await cross_link_entities(md, self, b_data={"path": path})
                    cross_linked.add(path)
                op = "read" if isinstance(entry, FileReadEntry) else "write"
                await self.emit_entity_event(
                    f"file.{op}",
                    {"path": path, "tool_name": getattr(entry, "tool_name", "")},
                )

                # Docs chip: a user-facing markdown write produces a
                # markdown.create (Write) / markdown.update (Edit) event and is
                # tracked on the persisted ``markdown_docs`` list (parallel to
                # ``plan_path`` + ``plan.create``). Plan files and agent-internal
                # docs are excluded so they don't double up with the Open-Plan chip.
                if is_markdown and isinstance(entry, (FileWriteEntry, FileEditEntry)) and self._is_user_doc(path):
                    change = "create" if isinstance(entry, FileWriteEntry) else "update"
                    await self._track_markdown_doc(path, change)

        # This helper is the existing per-debounce-flush seam, so scheduling
        # here refreshes indexed assets while a turn is still running. The
        # transcript-tail collector below remains the transport-wide turn-end
        # fallback (including headless turns that do not populate this buffer).
        self._schedule_reindex_paths(touched, "flush")

    def _schedule_reindex_paths(self, paths: "Iterable[str]", source: str, *, sweep_root: str | None = None) -> None:
        """Fire-and-forget one deduplicated reindex batch.

        Shared by live transcript flushes and the transport-wide turn-end
        fallback so reindex ownership does not split into parallel paths.
        ``sweep_root`` also reaps rows under it whose file is gone (see ``_reindex_touched``).
        """
        unique = list(dict.fromkeys(path for path in paths if path))
        if not unique and not sweep_root:
            return
        asyncio.create_task(
            self._reindex_touched(unique, sweep_root=sweep_root),
            name=f"ap-reindex-{source}-{self.id[:8]}",
        )

    def _schedule_turn_end_reindex(self, source: str) -> None:
        """Push-reindex the files this turn wrote/edited (fire-and-forget).

        Single seam called from every turn-end path — the PTY streamer flush,
        the driver headless tail (``end_headless_turn``), and the streaming
        ``_http_prompt`` turn. Sources the touched set from the watermarked
        transcript tail so it's transport-agnostic and each turn only reindexes
        its own new file-ops. Their entities re-parse + broadcast a
        ``data_op_msg`` (updated_date bump → frontend body re-read)."""
        from flow_sdk.core.status.refresh import turn_ended  # noqa: PLC0415

        turn_ended(str(self.id))  # a run that updated a CLI: the status record reads its version again
        try:
            touched = self._collect_touched_from_transcript_tail()
            # Only a shell command can delete a file the transcript does not name.
            sweep_root = self.workdir if _TAIL_RAN_SHELL.pop(str(self.id), False) else None
            self._schedule_reindex_paths(touched, f"turn-end-{source}", sweep_root=sweep_root)
        except Exception:
            logger.debug("AP %s: turn-end reindex schedule failed [%s]", self.id, source, exc_info=True)

    async def _reindex_touched(self, paths: list[str], *, sweep_root: str | None = None) -> None:
        """Force-reindex the turn's touched files (fire-and-forget, off the turn
        path). Each resolves to its owning entity, re-parses from disk, and
        broadcasts a ``data_op_msg`` so watching clients refresh.

        "Off the turn path" is not off the LOOP: ``reindex_paths`` walks its
        whole batch in one uninterrupted run of awaits, so a large batch shows
        up as a rolling stall in every live terminal while it drains. That was
        invisible until the line below — the trail had ``output_delayed`` on one
        side and nothing on the other, so the stalls could only be guessed at.
        """
        t0 = time.monotonic()
        # Bound before the try: `except Exception` does not catch CancelledError,
        # and the `finally` below formats `counts` on every exit.
        counts: object = "cancelled"
        try:
            from flow_sdk.fs_store.reindex import reindex_paths, sources_gone_under  # noqa: PLC0415

            gone = await sources_gone_under(sweep_root) if sweep_root else []
            # A session writes anywhere — scratch folders included — so only a placed file is minted.
            result = await reindex_paths(paths, gone, placed_only=True)
            counts = result.as_dict()["counts"]
            logger.debug(
                "AP %s write reindex: %s (in=%d)",
                self.id,
                counts,
                len(paths),
            )
        except Exception as exc:
            counts = f"failed:{type(exc).__name__}"
            logger.debug("AgenticProcess %s: reindex_touched failed", self.id, exc_info=True)
        finally:
            # One line for both outcomes — a second copy in the except arm drifts
            # the moment a field is added, and says nothing about the failure.
            toplog.log(
                "pty",
                "turn_end_reindex process=%s paths=%s counts=%s ms=%.0f",
                self.id,
                len(paths),
                counts,
                (time.monotonic() - t0) * 1000,
            )

    def _current_transcript(self) -> "AgentTranscriptFile | None":
        """This session's parsed transcript, reusing the streamer's if it has one.

        ``_load_transcript`` PARSES: constructing an ``AgentTranscriptFile``
        reads and folds the whole JSONL, and on an 80MB session that is ~1s on
        the event loop, stalling every live terminal at once. The streamer
        already owns that object for this file — built once off-loop by the
        registry and kept current with ``parse_delta`` — and the turn-end seam
        runs inside the dispatch of that very delta, so it is never staler
        than a re-read. Keyed by PATH, so what comes back is this process's
        own file by construction; no streamer (a restored process before its
        first delta) falls back to the parse. A streamer that went on after a
        restart holds only the last lines and landmarks; a reader of the whole
        conversation asks :meth:`_caught_up_transcript`.
        """
        if self.transcript_path is None:
            return None
        streamer = self._transcript_streamer()
        if streamer is not None:
            return streamer.transcript
        return self._load_transcript()

    def _transcript_streamer(self):
        """The streamer registered for this session's transcript file, if any."""
        path = self.transcript_path
        if path is None:
            return None
        from flow_sdk.transcript_streamer.registry import transcript_streamer_registry  # noqa: PLC0415

        return transcript_streamer_registry.get_streamer_by_path(path)

    async def _read_transcript(self, fn):
        """``fn(transcript)`` over this session's transcript; None when there is none.

        With a streamer the walk runs on its live copy through
        :meth:`TranscriptStreamer.read`, which excludes a concurrent
        ``parse_delta`` — that parse rewrites usage rows the copy already
        holds, so an unguarded walk can read totals mid-rewrite. Without one
        (a restored process before its first delta) the file is parsed off the
        event loop and walked here.
        """
        streamer = self._transcript_streamer()
        if streamer is not None:
            return await streamer.read(fn)
        transcript = await self._parsed_transcript()
        return fn(transcript) if transcript is not None else None

    async def _parsed_transcript(self, *, prompts_only: bool = False) -> "AgentTranscriptFile | None":
        """The file parsed off the loop from its first line. It belongs to whoever asked and is kept nowhere: it is
        several times the file's size. Whoever asks the same at the same time shares one parse."""
        return await _TRANSCRIPT_READS.get(
            f"{self.id}:{prompts_only}", lambda: asyncio.to_thread(self._load_transcript, prompts_only=prompts_only)
        )

    async def _caught_up_transcript(self, *, whole: bool = True) -> "AgentTranscriptFile | None":
        """The conversation, first catching the streamer up to the file on disk. Without ``whole``,
        ``_current_transcript``: enough for a reader of its last lines or its last plan."""
        streamer = await self._caught_up_streamer()
        if streamer is not None and not (whole and streamer.transcript.before.offset):
            return streamer.transcript
        # Taken up at a checkpoint, or no streamer (a restored session before its first delta).
        return await self._parsed_transcript()

    async def _caught_up_prompts(self) -> "list[UserMessageEntry]":
        """Every prompt of the conversation, as the file stands; never by keeping the whole of it."""
        streamer = await self._caught_up_streamer()
        if streamer is not None:
            return await streamer.prompts()
        transcript = await self._parsed_transcript(prompts_only=True)
        return transcript.prompts if transcript is not None else []

    async def _caught_up_streamer(self) -> "TranscriptStreamer | None":
        """This session's streamer, first caught up to the file on disk.

        The streamer's copy only advances when the file watcher reports a change. A
        codex PTY rollout was seen whose streamer stopped at the header (2 entries)
        while the file held both finished turns, so ``transcript/full`` answered with
        no user messages at all. A pull read that finds the copy behind the file's
        size drives the registry's own incremental ``notify_change`` (new bytes only,
        dispatched to subscribers as usual) instead of answering from the stale copy.
        """
        path = self.transcript_path
        streamer = self._transcript_streamer()
        if streamer is not None:
            try:
                behind = streamer.transcript._byte_offset < Path(path).stat().st_size
            except (OSError, AttributeError):
                behind = False
            if behind:
                from flow_sdk.transcript_streamer.registry import transcript_streamer_registry  # noqa: PLC0415

                await transcript_streamer_registry.notify_change(Path(path))
        return streamer

    def _collect_touched_from_transcript_tail(self) -> list[str]:
        """Files this turn wrote/edited, read from the transcript tail.

        The headless turn-end seam (``end_headless_turn``) has no streamer
        ``_pending_entries`` to drain — the stream-json turn ingests via stdout,
        not the JSONL the TranscriptStreamer tails. So derive the touched set
        directly from the on-disk transcript, watermarked by entry count so each
        turn only reindexes its OWN new file-ops (not every file the session
        ever touched)."""
        t0 = time.monotonic()
        # Split the clock at each stage. One combined ``ms`` cannot say whether
        # the cost is the JSONL parse (``_current_transcript`` — ~0 when the
        # streamer's copy is reused) or the file-op scan over the tail, and
        # those have opposite fixes, so a reader of one number has to
        # re-measure before they can act.
        tf = self._current_transcript()
        parse_ms = (time.monotonic() - t0) * 1000
        if tf is None:
            return []
        try:
            entries = list(tf.entries)
        except Exception:
            return []
        # Counted from the session's first entry, which a resumed transcript does not hold.
        wm = _REINDEX_WATERMARKS.get(str(self.id), 0)
        _REINDEX_WATERMARKS[str(self.id)] = tf.before.entries + len(entries)
        # The slice clamps to [] when wm > len (a truncated/rotated transcript)
        # — safer than re-scanning all, which would re-reindex the whole history.
        t_scan = time.monotonic()
        tail = entries[max(wm - tf.before.entries, 0) :]
        touched = list(_iter_touched_paths(tail))
        # Read by the turn-end caller: a shell command may have removed files no entry names.
        _TAIL_RAN_SHELL[str(self.id)] = _ran_shell_command(tail)
        scan_ms = (time.monotonic() - t_scan) * 1000
        # Whole-transcript parse on the event loop at every turn end — a known
        # source of terminal-wide stalls. ``bytes`` is what the parse is linear
        # in, so a growing transcript is readable from the line itself.
        # `tf.path`, not `self.transcript` — that property re-resolves the
        # descriptor through the driver on every read (a filesystem search for
        # some drivers), which is the very cost `transcript_cache` exists to
        # avoid, and this line sits inside the stall it is measuring.
        total_ms = (time.monotonic() - t0) * 1000  # before the stat(): the line must not time itself
        if toplog.is_on("pty"):
            try:
                size = tf.path.stat().st_size
            except OSError:
                size = None
            toplog.log(
                "pty",
                "turn_end_transcript_parse process=%s entries=%s bytes=%s read=%s watermark=%s touched=%s "
                "parse_ms=%.0f scan_ms=%.0f ms=%.0f",
                self.id,
                len(entries),
                size,
                getattr(tf, "_byte_offset", None),
                wm,
                len(touched),
                parse_ms,
                scan_ms,
                total_ms,
            )
        return touched

    @property
    def _last_broadcast_key(self) -> _BroadcastKey | None:
        """Last (status, busy, worker_status) triple broadcast for this process.

        Backed by the module-level :data:`_LAST_BROADCAST_KEYS` rather than by
        ``self``: the transcript watcher hydrates a FRESH AgenticProcess for
        every streamer event, so an instance attribute dies with that event and
        always reads back as None. The property keeps the ordinary
        attribute-shaped call sites while the value lives as long as the
        process does.
        """
        return _LAST_BROADCAST_KEYS.get(str(self.id))

    @_last_broadcast_key.setter
    def _last_broadcast_key(self, key: "_BroadcastKey | tuple | None") -> None:
        if key is None:
            # Drop the row rather than storing a None, so a reader can't tell
            # "never broadcast" from "broadcast a None" — there is no such key.
            _LAST_BROADCAST_KEYS.pop(str(self.id), None)
        else:
            # Normalize on the way in — the setter is the ONLY writer, so a
            # plain triple (what the tests assign) still reads back with named
            # axes. Wrong arity raises here rather than surfacing as a silent
            # mis-index at the read.
            _LAST_BROADCAST_KEYS[str(self.id)] = _BroadcastKey(*key)

    def _forget_broadcast_on_transport_change(self) -> None:
        """Drop the flush's dedup key when the transport flips.

        The key records only what the FLUSH broadcast; a headless turn's end
        edge goes out on the prompt path, so the key can still read the old
        turn's ``busy=True``. A PTY turn's busy edges come from the flush alone,
        so that stale key deduped the first PTY turn and the UI never saw it
        start. A new transport starts a new broadcast history.

        Pops the row rather than assigning through the setter: ``_perform_open``
        calls this, and a ``self.x =`` there reads as launch output to the
        copy-back guard (``test_launch_output_fields``).
        """
        _LAST_BROADCAST_KEYS.pop(str(self.id), None)

    async def _flush_transcript_change(self) -> None:
        """Run after the debounce window on this AP's transcript.

        Drains the buffer, processes plan detection (per-entry), re-derives
        worker_status via :meth:`_discover_status_from_transcript` (the same
        wrapper the serializer + get_status use, so the broadcast can never
        disagree with what consumers compute on demand), and broadcasts only
        on a status transition. Migrates the API_TIMEOUT → ``_on_timeout``
        invocation from the deleted ``_poll_for_completion``.

        The in-memory object may be stale after the sleep: lifecycle mutations
        hydrate their own AP instance while this callback retains the PTY-era
        snapshot. Re-read the durable row at both sides of the flush and never
        broadcast stale ``self`` across a transport/lifecycle transition.
        """
        try:
            await asyncio.sleep(self._DEBOUNCE_SECONDS)

            key = str(self.id)
            durable = await AgenticProcess.get_by_id(key)
            entries = list(_PENDING_ENTRIES.get(key, []))
            # A name belongs to the durable row, so it moves in any lifecycle
            # state (starting, or after the worker exited); only entry
            # processing below is gated on RUNNING.
            if durable is not None:
                await self._apply_transcript_names(durable, entries)
            if durable is None or not ss.worker_up(durable.status) or durable.pty_mode != self.pty_mode:
                # Deliberately WITHOUT draining: entries buffered before the
                # process reached RUNNING stay queued for the next flush. They
                # used to die here with the instance that held them.
                # A process that is gone or terminal has no next flush: release
                # it, or a late change to its file (the watcher delivering the
                # worker's last lines after the exit, the startup catch-up walk)
                # buffers entries nothing will ever drain.
                if durable is None or durable.status == ss.CLOSED or ss.is_session_error(durable.status):
                    _release_process_transcript_state(self)
                return

            # Consume exactly what was read. Anything that arrived during the
            # awaits above stays buffered rather than being dropped by a blanket
            # reset — the buffer now outlives this instance, so a lost update
            # here would be a real loss.
            buffered = _PENDING_ENTRIES.get(key)
            if buffered is not None:
                del buffered[: len(entries)]
            # What a hook reported during the wait (the work still running) is on the row, not on this copy.
            self.context_data = durable.context_data
            await self._process_transcript_entries(entries)

            # Raw worker status ("what we found") — same helper the serializer
            # and get_status use, so the broadcast can never disagree with what
            # consumers compute on demand.
            current = self.fetch_worker_status()
            await self._announce_turn_that_ran_unseen(entries, current)
            # The busy boolean (turn-in-flight) — the axis the frontend gates on.
            # The broadcast key is the TRIPLE (status, busy, worker_status): a
            # busy⇄idle flip must broadcast even when the raw worker_status is
            # unchanged (the prompt lock is acquired/released before the JSONL tail
            # moves — this is what lets a HEADLESS turn broadcast its start/end
            # edges), and a raw worker move (thinking→tool_call) must broadcast even
            # while busy stays true so the mid-turn indicator advances. ``status``
            # is in the key too so a lifecycle flip (running→stopped) still fires.
            # The worker's state moves the saved status here, and only here for a terminal turn.
            await self.follow_worker(current)
            current_busy = ss.is_working(self.status)
            worker_key = str(current) if current is not None else None
            key = _BroadcastKey(self.status, current_busy, worker_key)
            # Process-scoped (see the property), so it survives the per-event
            # rehydration and the busy->idle edge below can actually fire.
            previous = getattr(self, "_last_broadcast_key", None)
            prev_busy = previous.busy if previous else None

            # Generic agent-progress projection. Runs every flush (counters move
            # without a status transition), so it precedes the transition
            # early-return below. Change-gated internally.
            await self._emit_status_report(current, current_busy)

            if key == previous:
                return
            self._last_broadcast_key = key

            if current == WorkerStatus.API_TIMEOUT:
                logger.warning(
                    "AgenticProcess %s: agent is taking a long time to respond — "
                    "no LLM response since the last prompt; the Anthropic API may "
                    "be slow or unresponsive",
                    self.id,
                )
                try:
                    await self._on_timeout()
                except Exception:
                    logger.debug(
                        "AgenticProcess %s: _on_timeout failed",
                        self.id,
                        exc_info=True,
                    )

            # A switch/stop can complete while entry processing and status
            # derivation are in flight. Broadcast the latest durable object,
            # never this callback's full stale PTY snapshot (which would undo a
            # successful CLI switch for every watcher).
            durable = await AgenticProcess.get_by_id(str(self.id))
            if durable is None or durable.status != self.status or durable.pty_mode != self.pty_mode:
                return
            await durable.notify_updated()

            # Drain the prompt queue on the turn-end edge (busy→not-busy). Single
            # AP-level seam for both PTY *and* headless turns (both write the
            # transcript that lands here), so no driver coupling.
            if not current_busy and prev_busy:
                # HISTORY (QA 2026-08-21): this edge USED to be dead.
                # `_last_broadcast_key` was a plain INSTANCE attribute and every
                # flush hydrates a fresh object, so `prev_busy` was always None
                # (instrumented at a real turn end:
                # `prev_busy=None current_busy=False edge_fires=False`). A headless
                # turn's writes were therefore never reindexed from this seam. The
                # key is process-scoped now, so THIS EDGE IS LIVE and fires once
                # per turn end.
                #
                # That revives `_schedule_turn_end_reindex` with it. The same QA
                # note recorded why the reindex was left alone: moving it to the
                # IDLE GATE took `whiteboard/create_persist` C2 from 4/4 green to
                # 0/4, because a reindex on every flush races the editor's own
                # board.json/WHITE_BOARD.md writes. Waking the EDGE is not that
                # change: it fires once per turn end, not once per flush, and the
                # whiteboard scenario was re-run against this seam live and stays
                # 4/4. The load, not the seam, was what broke it.
                #
                # The reindex watermark used to be per-instance transient for
                # the very same reason `prev_busy` was, so on this seam it
                # always read 0 and every firing reindexed the whole session
                # history. It is process-scoped now (`_REINDEX_WATERMARKS`).
                self._schedule_turn_end_reindex("flush")
                # Drain the prompt queue on this same turn-end edge. A prompt
                # enqueued mid-turn bails ``not_ready``, and that bail returns
                # before the ``chain`` reschedule, so nothing ever revisits it:
                # the queue strands until the user happens to act again. Headless
                # self-heals through ``end_headless_turn``'s "complete" drain;
                # this is the PTY equivalent.
                #
                # The edge needs an earlier flush to have recorded ``busy=True``,
                # which the enqueue case always has — the UI can only offer
                # "queue" once a broadcast told it the agent is working, and that
                # broadcast IS the flush that wrote the busy key. Re-firing is
                # harmless if some other path fires it too:
                # ``_schedule_queue_drain`` returns early when no queue file
                # exists, ``_maybe_drain_queue`` bails on an empty or disabled
                # queue, and it pop-persists the head before injecting, so a
                # repeat can never double-inject.
                self._schedule_queue_drain("ready")
            if not current_busy:
                # Default-name stamp on ANY idle flush, not the busy→idle edge
                # above: a process that has not yet run a turn still needs a
                # name, and the edge would never fire for it. Naming THIS
                # hydration also keeps ``_emit_status_report``'s whole-row save
                # above from clobbering a name stamped elsewhere. No-op once
                # named.
                try:
                    await self.stamp_default_name()
                except Exception:
                    logger.debug("AgenticProcess %s: default-name stamp failed", self.id, exc_info=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug(
                "AgenticProcess %s: _flush_transcript_change failed",
                self.id,
                exc_info=True,
            )

    @classmethod
    async def local_owners_of_session(cls, session_id: str) -> list["AgenticProcess"]:
        """Every local process stamped with ``session_id`` (shared/forked sessions can have several)."""
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter

        return await cls.local_rows(entities_filter=QueryFilter(match=ExpressionNode(session_id=session_id)))

    @classmethod
    async def get_by_session_id(cls, session_id: str) -> "AgenticProcess | None":
        """Resolve the AgenticProcess that owns ``session_id`` (None if unknown)."""
        if not session_id:
            return None
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter

        procs = await cls.get_all(entities_filter=QueryFilter(match=ExpressionNode(session_id=session_id)))
        return procs[0] if procs else None

    @staticmethod
    def _is_user_doc(path: str) -> bool:
        """True for a user-facing markdown doc the agent authored.

        Excludes plan files (owned by the Open-Plan chip) and agent-internal
        docs (``CLAUDE.md``/``AGENTS.md``, anything under ``~/.claude`` or
        ``~/.codex``) so the docs chip only surfaces docs meant for the user.
        """
        if not path or not path.endswith(".md"):
            return False
        from pathlib import Path as _Path

        from flow_sdk.instance_settings import get_instance_settings

        p = _Path(path)
        if p.name in ("CLAUDE.md", "AGENTS.md"):
            return False
        try:
            plans_dir = get_instance_settings().claude_plans_dir
            if plans_dir and plans_dir in p.parents:
                return False
        except Exception:
            pass
        home = _Path.home()
        for internal in (home / ".claude", home / ".codex"):
            if internal in p.parents:
                return False
        return True

    async def _track_markdown_doc(self, path: str, change: str) -> None:
        """Upsert ``path`` into ``markdown_docs`` (tail = latest) and broadcast.

        Re-writing an existing path moves it to the tail and upgrades its change
        to ``update``. Saves before the event so the entity-update WS precedes
        the ``markdown.{change}`` broadcast (same ordering as ``plan.create``).
        """
        from os.path import basename

        name = basename(path)
        docs = list(self.markdown_docs or [])
        existing = next((d for d in docs if d.get("path") == path), None)
        if existing is not None:
            docs.remove(existing)
            # A path seen before is an update even if this entry was a Write.
            change = "update"
        docs.append({"path": path, "name": name, "change": change})
        self.markdown_docs = docs
        try:
            await self.save()
        except Exception:
            logger.debug(
                "AgenticProcess %s: markdown_docs save failed",
                self.id,
                exc_info=True,
            )
        await self.emit_entity_event(
            f"markdown.{change}",
            {"path": path, "name": name, "session_id": self.session_id},
        )

    def _derive_focused_asset(self, transcript) -> "FocusedAsset | None":
        """Most-recent asset this process is pointing at, as a URL-ref pointer.

        Stateless reverse-scan of the parsed transcript — the same entries the
        plan/docs chips inspect, unified into one ``FocusedAsset``. Both a plan
        file and a user-authored doc are markdown files opened via the same
        ``forAssetEditor('markdown', path)`` navigation, so both map to
        ``asset_type='markdown', ref_type='vfs'``. Skill/webapp/typeid focus is
        a follow-up (needs name→typeid resolution; kept out of the hot path).
        """
        from flow_sdk.transcript_analyzer.counters import FocusedAsset
        from flow_sdk.transcript_analyzer.entries.exit_plan_mode import ExitPlanModeEntry
        from flow_sdk.transcript_analyzer.entries.file_edit import FileEditEntry
        from flow_sdk.transcript_analyzer.entries.file_write import FileWriteEntry

        for entry in reversed(transcript.entries):
            if isinstance(entry, ExitPlanModeEntry) and entry.plan_file_path:
                return FocusedAsset(
                    asset_type="markdown",
                    ref_type="vfs",
                    ref_value=entry.plan_file_path,
                )
            if isinstance(entry, (FileWriteEntry, FileEditEntry)):
                path = getattr(entry, "path", None)
                if path and self._is_user_doc(path):
                    return FocusedAsset(
                        asset_type="markdown",
                        ref_type="vfs",
                        ref_value=path,
                    )
        return None

    async def _emit_status_report(self, current, current_busy: bool) -> None:
        """Recompute the ProcessStatusReport and push it (change-gated).

        ``current_busy`` is the already-derived turn-in-flight boolean from the
        caller, so the report doesn't recompute ``is_turn_busy`` (and its lock
        probe) again.

        Runs on every debounce flush — counters change without a worker-status
        transition — so it sits BEFORE the transition early-return. The snapshot
        is persisted (restore-on-reload) and pushed live on the shared
        ``progress_report`` flow_data envelope, both only when it actually
        changed. Watcher-scoped via ``emit_flow_data`` (only clients watching
        this process), not the global scan-pill ``broadcast_progress``.

        The report is a walk over the transcript the streamer already holds
        (:meth:`_read_transcript`), never a parse of its own: the walk is
        milliseconds where a whole-file parse is linear in the session's size.
        """
        try:
            from flow_sdk.external_apis.llm.llm_drivers.flow_data import (
                FlowDataType as _FDT,
            )
            from flow_sdk.external_apis.llm.llm_drivers.flow_data import (
                FlowElementType as _FET,
            )
            from flow_sdk.transcript_analyzer.counters import (
                PROCESS_STATUS_KIND,
                ProcessStatusReport,
            )

            # What a resumed transcript no longer holds is in the last report.
            last_focus = (self.status_report or {}).get("focused_asset")
            report = await self._read_transcript(
                lambda transcript: ProcessStatusReport.from_transcript(
                    transcript,
                    worker_status=(current.value if current is not None else ""),
                    process_status=self.status,
                    busy=current_busy,
                    focused_asset=self._derive_focused_asset(transcript)
                    or (last_focus if transcript.before.entries else None),
                )
            )
            if report is None:
                return
            report_dict = report.model_dump()

            # A running process IS an activity: mirror this flush onto its Activity so one
            # footer chip covers agents and every other kind of long-running work. Done
            # BEFORE the change-gate below — an unchanged report still means the process is
            # alive, and the activity's freshness is what keeps it off `monitor.stale()`.
            sync_process_activity(
                self.id,
                label=self.name,
                worker_status=current,
                report=report_dict,
                # ``ref_value`` is the abs VFS path or TypeId — what the process actually has
                # in hand. ``FocusedAsset`` has no display name of its own.
                focused_asset=(report.focused_asset.ref_value if report.focused_asset else None),
            )

            if report_dict == self.status_report:
                return

            # Transcript debounce callbacks hold independently hydrated process
            # objects and can finish after another request closes + deletes the
            # process. Persist this projection as an update-only field patch;
            # the normal whole-entity save path is an intentional upsert and
            # would otherwise resurrect the stale RUNNING snapshot.
            durable = await AgenticProcess.get_by_id(str(self.id))
            if durable is None or _session_ended(durable.status):
                return
            persisted, updated = await self._db.update_existing_data_field(
                str(self.id),
                self.type,
                "status_report",
                report_dict,
            )
            if not updated or persisted is None:
                return
            self.status_report = report_dict

            # Close/delete can still win immediately after the atomic patch.
            # Suppress stale progress events once lifecycle ownership changed.
            durable = await AgenticProcess.get_by_id(str(self.id))
            if durable is None or _session_ended(durable.status):
                return
            # Unified-bus dual-publish AFTER the persist (a law-5 subscriber
            # fetching on receipt reads the post-write row).
            from flow_sdk.builtin.agentic_process.agent_on_tag import emit_agent_status

            emit_agent_status(self.id, current.value if current is not None else "", self.status, current_busy)
            await self.emit_flow_data(
                {
                    "attributes": {
                        "element-type": _FET.PROGRESS_REPORT,
                        "data-type": _FDT.OBJECT,
                        "kind": PROCESS_STATUS_KIND,
                    },
                    "flow_value": report_dict,
                }
            )
        except Exception:
            logger.debug(
                "AgenticProcess %s: _emit_status_report failed",
                self.id,
                exc_info=True,
            )

    async def on_plan_created(self, entry, plan_file_path: str | None = None) -> None:
        """T7: Connect a freshly-detected plan to this AgenticProcess.

        Resolves the plan entity (indexing it on demand if the indexer hasn't
        caught up), sets ``plan_path`` if stale, and mutually cross-links the
        plan and this process via ``private_context_entities``. Shares the plan
        resolver with PlanHandler (indexer).

        ``plan_file_path`` overrides ``entry.plan_file_path`` for callers that
        already resolved it. An ``ExitPlanMode`` tool_use carries no
        ``planFilePath``, so the live path resolves it from the ``plan_mode``
        attachment first — see :meth:`plan_path_from_attachments`.
        """
        from flow_sdk.core.entity.cross_link import cross_link_entities
        from flow_sdk.fs_store.transcript_indexer.handlers.plan_handler import resolve_plan

        path_str = str(plan_file_path or entry.plan_file_path)
        plan = await resolve_plan(path_str)
        if plan is None:
            return
        if self.plan_path != path_str:
            self.plan_path = path_str
            await self.save()
        await cross_link_entities(plan, self, b_data={"path": path_str})

    async def _fork_source_transcript_path(self) -> Path | None:
        """The transcript a fork branched off, while the fork has none of its own.

        A fork writes its own JSONL only on its first turn; until then everything
        it holds is its source session's transcript.
        """
        fork_source = (self.cli_config or {}).get("fork_session_id")
        if not fork_source or not self.driver.pins_resume_cwd:
            return None
        source_id = await self._find_resumable_session(fork_source)
        record = get_claude_session(source_id) if source_id else None
        return Path(record.jsonl_path) if record and record.jsonl_path else None

    async def _find_resumable_session(self, session_id: str) -> str | None:
        """Walk up the fork chain to find a session ID with a transcript on disk."""
        candidate: str | None = session_id
        seen: set[str] = set()
        while candidate and candidate not in seen:
            seen.add(candidate)
            if get_claude_session(candidate) is not None:
                return candidate
            parent = await AgenticProcess.get_by_session_id(candidate)
            candidate = parent.context_data.get("resume_session_id") if parent else None
        return None

    async def _get_or_create_shell(self) -> "Shell":
        """Get existing shell by shell_id, or create a new one."""
        from flow_sdk.builtin.shell import Shell

        shell_id = self.shell_id
        if self.shell_id:
            shell = await Shell.get_by_id(self.shell_id)
            if shell:
                if not await shell.ensure_live_compute_node_binding():
                    raise RuntimeError(f"Compute node not found for linked shell {shell.id}")
                # Backfill the reverse link for shells created before the field
                # existed (or by a restart path that didn't set it).
                if shell.agentic_process_id != self.id:
                    shell.agentic_process_id = self.id
                    await shell.save()
                return shell

        # The AP owns its tab_order (base Entity): claim a slot once, then
        # every replacement shell inherits it — the tab stays put across
        # transport swaps with no carry-over state. Legacy rows that predate
        # AP ownership may still hold a slot in context_data; adopt it once.
        if not self.tab_order:
            legacy_prev = (self.context_data or {}).get("_prev_tab_order")
            self.tab_order = legacy_prev if legacy_prev else await Shell.next_tab_order()
        if isinstance(self.context_data, dict) and "_prev_tab_order" in self.context_data:
            self.context_data = {k: v for k, v in self.context_data.items() if k != "_prev_tab_order"}
        tab_order = self.tab_order

        is_resume = self._is_exist_claude_resume_session(self.session_id) if self.session_id else False
        # Fork is Claude-only; ``fork_session_id`` is a base attr (None elsewhere).
        cli_opts_local = getattr(self, "cli_options", None)
        is_fork = bool(cli_opts_local and cli_opts_local.fork_session_id)
        session_label = "fork" if is_fork else "resume" if is_resume else "new"
        worker_label = self.driver.name.capitalize() if self.driver else "Claude"
        session_name = f"{worker_label} - {self.session_id[:8]} ({session_label})" if self.session_id else worker_label

        workdir = self.workdir
        if not workdir:
            raise NotADirectoryError(f"AgenticProcess {self.id} has no workdir after project resolution")
        cn = await self._get_local_compute_node()
        if cn is None:
            raise RuntimeError(LOCAL_COMPUTE_NODE_MISSING_FAILURE)
        shell_kwargs = {
            "compute_node_id": str(cn.id),
            "compute_node_uname": getattr(cn, "uname", None),
            "name": session_name,
            "workdir": workdir,
            "tab_order": tab_order,
            "project_id": self.project_id,
            # Reverse of self.shell_id — the shell carries its owning process
            # so a bare-shell URL resolves the owner by get-by-id, no scan.
            # NB: named agentic_process_id (NOT process_id — that key is the OS
            # PID written by the PTY layer, pty_actions.py:394).
            "agentic_process_id": self.id,
        }
        if shell_id:
            shell_kwargs["id"] = shell_id
        shell = Shell(**shell_kwargs)
        await shell.save()
        return shell

    def _make_pty_exit_callback(self) -> Callable[[int | None], None]:
        """Return a thread-safe callback that updates process status when the PTY exits."""
        main_loop = asyncio.get_running_loop()
        agentic_process_id = self.id
        session_id = self.session_id
        # Closure-bound spawn clock: the callback is created immediately before
        # the worker is launched, so ``now - spawned_at`` at exit time is the
        # worker's lifetime. Kept in the closure (not the entity) so the
        # instant-exit classification can't race a concurrent save.
        spawned_at = time.monotonic()

        def _on_pty_exit(exit_code: int | None) -> None:
            worker_lifetime = time.monotonic() - spawned_at
            logger.info(
                "AgenticProcess %s: PTY exited with code %s after %.1fs",
                agentic_process_id,
                exit_code,
                worker_lifetime,
            )

            async def _update_state():
                try:
                    proc = await AgenticProcess.get_by_id(agentic_process_id)
                    # A failed start is told by the turn that asked for it, so that one is left alone.
                    if proc and proc.status != ss.STARTING and await _end_pty_prompt_turn(str(agentic_process_id)):
                        proc = await AgenticProcess.get_by_id(agentic_process_id)
                    if not proc:
                        return
                    if not proc.shell_id:
                        return  # close() already handled it
                    if proc.context_data.get("_shell_exit_pending"):
                        # exit() was called — shell entity stays alive. The callback
                        # may race the final exit() save, so make the terminal state
                        # explicit instead of re-saving a stale STOPPING row.
                        proc.context_data = {k: v for k, v in proc.context_data.items() if k != "_shell_exit_pending"}
                        proc.sidecar_shell_id = None
                        if proc.status == ss.CLOSING:
                            proc.apply_status(StatusEvent.WORKER_EXITED)
                        await proc.save()
                        _release_after_armed_flush(proc)
                        return
                    if turn_cut.app_closing():
                        # The app is quitting, or `flow instance restart-backend` marked its intent
                        # before reaping the backend process tree. A worker may
                        # translate TERM into a clean exit code, so the marker
                        # is the authoritative distinction from a real
                        # instant-exit failure. Leave the live state intact for
                        # the replacement backend's watched-session recovery.
                        logger.info(
                            "AgenticProcess %s: backend restart or shutdown; preserving %s for recovery",
                            agentic_process_id,
                            proc.status,
                        )
                        return
                    cause, just_cut = turn_cut.exit_cause(proc)
                    # Copilot and opencode answer a TERM with 0, the code of a typed quit: no key, no quit.
                    ended_outside = exit_code == 0 and cause != ss.CUT_BY_USER and (just_cut or ss.in_turn(proc.status))
                    if ended_outside or is_recoverable_worker_interruption(exit_code):
                        # The worker is gone, so is any turn it ran: end what it left behind (a tool
                        # outlives its killed parent) and write the turn down. A watched tab still
                        # respawns it; START_REQUESTED / WORKER_UP keep ``ready.interrupted``.
                        await worker_identity.end(proc)
                        await proc.transition(StatusEvent.TURN_INTERRUPTED, cause=cause, just_cut=just_cut)
                        logger.info(
                            "AgenticProcess %s: worker ended from outside (exit code %s); %s, left for recovery",
                            agentic_process_id,
                            exit_code,
                            proc.status,
                        )
                        return
                    proc.sidecar_shell_id = None
                    if (blocked := proc.launch_blocked()) and exit_code is not None and exit_code >= 0:
                        # Left from a launch prompt ("No, exit"): a respawn shows it again, so latch it.
                        proc.latch_launch_failure(
                            LaunchError.of(blocked, "Exited at a launch prompt"),
                            phase="blocked",
                            evidence=(proc.launch_failure or {}).get("evidence", ""),
                            facts=(proc.launch_failure or {}).get("facts"),
                        )
                        proc._clear_pending_input(launch=True)
                    elif exit_code is not None and exit_code < 0:
                        await _latch_crash(proc, f"Worker terminated by crash signal {-exit_code}.")
                        logger.warning(
                            "AgenticProcess %s: %s Auto-relaunch paused until user retry.",
                            agentic_process_id,
                            proc.start_failure,
                        )
                    elif proc.status == ss.STARTING or (
                        ss.worker_up(proc.status)
                        and worker_lifetime < INSTANT_EXIT_WINDOW_SECONDS
                        and not (
                            exit_code == 0 and (ss.is_working(proc.status) or ss.is_interrupted(proc.status))
                        )  # it took a turn: ``/exit``, not a failed start
                    ):
                        # Failed start — either the worker died before the spawn
                        # completed, or it exited within the instant-exit window.
                        # Latch ``start_failure`` so auto-recovery (the 5s os-status
                        # sweep and plain open() calls) stops relaunching it; only
                        # an explicit user retry clears the latch.
                        await _latch_crash(
                            proc, f"Worker exited {worker_lifetime:.1f}s after launch (exit code {exit_code})."
                        )
                        logger.warning(
                            "AgenticProcess %s: failed to start — %s Auto-relaunch paused until user retry.",
                            agentic_process_id,
                            proc.start_failure,
                        )
                    else:
                        proc.apply_status(StatusEvent.WORKER_EXITED)
                    # Record WHAT the worker exited with, not just that it did.
                    # This was `None` for every worker-driven process, so the
                    # only terminal signal was `status` — inferred from a
                    # busy→idle edge — and `runs.py:_badge` read
                    # `exit_code in (0, None)` as "done", making a worker that
                    # exited non-zero indistinguishable from a clean one.
                    proc.exit_code = exit_code
                    await proc.save()
                    # The row is terminal (STOPPED / FAILED) on every arm that
                    # reaches here; the restart and recoverable-signal arms
                    # returned above and keep their state for the respawn.
                    _release_after_armed_flush(proc)

                    if session_id:
                        asyncio.create_task(_index_session_on_close(session_id, display_name=proc.name))
                except Exception as exc:
                    logger.warning("AgenticProcess %s: on_exit update failed: %s", agentic_process_id, exc)

            asyncio.run_coroutine_threadsafe(_update_state(), main_loop)

        return _on_pty_exit


#: The saved status and the two flags written with it (``_project_status``).
_STATUS_FIELDS = ("status", "dismissed", "needs_you", "turn_cut", "remind_due", "reminder_at")
#: Sessions no person chats with: their results arrive elsewhere (a run, an analysis, a wizard).
#: Not CONVERSATION: a background one has no tab (``visible`` keeps it out); one opened from a message is.
#: ``ProcessKind`` is a str enum, so a stored plain value matches its member.
_NOT_A_PERSONS_SESSION = frozenset({ProcessKind.EXECUTION, ProcessKind.ANALYSIS, ProcessKind.WIZARD})


def _session_ended(status: str | None) -> bool:
    """Closed or down: progress about it would be stale. A turn moving the status is not an end."""
    return status in (ss.CLOSING, ss.CLOSED) or ss.is_session_error(status)


async def _latch_crash(proc: "AgenticProcess", detail: str) -> None:  # evidence: the end of its terminal output
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import strip_pty_controls
    from flow_sdk.builtin.shell import Shell

    try:  # evidence is best-effort: it must never lose the latch
        tail = strip_pty_controls((await (await Shell.get_by_id(proc.shell_id)).read())[-4096:])
    except Exception:  # noqa: BLE001
        tail = ""
    proc.latch_launch_failure(LaunchError.of("cli_crashed", detail), evidence=tail)


AgenticProcess.on_event("wizard.close")(AgenticProcess.on_wizard_close)


def _reminder_value(rule: Any) -> dict:
    """A reminder rule as the menu reads it."""
    prompt = next((a.prompt for a in rule.actions if a.prompt), "") or ""
    return {"trigger_id": rule.id, "at": rule.expr, "prompt": prompt}
