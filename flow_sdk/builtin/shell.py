"""Shell entity -- DB-backed metadata layer for PTY sessions.

Write-through cache to ShellRecord. Provides fast DB queries for
listing/filtering, relationship tracking (Shell -> ComputeNode), and
standard entity CRUD via the graph API.

The entity ``id`` (UUID) IS the session ID -- no separate field needed.
TypeId format: ``shell-<uuid>``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import shlex
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

import psutil

from flow_sdk._compat import StrEnum
from flow_sdk.api.api_types.api_field import APIField
from flow_sdk.core import action
from flow_sdk.core.entity.entity_model import Entity
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.fs_store.fs_record import FSRecord
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.stream_inbox._locks import keyed_loop_lock, new_registry
from flow_sdk.utils.serialization import now_epoch_ms

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
        AgentOptions,
        WorkerExecutionInfo,
    )
    from flow_sdk.builtin.faas.compute_node import ComputeNode
    from flow_sdk.builtin.faas.pty_session import Pty
    from flow_sdk.fs_store.type_id import TypeId
    from flow_sdk.schema.data_spec.returned_value_spec import CliResult

logger = logging.getLogger(__name__)


# Per-shell-id PTY-open lock. Serializes ``Shell.start_pty`` so a watchdog
# recovery tick and a concurrent client open (both entry points into start_pty)
# can't both slip past the "already alive?" check and each ``create_pty`` — which
# would leak a second OS PTY over the same shell. Mirrors ``_OPEN_LOCKS`` in
# agentic_process.py. Process-local (PTYs are process-local), so no cross-process
# coordination is needed. Weak-valued (``stream_inbox/_locks``): a shell's lock
# exists only while a ``start_pty`` holds or awaits it, so the registry does not
# keep one lock per shell ever opened.
_START_PTY_LOCKS = new_registry()


async def _next_unseen_pty_output(
    queue: asyncio.Queue,
    snapshot_max_seq: int,
) -> bytes | None:
    """Return the next chunk not already included in a disk snapshot."""
    while True:
        item = await queue.get()
        if item is None:
            return None
        seq, chunk = item
        if seq > snapshot_max_seq:
            return chunk


#: Commands waiting to be typed until their terminal shows its prompt (``Shell.run_command``) —
#: held here so a task is never collected mid-wait.
_TYPING: set[asyncio.Task] = set()


#: Most queued chunks one ``_OutputFeed.next`` joins, so a flooding terminal returns in bounded batches.
#: 32 is libuv's cap on reads per wakeup; at the PTY's 16 KiB reads that is about 512 KiB.
_MAX_CHUNKS_PER_NEXT = 32


class _OutputFeed:
    """A terminal's output from one moment on: what it had printed (this PTY generation) when the
    feed opened, then each new chunk as it is written — the live queue, never a re-read of the
    recorded stream (a whole-file parse, megabytes on a long session). ``Shell._output_feed``."""

    def __init__(self, initial: bytes, queue: asyncio.Queue, snapshot_max_seq: int) -> None:
        self.initial = initial
        self._queue = queue
        self._snapshot_max_seq = snapshot_max_seq
        self.closed = False
        self._ended = False

    async def next(self, timeout: float | None = None) -> bytes:
        """The next chunk(s) not already in ``initial``; ``b""`` after *timeout* or once the PTY closed.

        Coalesces any additional unseen chunks already queued so bursty PTY output is
        decoded and scanned once instead of once per read frame, up to ``_MAX_CHUNKS_PER_NEXT``;
        the rest stays queued for the next call. The PTY's last output is returned before ``closed`` is set.
        """
        if self._ended:
            self.closed = True
        if self.closed:
            return b""
        try:
            chunk = await asyncio.wait_for(_next_unseen_pty_output(self._queue, self._snapshot_max_seq), timeout)
        except asyncio.TimeoutError:
            return b""
        if chunk is None:
            self.closed = True
            return b""
        parts = [chunk]
        for _ in range(_MAX_CHUNKS_PER_NEXT - 1):
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item is None:
                self._ended = True  # the next call reports the close, so no reader drops this output
                break
            seq, more = item
            if seq > self._snapshot_max_seq and more:
                parts.append(more)
        return parts[0] if len(parts) == 1 else b"".join(parts)


class ShellStatus(StrEnum):
    IDLE = "idle"
    RUNNING = "running"
    CLOSING = "closing"
    CLOSED = "closed"
    ERROR = "error"


def get_shell_record(uid: str) -> FSRecord | None:
    """O(1) lookup of the shell FSRecord by id. Returns None if not found."""
    return FSRecord.load_or_none(BuiltinEntityType.SHELL.value, uid)


def shell_pty_stream_path(record_id: str, pty_pid: str | None):
    """Path to the .pty stream file for a shell session."""
    if pty_pid is None:
        raise ValueError("No pty_pid set")
    from flow_sdk.fs_store.record_paths import data_dir_for

    return data_dir_for(BuiltinEntityType.SHELL.value, record_id) / f"{pty_pid}.pty"


def close_shell_record(record: FSRecord) -> None:
    """Set status to CLOSED, delete the .pty stream file (and its replay checkpoint). Idempotent.

    The status write goes through the unified ``save_metadata_field`` path; the
    recording's deletion is resource-lifecycle (not metadata sync) and stays here.
    """
    if record.__dict__.get("status") == ShellStatus.CLOSED.value:
        return
    pty_pid = record.__dict__.get("pty_pid")
    if pty_pid is not None:
        from flow_sdk.compute.providers.desktop.pty_stream_file import PtyStreamFile

        try:
            PtyStreamFile(path=shell_pty_stream_path(record.id, pty_pid)).delete()
        except (OSError, ValueError):
            pass
    record.save_metadata_field("status", ShellStatus.CLOSED.value)


# PTY output is a paint stream, not a text file. To report a command's output
# we drop the escape sequences but KEEP the line structure — unlike
# ``strip_pty_controls`` (cli_worker_base_driver), which flattens everything
# because it only ever searches for single-line markers.
_PTY_OSC_RE = re.compile(rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_PTY_CSI_RE = re.compile(rb"\x1b\[[0-9;:?<>=!]*[ -/]*[@-~]")
_PTY_ESC_RE = re.compile(rb"\x1b[@-_=>]?")
_PTY_CTRL_RE = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # keeps \t \n \r


def _pgid(pid: int) -> int | None:
    try:
        return os.getpgid(pid)
    except (ProcessLookupError, PermissionError):
        return None


def _strip_pty_keep_lines(data: bytes) -> str:
    """Printable text of a PTY chunk, newlines intact."""
    for pattern in (_PTY_OSC_RE, _PTY_CSI_RE, _PTY_ESC_RE, _PTY_CTRL_RE):
        data = pattern.sub(b"", data)
    return data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")


async def _with_attached_project_secrets(
    project_id: str | None, extra_env: dict[str, str] | None, *, process_id: str | None = None
) -> dict[str, str] | None:
    """Merge declared credentials (user scope + the project's) under any
    explicit ``extra_env``.

    The environment is the owning process's (its Deployment's) when the terminal
    belongs to one, else this instance's default.

    Best-effort by design: a terminal must open even when a secret cannot be
    resolved, so every failure here is swallowed and the PTY spawns without it.
    """
    try:
        from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415
        from flow_sdk.builtin.credential_resolver import resolve_attached_secrets  # noqa: PLC0415
        from flow_sdk.builtin.project import Project  # noqa: PLC0415

        project = await Project.get_by_id(str(project_id)) if project_id else None
        process = await AgenticProcess.get_by_id(str(process_id)) if process_id else None
        resolved = await resolve_attached_secrets(project, process=process)
        if not resolved:
            return extra_env
        # Explicit ``extra_env`` wins over a declared value.
        return {**{name: value.get_secret_value() for name, value in resolved.items()}, **(extra_env or {})}
    except Exception as e:  # noqa: BLE001
        logger.debug("[shell] could not resolve project secrets for the PTY: %s", e)
        return extra_env


class Shell(Entity):
    """Entity representing a shell tab (PTY session).

    The canonical stream data lives in ``ShellRecord`` on disk.
    This entity is the SQLite layer that enables fast queries, relationship
    tracking (child of ComputeNode), and standard graph CRUD.
    """

    type: str = APIField(default=BuiltinEntityType.SHELL.value)
    name: str | None = APIField(default=None, description="Tab display name")
    status: str = APIField(default=ShellStatus.IDLE.value)
    workdir: str | None = APIField(default=None)
    env: dict | None = APIField(default=None, description="Custom environment variables")
    pty_pid: str | None = APIField(default=None, description="PTY session ID")
    compute_node_id: str | None = APIField(default=None, description="Owning compute node")
    compute_node_uname: str | None = APIField(default=None, description="Owning compute node uname")
    collaboration_room_id: str | None = APIField(
        default=None, description="CollaborationRoom this shell is shared into (null = not shared)"
    )
    agentic_process_id: str | None = APIField(
        default=None,
        description=(
            "Owning AgenticProcess id — the reverse of AgenticProcess.shell_id. "
            "A shell is created by exactly one process and never reassigned, so "
            "this is set once at creation and lives for the shell's lifetime. "
            "Lets a bare /dock/shell/<id> URL resolve its owner with a plain "
            "get-by-id (no reverse scan over processes)."
        ),
    )
    # tab_order / last_active_at are base-Entity fields. Strip membership is the
    # `Tab` entity now (docs/tab-management.md) — no per-shell `tabbed` flag.
    created_at: str | None = APIField(default=None, description="ISO creation timestamp")
    error_message: str | None = APIField(default=None, description="Error message when status=error")
    worker_pid: int | None = APIField(default=None, description="OS PID of the running worker process")
    worker_name: str | None = APIField(default=None, description="Worker executable name, e.g. 'claude'")
    auto_rename: bool = APIField(
        default=True,
        description=(
            "When True, PTY OSC title escapes are allowed to update `name`. "
            "Cleared the first time the user manually renames this tab in the UI."
        ),
    )
    last_launch_cmd: dict | None = APIField(
        default=None, description="Serialized AgentOptions from the last launch() call"
    )
    belongs_to: str | None = APIField(
        default=None,
        description=(
            "What this terminal is the terminal OF — a natural name such as `snippet:<path>` or "
            "`deployment:<id>`, looked up by `Shell.belonging_to`; null for a free terminal."
        ),
    )

    def get_implicit_private_context_entities(self) -> list["TypeId"]:
        """Project the owning process into private context (the reverse of
        AgenticProcess projecting its ``shell_id``). Derived from the stored
        ``agentic_process_id`` field — a cheap getattr, no reverse scan — so the shell
        and its process carry each other as lineage chips, both directions."""
        from flow_sdk.api.api_types.identifier import is_valid_entity_id  # noqa: PLC0415
        from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

        refs = super().get_implicit_private_context_entities()
        # Guard the id: this runs inside entity serialization, so a malformed
        # value (a non-UUID slipping into the field) must skip the chip, never
        # raise — an exception here 500s the whole /terminals/list response and
        # white-screens every WS client.
        if is_valid_entity_id(self.agentic_process_id):
            refs.append(TypeId(type=BuiltinEntityType.AGENTIC_PROCESS.value, id=self.agentic_process_id))
        return refs

    async def link_roots(self) -> list[str]:
        """A worker's shell also resolves links under the folders its worker was given."""
        roots = await super().link_roots()
        if not self.agentic_process_id:
            return roots
        from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415

        process = await AgenticProcess.get_by_id(self.agentic_process_id)
        return [*roots, *(await process.mounted_dirs() if process else [])]

    # ── Internal helpers ──────────────────────────────────────────────────────

    # Cached result of the last ensure_live_compute_node_binding() — lets the
    # sync `compute_node` property return the real ComputeNode (with its real
    # provider type) instead of a synthetic local stub. Not persisted.
    _bound_compute_node: "ComputeNode | None" = None

    @property
    def compute_node(self) -> "ComputeNode":
        """Real ComputeNode this shell is bound to (e.g. @local, @sandbox).

        Returns the node resolved by `ensure_live_compute_node_binding()` when
        available. Falls back to a synthetic local-provider CN only when the
        binding hasn't been resolved yet AND we have no uname hint — purely to
        avoid breaking ephemeral sessions that still use a raw local id. For
        every other path (including sandbox shells) the real CN + provider are
        used, so `Shell.start_pty()` routes to the correct provider.
        """
        if self._bound_compute_node is not None:
            return self._bound_compute_node
        from flow_sdk.builtin.faas.compute_node import ComputeNode

        return ComputeNode(
            id=self.compute_node_id or "",
            node_provider_id="local",
            node_provider_type="local_machine",
        )

    def _compute_node_lookup_hint(self) -> str:
        if self.compute_node_uname:
            return f"uname={self.compute_node_uname}"
        if self.compute_node_id:
            return f"id={self.compute_node_id}"
        return "no stored compute node"

    @property
    def compute_node_typeid_str(self) -> str:
        """VFS TypeId string for this shell's compute node (reads current state, no I/O)."""
        if self.compute_node_uname:
            return f"compute_node-@{self.compute_node_uname}"
        if self.compute_node_id:
            return f"compute_node-{self.compute_node_id}"
        return "compute_node-@local"

    async def resolve_compute_node_typeid_str(self) -> str:
        """Repair stale binding then return the VFS TypeId string, falling back to @local."""
        if await self.ensure_live_compute_node_binding():
            return self.compute_node_typeid_str
        return "compute_node-@local"

    async def ensure_live_compute_node_binding(self) -> bool:
        """Repair stale shell bindings using compute_node_uname first, then id."""
        from flow_sdk.builtin.faas.compute_node import ComputeNode

        candidate_id = self.compute_node_id
        bound_node = await ComputeNode.get_by_uname(self.compute_node_uname) if self.compute_node_uname else None
        if bound_node is None:
            bound_node = await ComputeNode.get_by_id(candidate_id) if candidate_id else None
        if bound_node is None:
            bound_node = await ComputeNode.get_local() if not self.compute_node_uname else None
        if bound_node is None and candidate_id and not self.compute_node_uname:
            # Preserve the historical local-shell behavior for ephemeral sessions
            # that were created with only a raw local compute-node id.
            return True
        if bound_node is None:
            return False

        canonical_id = str(bound_node.id)
        canonical_uname = getattr(bound_node, "uname", None)
        if self.compute_node_id != canonical_id or self.compute_node_uname != canonical_uname:
            self.compute_node_id = canonical_id
            self.compute_node_uname = canonical_uname
            await self.save()
        # Cache the real CN so the sync `compute_node` property can return it
        # with its actual provider type (previously it always fabricated a
        # local stub, which mis-routed sandbox shells to LocalComputeProvider).
        self._bound_compute_node = bound_node
        return True

    async def has_attachable_pty(self) -> bool:
        """True when this shell is still backed by a live PTY session."""
        if not await self.ensure_live_compute_node_binding():
            return False
        pty = self.compute_node.get_pty(self.id)
        return pty is not None and pty.is_alive

    async def evict_pty_handle(self) -> None:
        """Kill this shell's in-memory PTY handle if present (no-op otherwise).

        Keeps PTY-handle access inside Shell — callers that just need the dead
        handle evicted (e.g. recovery's soft drop) use this instead of reaching
        through ``compute_node.get_pty``. Does NOT touch the worker or .pty file.
        """
        if not self.compute_node_id:
            return
        pty = self.compute_node.get_pty(self.id)
        if pty is not None:
            await pty.kill()

    async def _cleanup_stale_session(self) -> None:
        """Evict any dead PTY session state so a fresh one can be spawned."""
        await self.ensure_live_compute_node_binding()
        pty = self.compute_node.get_pty(self.id)
        if pty:
            await pty.kill()
            return
        if self.worker_pid:
            await self.terminate_worker()

    @staticmethod
    def _argv_flag_value(argv: list[str], flag: str) -> str | None:
        """Return the value immediately following *flag* in argv, if present."""
        try:
            idx = argv.index(flag)
        except ValueError:
            return None
        next_idx = idx + 1
        if next_idx >= len(argv):
            return None
        return argv[next_idx]

    @staticmethod
    def _exe_stem(path: str) -> str:
        """Basename-without-extension of *path*, casefolded, parsed independently
        of the host OS.

        ``os.path`` follows the *host's* convention, so a Windows argv inspected
        from a POSIX host does not split at all —
        ``posixpath.basename(r"C:\\WINDOWS\\system32\\cmd.exe")`` returns the whole
        string, because a backslash is an ordinary filename character there.
        Worker identity is a property of the *target's* path convention, not the
        machine asking, so split on both separators explicitly. On a real POSIX
        argv (``/usr/local/bin/node``) this is identical to ``posixpath``.
        """
        tail = re.split(r"[\\/]", path)[-1]
        stem, _, _ext = tail.rpartition(".")
        # rpartition yields an empty stem for a dotless name ("codex") and for a
        # leading-dot name (".bashrc"); both keep the whole tail, as splitext does.
        return (stem or tail).casefold()

    @classmethod
    def _strip_cmd_shim(cls, cmdline: list[str]) -> list[str]:
        """Drop a leading Windows ``cmd.exe /c`` wrapper from *cmdline*.

        npm installs a console script on Windows as a ``.CMD`` batch shim, and
        spawning that shim yields a PTY process whose argv is
        ``['C:\\WINDOWS\\system32\\cmd.exe', '/c', 'C:\\...\\codex.CMD', ...]``
        — the worker's own name sits at argv[2], one slot past the window the
        identity check looks at. Unwrapping here lets the caller apply the same
        argv[0]/argv[1] rule to the real command on every platform.
        """
        if len(cmdline) >= 3 and cls._exe_stem(cmdline[0]) == "cmd":
            if cmdline[1].casefold() in ("/c", "/k"):
                return cmdline[2:]
        return cmdline

    @classmethod
    def _cmdline_matches_expected(
        cls,
        cmdline: list[str],
        *,
        expected_exe: str | None,
        expected_session_id: str | None = None,
    ) -> bool:
        """Return True when cmdline matches the expected executable/session.

        Matches expected_exe against either argv[0] OR argv[1] basenames.
        argv[1] coverage is essential for npm-installed CLI workers like
        ``codex`` whose installed entrypoint is a Node shebang script —
        the kernel exec's ``node`` with the script path as argv[1], so a
        strict argv[0] check would falsely report the worker as dead.

        A leading ``cmd.exe /c`` shim is unwrapped first: on Windows the same
        npm workers are launched through a ``.CMD`` batch file, which pushes the
        worker name to argv[2]. Without the unwrap this returns False for a
        perfectly healthy worker, and the pty-recovery watchdog reads that
        false negative as "worker dead", kills the live PTY and respawns it —
        a ~5s relaunch loop that never converges (exit code 15 = SIGTERM).
        """
        cmdline = cls._strip_cmd_shim(cmdline)
        if expected_exe:
            # Strip extension + casefold so stored "claude" matches Windows
            # psutil cmdline "claude.exe" / "claude.EXE". Linux unaffected.
            expected_basename = cls._exe_stem(expected_exe)
            candidates = [cls._exe_stem(c) for c in cmdline[:2]] if cmdline else []
            if expected_basename not in candidates:
                return False

        if expected_session_id:
            actual_session_id = cls._argv_flag_value(cmdline, "--session-id") or cls._argv_flag_value(
                cmdline, "--resume"
            )
            # Only fail when cmdline carries an explicit session id that
            # disagrees with ours. Workers whose interactive mode doesn't
            # surface session_id on argv (codex TUI) leave actual=None;
            # absence is not a mismatch — the exe-basename check above is
            # the primary identity guard.
            if actual_session_id is not None and actual_session_id != expected_session_id:
                return False

        return True

    def _live_pty_matches_spawn_args(self, spawn_args: list[str], live_session_id: str | None = None) -> bool:
        """True if the current live PTY already runs the requested direct worker.

        ``live_session_id`` is the session the live worker reports now. A harness can move a
        worker off the id it was launched with; when the requested session is that one, the
        launch-time id on its argv is not a mismatch.
        """
        if not self.compute_node_id or not spawn_args:
            return False

        cn = self.compute_node
        pty_pid = cn.compute_provider.get_pty_shell_pid(cn.node_provider_id, self.id)
        if pty_pid is None or not psutil.pid_exists(pty_pid):
            return False

        try:
            cmdline = psutil.Process(pty_pid).cmdline()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

        expected_session_id = self._argv_flag_value(spawn_args, "--session-id") or self._argv_flag_value(
            spawn_args, "--resume"
        )
        if live_session_id and live_session_id == expected_session_id:
            expected_session_id = None
        return self._cmdline_matches_expected(
            cmdline,
            expected_exe=spawn_args[0],
            expected_session_id=expected_session_id,
        )

    # ── Properties ────────────────────────────────────────────────────────────

    @property
    def is_alive(self) -> bool:
        """True when the underlying PTY process is running. Sync in-memory check."""
        if not self.compute_node_id:
            return False
        pty = self.compute_node.get_pty(self.id)
        return pty is not None and pty.is_alive

    @property
    def pty(self) -> "Pty | None":
        """The live Pty for this shell, or None if not started / closed.

        Use for attaching WS connections, output replay, raw resize, direct kill.
        """
        if not self.compute_node_id:
            return None
        return self.compute_node.get_pty(self.id)

    # ── Construction ──────────────────────────────────────────────────────────

    async def save(self, *args, **kwargs):  # type: ignore[override]
        """Persist this Shell, defaulting ``project_id`` to the bootstrap
        ``@local`` Project when none was supplied.

        Project consolidation (Path A, 2026-05-09) — every Shell carries a
        real ``project_id`` so the tab strip, projects-counter chip, and
        ``useProjectTerminals`` filter never see ``None`` for a tab's project.
        Callers that want a specific project (per-project shell, sandbox-
        scoped run, collaboration room) keep passing ``project_id`` explicitly;
        callers that don't (CLI spawns, REST POSTs, legacy code paths,
        tests) get the local default automatically.
        """
        if not self.project_id:
            try:
                from flow_sdk.builtin.project import Project  # noqa: PLC0415

                local = await Project.get_by_prop("uname", "local", "project")
                if local is not None and getattr(local, "id", None):
                    self.project_id = local.id
            except Exception:
                # Never block save on the project lookup — fall through with
                # ``project_id=None``. Phase 6 cleanup tolerates the legacy
                # null path defensively.
                pass
        return await super().save(*args, **kwargs)

    @classmethod
    async def open(cls, workdir=None, **kwargs) -> "Shell":
        """Create + start PTY immediately. Returns a ready shell."""
        shell = cls(workdir=workdir, **kwargs)
        await shell.start_pty()
        return shell

    @classmethod
    async def find_belonging_to(cls, what: str) -> "Shell | None":
        """The terminal of *what* if it has one (not closed) — found, never made; no PTY started."""
        shell = await cls.get_by_prop("belongs_to", what, BuiltinEntityType.SHELL.value)
        return None if shell is None or shell.status == ShellStatus.CLOSED.value else shell

    @classmethod
    async def belonging_to(
        cls,
        what: str,
        *,
        workdir: str | None = None,
        name: str | None = None,
        project_id: str | None = None,
        extra_env: dict[str, str] | None = None,
        rows: int = 30,
        cols: int = 120,
    ) -> "Shell":
        """The terminal of *what*, with a live PTY — the one it had, else a new one on this machine.
        *what* is the natural name of the thing the terminal belongs to (``snippet:<path>``,
        ``deployment:<id>``); it is looked up (``belongs_to``), never turned into an id."""
        shell = await cls.find_belonging_to(what)
        if shell is None:
            from flow_sdk.builtin.faas.compute_node import ComputeNode  # noqa: PLC0415

            node = await ComputeNode.get_local()
            shell = cls(
                belongs_to=what,
                name=name,
                workdir=workdir,
                project_id=project_id,
                compute_node_id=str(node.id),
                compute_node_uname=getattr(node, "uname", None),
            )
            await shell.save()
        await shell.start_pty(rows=rows, cols=cols, extra_env=extra_env)
        return shell

    async def __aenter__(self) -> "Shell":
        await self.start_pty()
        return self

    async def __aexit__(self, *_) -> None:
        await self.close()

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    async def start_pty(
        self,
        rows: int = 24,
        cols: int = 80,
        on_exit=None,
        connection_id: str | None = None,
        spawn_args: list[str] | None = None,
        extra_env: dict[str, str] | None = None,
        live_session_id: str | None = None,
        *,
        resolve_secrets: bool = True,
        save: bool = True,
        attach_child: bool = True,
    ) -> bool:
        """Spawn the OS PTY. Idempotent — no-op if already alive.

        Returns True if a new PTY was spawned, False if one was already running.
        Raises RuntimeError on failure.

        - status == "running" AND PTY alive  →  no-op, returns False
        - status == "running" AND PTY dead   →  cleanup stale session, spawn fresh PTY
        - status in (idle, closed, None)     →  spawn new PTY

        The whole check-and-create runs under a per-shell-id lock so a watchdog
        recovery tick and a concurrent client open can't both pass the liveness
        check and each ``create_pty`` (double-spawn). Both callers enter here, so
        the lock is the single serialization point.
        """
        if self.status not in (None, "idle", "closed", "running"):
            raise RuntimeError(f"Cannot open session in status: {self.status}")
        if not await self.ensure_live_compute_node_binding():
            raise RuntimeError(f"Compute node not found for shell session ({self._compute_node_lookup_hint()})")

        async with keyed_loop_lock(_START_PTY_LOCKS, str(self.id)):
            cn = self.compute_node
            existing = cn.get_pty(self.id)

            if existing and existing.is_alive:
                if spawn_args is not None and not self._live_pty_matches_spawn_args(spawn_args, live_session_id):
                    await existing.kill()
                    existing = None
                else:
                    if connection_id:
                        await existing.attach(connection_id)
                    return False

            if existing and not existing.is_alive:
                await existing.kill()
                # A dead PTY handle does not imply a dead worker — sweep the
                # session before respawning so the fresh ``--resume`` can't
                # collide with a surviving worker's JSONL session lock.
                await self.terminate_worker()
            elif existing:
                if connection_id:
                    await existing.attach(connection_id)
                return False
            elif self.status in ("running", "closed"):
                await self._cleanup_stale_session()
            if existing is None and self._session_id():
                # No handle at all (a backend restart) is no proof either: a detached worker can
                # still run the session, and a fresh ``--resume`` beside it answers everything twice.
                await self.terminate_worker()

            # A terminal on this node sees the project's ATTACHED secrets, the
            # same set a worker gets. Transient: it reaches the child process
            # env and is never written to the node's filesystem. An explicitly
            # passed value always wins.
            # The shell's own ``env`` is part of its spawn; an explicit ``extra_env`` wins over it.
            extra_env = {**(self.env or {}), **(extra_env or {})} or None
            if resolve_secrets:
                extra_env = await _with_attached_project_secrets(
                    self.project_id, extra_env, process_id=self.agentic_process_id
                )
            await cn.create_pty(
                self.id,
                rows=rows,
                cols=cols,
                connection_id=connection_id,
                name=self.name,
                working_dir=self.workdir,
                on_exit=on_exit,
                spawn_args=spawn_args,
                extra_env=extra_env,
                shell_entity=self,
                attach_child=attach_child,
                save_record=save,
            )

            self.status = "running"
            self.pty_pid = self.id
            self.last_active_at = now_epoch_ms()
            self.worker_pid = None
            self.worker_name = None
            if save:
                await self.save()
            return True

    async def stop(self) -> None:
        """Kill PTY + worker, keep the Shell entity. Tab entry remains.

        Use before server restarts or when you want manual resume control.
        """
        await self.terminate_worker()
        pty_handle = self.compute_node.get_pty(self.id) if self.compute_node_id else None
        if pty_handle:
            await pty_handle.kill()
        self.status = "idle"
        await self.save()

    async def restart(self) -> None:
        """stop() then start_pty(). Preserves workdir, env, tab_order."""
        await self.stop()
        await self.start_pty()

    def _session_worker_procs(self, session_id: str, exclude: set[int]) -> list[psutil.Process]:
        """Every live process whose argv names *session_id* via --session-id/--resume.

        The session id is a UUID unique to this shell's worker session, so an
        argv match is a positive identification regardless of which pid the
        shell row currently records.
        """
        matches: list[psutil.Process] = []
        for proc in psutil.process_iter():
            if proc.pid in exclude:
                continue
            # Read argv per process, not via ``process_iter(attrs)``: its prefetch absorbs
            # only AccessDenied/ZombieProcess, and on macOS a process exiting mid-read
            # surfaces as ``SystemError`` from ``proc_cmdline`` — one vanishing stranger
            # failed the whole sweep and with it ``exit``. Unreadable argv is not ours.
            try:
                cmdline = proc.cmdline() or []
            except (psutil.Error, SystemError, OSError):
                continue
            sid = self._argv_flag_value(cmdline, "--session-id") or self._argv_flag_value(cmdline, "--resume")
            if sid == session_id and self._is_this_instances(proc):
                matches.append(proc)
        return matches

    @staticmethod
    def _is_this_instances(proc: psutil.Process) -> bool:
        """Whether *proc* was spawned by this instance, by the ``FLOW_INSTANCE`` pinned in its env.

        A session id is not an owner: another instance on this machine sharing prod's data (a
        prodit copy) resumes the same sessions, and killing by argv alone SIGTERMed prod's live
        workers mid-turn. Env, not ancestry, because the sweep exists for orphans whose parent is
        gone. Unset means ``prod``, as for the ``flow`` CLI; an unreadable env is not ours.
        """
        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        try:
            owner = proc.environ().get("FLOW_INSTANCE") or "prod"
        except (psutil.Error, SystemError, OSError):
            return False
        return owner == get_instance_settings().instance_name

    async def detached_workers(self) -> list[psutil.Process]:
        """Workers still running this shell's session with no live PTY of this backend attached:
        the terminal link was lost (a backend restart, a dead PTY reader) but the process kept the
        session. Such a worker is not dead — relaunching beside it puts two workers on one session.
        Empty while the PTY is alive (its worker is attached, not detached) or without a session."""
        session_id = self._session_id()
        if not session_id:
            return []
        if self.compute_node_id:
            pty_handle = self.compute_node.get_pty(self.id)
            if pty_handle is not None and pty_handle.is_alive:
                return []
        return await asyncio.to_thread(self._session_worker_procs, session_id, set())

    def _session_id(self) -> str | None:
        """The worker session this shell last launched (``--session-id``/``--resume``), or None.
        It is the id on the worker's argv and stays so when the harness moves the worker to
        another session: the process follows the live id, the shell keeps the launch id."""
        launch_cmd = getattr(self, "last_launch_cmd", None)
        return launch_cmd.get("session_id") if isinstance(launch_cmd, dict) else None

    async def is_detached(self) -> bool:
        """Whether a worker runs this shell's session with no terminal attached (``detached_workers``)."""
        return bool(await self.detached_workers())

    async def terminate_worker(self) -> None:
        """Gracefully kill EVERY worker on this shell's session and wait for full reap.

        Victims are the recorded ``worker_pid`` (+ descendants) PLUS a sweep of
        all live processes whose argv carries this session's id — a relaunch
        overwrites ``worker_pid`` (see ``start_pty``), so a still-live previous
        worker can be orphaned with no pid record; its held JSONL session lock
        would make every subsequent ``claude --resume`` collide and stall.

        SIGTERM the victims and their descendants, wait up to 3s for the kernel
        to reap them, then SIGKILL any survivors and wait again. Returns only
        once every victim is fully reaped — once that holds, any flock-held
        resources (e.g. Claude's JSONL session lock) are released, so a
        subsequent ``claude --resume`` won't collide with a dead worker's
        leftover lock file.

        Shell entity and PTY are left alive (status unchanged).
        """
        victims: list[psutil.Process] = []
        if self.worker_pid:
            try:
                proc = psutil.Process(self.worker_pid)
                try:
                    victims = [proc, *proc.children(recursive=True)]
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    victims = [proc]
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        session_id = self._session_id()
        if session_id:
            seen = {p.pid for p in victims}

            # Both the argv sweep and each match's ``children(recursive=True)``
            # walk the full process table; run the whole collection off-loop so
            # it can't stall other requests.
            def _sweep() -> list[psutil.Process]:
                out: list[psutil.Process] = []
                for proc in self._session_worker_procs(session_id, seen):
                    out.append(proc)
                    try:
                        out.extend(c for c in proc.children(recursive=True) if c.pid not in seen)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                return out

            victims.extend(await asyncio.to_thread(_sweep))

        if not victims:
            return

        for p in victims:
            try:
                p.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        # wait_procs is blocking; offload so we don't stall the event loop.
        gone, alive = await asyncio.to_thread(psutil.wait_procs, victims, 3.0)
        if alive:
            for p in alive:
                try:
                    p.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            await asyncio.to_thread(psutil.wait_procs, alive, 2.0)

    # ── I/O ───────────────────────────────────────────────────────────────────

    #: Shells whose line editor switches bracketed paste on while it reads a line and off when it
    #: runs one (``ESC [ ? 2004 h`` / ``l``) — the exact "ready to be typed into" signal.
    _LINE_EDITOR_SHELLS: ClassVar[frozenset[str]] = frozenset({"zsh", "bash", "fish"})

    async def _wait_for_shell_ready(self, timeout: float = 5.0, idle_ms: int = 150) -> None:
        """Wait until typing into this terminal will be read.

        At a zsh / bash / fish prompt the line editor says so itself (``_wait_for_line_editor``).
        For anything else in the terminal (a TUI, a program, another shell) output going quiet for
        *idle_ms* stands in: the output-chunk counter holding still.
        """
        if await self._at_line_editor_prompt():
            await self._wait_for_line_editor(timeout)
            return
        from flow_sdk.compute.providers.desktop.pty_session_manager import pty_registry

        # Resolve the real provider_node_id used by the append path
        # (pty_actions.py uses ``compute_node.node_provider_id``). The bare
        # ``self.compute_node`` property returns a synthetic stub with
        # ``node_provider_id="local"`` when the shell hasn't yet bound to a
        # live CN — that literal never matches the append key, so the loop
        # would always time out. Bind first, then read the resolved id.
        await self.ensure_live_compute_node_binding()
        provider_id = self.compute_node.node_provider_id if self.compute_node else None
        if not provider_id:
            return
        pty_key = (self.compute_node_id, provider_id, self.id)
        deadline = asyncio.get_event_loop().time() + timeout
        last_seq = -1
        while asyncio.get_event_loop().time() < deadline:
            session = pty_registry.states.get(pty_key)
            current_seq = session.seq if session else 0
            if current_seq > 0 and current_seq == last_seq:
                return  # output has stopped — shell is at prompt
            last_seq = current_seq
            await asyncio.sleep(idle_ms / 1000)

    async def _is_line_editor_shell(self) -> bool:
        """Whether this terminal's own process is a zsh / bash / fish (whatever holds the foreground)."""
        shell = await self._shell_process()
        try:
            return shell is not None and os.path.basename(shell.name()).lower() in self._LINE_EDITOR_SHELLS
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

    async def _at_line_editor_prompt(self) -> bool:
        """Whether this terminal's own process is a zsh / bash / fish holding the foreground — not a
        TUI or program started from it, which is typed into as it is."""
        return await self._is_line_editor_shell() and await self._foreground_pgid() is None

    async def _wait_for_line_editor(self, timeout: float | None, idle_ms: int = 150) -> bool:
        """Until the shell's line editor is reading (True), or *timeout* (``None``: until the PTY
        closes — False).

        Output going quiet alone is NOT the signal: a freshly spawned zsh is silent while it sources
        its rc files, and a line typed then is discarded when the line editor starts. So the shell
        must first have printed something in this PTY's life (its prompt), then gone quiet for
        *idle_ms* — or, sooner, said it is reading: a line editor that uses bracketed paste turns it
        on (``ESC[?2004h``) when it starts reading a line and off when it runs one.
        """
        async with self._output_feed() as feed:
            if feed is None:
                return False
            data = feed.initial[-65536:]
            loop = asyncio.get_running_loop()
            deadline = None if timeout is None else loop.time() + timeout
            while (deadline is None or loop.time() < deadline) and not feed.closed:
                if data.rfind(b"\x1b[?2004h") > data.rfind(b"\x1b[?2004l"):
                    return True
                wait = idle_ms / 1000 if deadline is None else min(idle_ms / 1000, max(deadline - loop.time(), 0.0))
                chunk = await feed.next(timeout=wait)
                if not chunk and data and not feed.closed:
                    return True  # printed its prompt, then quiet
                data = (data + chunk)[-65536:]
            return not feed.closed

    #: Sentinel grammar for "run this and tell me how it went" — built HERE only;
    #: the browser asks for it through ``run-command`` and only reads the marker
    #: (``ts_sdk`` ``Shell.runCommand`` over ``PtyConnection.onText``). Writing to a PTY proves delivery and
    #: nothing else, so the appended marker is the only moment we know the command
    #: FINISHED, and it carries the exit code. It is an OSC escape a terminal
    #: swallows: the run's own output is all the viewer sees.
    SENTINEL_PREFIX: ClassVar[str] = "__flow_"
    SENTINEL_OSC: ClassVar[int] = 7770

    @classmethod
    def sentinel_command(cls, command: str, marker: str, *, shell: str | None = None, clear: bool = False) -> str:
        """``<command>`` then an invisible ``ESC ] 7770 ; <marker> ; <exit> BEL``, in the grammar of
        the terminal's *shell* (default: the one a terminal runs, ``default_terminal_shell``).

        The marker must print however the command ends — Ctrl-C included, or a viewer waits forever.
        bash and PowerShell carry on to the next command after an interrupted one; zsh abandons the
        rest of the line, so there the marker sits in an ``always`` block, which runs regardless.
        (cmd.exe cannot type an escape: a run there has no end marker.)

        A run stopped before it starts (a terminal still starting, the line not yet read) is
        cancelled, not raced: at its start the line looks for its cancel file (``cancel_path``) and,
        finding it, skips the command — the end marker still prints, with 130.
        """
        if shell is None:
            from flow_sdk.compute.providers.desktop.provider import default_terminal_shell  # noqa: PLC0415

            shell = default_terminal_shell()
        name = os.path.basename(shell).lower().removesuffix(".exe")
        osc = cls.SENTINEL_OSC
        cancel = shlex.quote(str(cls.cancel_path(marker)))
        if clear:
            command = f"{'Clear-Host' if name in ('pwsh', 'powershell') else 'clear'}; {command}"
        if name in ("pwsh", "powershell"):
            write = '[Console]::Write("$([char]27)]{osc};{marker};{what}$([char]7)")'.format
            return (
                f"{write(osc=osc, marker=marker, what='s')}; if (Test-Path {cancel}) {{ }} else {{ {command} }}; "
                f"{write(osc=osc, marker=marker, what='$LASTEXITCODE')}"
            )
        start = f"printf '\\033]{osc};{marker};s\\007'"
        end = f"printf '\\033]{osc};{marker};%d\\007'"
        if name == "fish":
            return f"{start}; if test -e {cancel}; false; else; {command}; end; {end} $status"
        # A trailing ``&`` already ends the command; bash refuses the ``;`` after it.
        ended = "" if command.rstrip().endswith("&") else ";"
        guarded = f"if [ -e {cancel} ]; then (exit 130); else {command}{ended} fi"
        if name == "zsh":
            return f"{{ {start}; {guarded} }} always {{ {end} $? }}"
        # bash abandons the rest of the line when the command dies of Ctrl-C (bash 4+), so the
        # interrupted end marker is printed by a trap for the line's length. A trap with a handler,
        # not an ignored signal: the command itself must still die of the Ctrl-C.
        interrupted = shlex.quote(f"printf '\\033]{osc};{marker};130\\007'; trap - INT")
        return f"trap {interrupted} INT; {start}; {guarded}; {end} $?; trap - INT"

    @classmethod
    def cancel_path(cls, marker: str) -> Path:
        """The file whose presence cancels *marker*'s run before it starts (``interrupt``)."""
        return Path(tempfile.gettempdir()) / "flowpad-run-cancel" / marker

    @classmethod
    def new_marker(cls) -> str:
        return f"{cls.SENTINEL_PREFIX}{uuid.uuid4().hex[:8]}"

    async def run_command(self, command: str, *, clear: bool = False) -> str:
        """Type *command* into this terminal followed by its sentinel, and return the marker at
        once — the command runs in the visible terminal; whoever watches its output learns it
        finished (and how) when the marker arrives (``sentinel_exit``). ``clear`` clears the
        screen and scrollback first, in the terminal's shell's own grammar, so the terminal —
        and its recording, replayed on a later visit — shows just this run."""
        marker = self.new_marker()
        text = self.sentinel_command(command, marker, clear=clear)
        # A command is typed at the prompt — including while the shell is still starting, when its
        # rc files' own steps hold the foreground (and would read a line typed then).
        if not await self._is_line_editor_shell():
            await self.write(text)
            return marker
        if self.compute_node.get_pty(self.id) is None:
            raise RuntimeError("No PTY session — call start_pty() first")
        # Typed when the shell has shown its prompt — not after a fixed wait: a freshly spawned zsh
        # can take seconds to source its rc files, and a line typed before its line editor starts
        # is discarded. The caller has the marker now; a Stop before the line is typed cancels it
        # (``cancel_path``), and the typing gives up only if the PTY closes first.
        task = asyncio.get_running_loop().create_task(self._type_when_reading(text))
        _TYPING.add(task)
        task.add_done_callback(_TYPING.discard)
        return marker

    async def _type_when_reading(self, text: str) -> None:
        try:
            if await self._wait_for_line_editor(None):
                await self.write_raw(f"{text}\r".encode())
        except Exception:  # noqa: BLE001 — a background typing must log, never vanish
            logger.exception("[shell] could not type the command into %s", self.id)

    async def _shell_process(self) -> "psutil.Process | None":
        """The terminal's own shell process (the PTY's child), or ``None`` without a live PTY."""
        if not self.compute_node_id or not await self.ensure_live_compute_node_binding():
            return None
        cn = self.compute_node
        pid = cn.compute_provider.get_pty_shell_pid(cn.node_provider_id, self.id)
        try:
            return psutil.Process(pid) if pid else None
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return None

    async def _foreground_pgid(self) -> int | None:
        """The process group of the command in the foreground of this terminal, or ``None`` at the
        prompt.

        The PTY's foreground group is the truth where it can tell (``tcgetpgrp``): the shell's own
        at the prompt, the command's job while one runs. The shell's children are NOT: an async
        prompt (a git status helper) spawns children while the prompt sits idle, and a line of
        several commands has none for an instant between two of them. Without a POSIX PTY, the
        shell's first child stands in.
        """
        shell = await self._shell_process()
        if shell is None:
            return None
        cn = self.compute_node
        fg = cn.compute_provider.get_pty_foreground_pgid(cn.node_provider_id, self.id)
        try:
            if fg is None:
                children = shell.children()
                return children[0].pid if children else None
            return None if fg == os.getpgid(shell.pid) else fg
        except (psutil.NoSuchProcess, psutil.AccessDenied, ProcessLookupError):
            return None

    async def _foreground_job(self, pgid: int) -> "list[psutil.Process]":
        """The processes of the foreground job *pgid* (a process-table walk: off the loop)."""
        shell = await self._shell_process()
        if shell is None:
            return []

        def _walk() -> list[psutil.Process]:
            try:
                descendants = shell.children(recursive=True)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                return []
            return [p for p in descendants if p.pid == pgid or _pgid(p.pid) == pgid]

        return await asyncio.to_thread(_walk)

    async def running(self) -> int | None:
        """The process group of the command running in this terminal now, or ``None`` at the
        prompt — see ``_foreground_pgid``."""
        return await self._foreground_pgid()

    async def interrupt(self, grace: float = 2.0, settle: float = 0.3, marker: str | None = None) -> bool:
        """Stop the command running in this terminal and keep the terminal: Ctrl-C to each job that
        takes the foreground, and whatever still holds it after *grace* seconds is terminated.
        Whether nothing of it is left running.

        A typed line is several foreground jobs in turn (the marker's printf, then the command), and
        a prompt may run its own (a synchronous git status) before the line is even read — so "a job
        in the foreground" is not necessarily the run, and "the prompt holds the foreground" is not
        necessarily its end. With the run's *marker* (``run_command``) both are exact: its jobs are
        the ones after its start marker, and it has ended when its end marker prints. Without one
        (a run this caller did not start), the prompt holding the foreground for *settle* seconds
        counts as the end.
        """
        from flow_sdk.instances.procs import terminate_tree  # noqa: PLC0415

        loop = asyncio.get_running_loop()
        deadline = loop.time() + grace
        signalled: set[int] = set()
        quiet_since: float | None = None
        async with self._output_feed() as feed:
            printed = feed.initial if feed is not None else b""
            started = marker is None or self.start_sentinel(marker) in printed
            if not started:
                # Not started yet: cancel it. The line checks this file at its start and skips the
                # command; whatever it runs from here on is still signalled below.
                cancel = self.cancel_path(marker)
                cancel.parent.mkdir(parents=True, exist_ok=True)
                cancel.touch()
            while loop.time() < deadline:
                if marker is not None:
                    if self.sentinel_exit(printed, marker):
                        self.cancel_path(marker).unlink(missing_ok=True)  # the run is over; its cancel is spent
                        return True
                    started = started or self.start_sentinel(marker) in printed
                fg = await self._foreground_pgid()
                now = loop.time()
                if fg is None:
                    quiet_since = quiet_since if quiet_since is not None else now
                    if marker is None and signalled and now - quiet_since >= settle:
                        return True
                else:
                    quiet_since = None
                    if started and fg not in signalled:
                        await self.write_raw(b"\x03")
                        signalled.add(fg)
                if feed is not None:
                    printed += await feed.next(timeout=0.05)  # wakes on new output, else polls
                else:
                    await asyncio.sleep(0.05)
        fg = await self._foreground_pgid()
        if fg is None:
            return True
        _, survivors, refused = await asyncio.to_thread(terminate_tree, await self._foreground_job(fg))
        return not survivors and not refused

    @classmethod
    def sentinel_exit(cls, data: bytes, marker: str) -> "tuple[int, int] | None":
        """``(exit code, offset)`` of *marker*'s end sentinel in raw PTY bytes, or ``None`` before it."""
        match = re.search(rb"\x1b\]%d;%s;(-?\d+)\x07" % (cls.SENTINEL_OSC, re.escape(marker.encode())), data)
        return (int(match.group(1)), match.start()) if match else None

    @classmethod
    def start_sentinel(cls, marker: str) -> bytes:
        """The bytes *marker*'s run prints as it starts."""
        return b"\x1b]%d;%s;s\x07" % (cls.SENTINEL_OSC, marker.encode())

    @classmethod
    def sentinel_output(cls, data: bytes, marker: str) -> bytes:
        """What the command printed: the raw bytes between *marker*'s start and end sentinels (to
        the end of *data* while it still runs). The terminal's echo of the typed command comes
        before the start sentinel, however it wraps, so none of it is output."""
        start_at = data.find(cls.start_sentinel(marker))
        begin = start_at + len(cls.start_sentinel(marker)) if start_at >= 0 else len(data)
        done = cls.sentinel_exit(data, marker)
        return data[begin : done[1] if done else len(data)]

    async def run_and_capture(
        self,
        command: str,
        *,
        timeout: float = 120.0,
        poll_interval: float = 0.15,
    ) -> "CliResult":
        """Type ``command`` into the PTY and return WHAT IT PRINTED, as a ``CliResult``
        whose ``executor`` is this shell.

        ``write`` alone is fire-and-forget: the user sees the command run, but
        the caller learns nothing — an agent that types ``ls`` and cannot read
        the listing is worse than useless, because it has to guess. This runs
        the command in the visible terminal AND hands back its output and exit
        code, so one call serves the user and the caller at once.

        The sentinel is what makes "finished" knowable: the appended
        ``echo "<marker>_$?"`` only prints once the command returns, and it
        carries the exit code with it. Output is everything the PTY emitted
        between the echoed command line and that sentinel.

        ``timeout`` bounds the WAIT, not the command: on expiry the command
        keeps running in the user's terminal and this returns what it printed so
        far with ``timed_out`` set and no ``returncode``. That is ``ran=True``
        with no verdict yet — the command IS running. It never kills anything and
        never reports success it did not observe. A shell with no live terminal
        is the other case entirely: nothing started, so ``ran`` is False.
        """
        from flow_sdk.schema.data_spec.returned_value_spec import CliResult  # noqa: PLC0415

        executor = str(self.typeid)
        marker = self.new_marker()
        loop = asyncio.get_running_loop()
        started = loop.time()
        # The live feed, opened BEFORE typing: only what THIS command adds is read — a previous
        # `ls` in scrollback is not reported here, and the recorded stream is never re-parsed.
        async with self._output_feed() as feed:
            try:
                if feed is None:
                    raise RuntimeError("No PTY session — call start_pty() first")
                await self.write(self.sentinel_command(command, marker))
            except RuntimeError as exc:  # no PTY session: the command never started
                return CliResult.of_process(command, None, "", str(exc), executor=executor)
            raw = b""
            deadline = started + timeout
            while not (done := self.sentinel_exit(raw, marker)) and loop.time() < deadline and not feed.closed:
                raw += await feed.next(timeout=min(poll_interval, max(deadline - loop.time(), 0.0)))
        printed = _strip_pty_keep_lines(self.sentinel_output(raw, marker)).strip("\n")
        if done:
            return CliResult.of_process(command, done[0], printed, duration_s=loop.time() - started, executor=executor)
        return CliResult.of_process(
            command, None, printed, timed_out=True, duration_s=loop.time() - started, executor=executor
        )

    async def write(self, text: str) -> None:
        """Wait for the shell to be ready then inject text as if typed by the user.

        Waits until PTY output has gone idle (shell at prompt, readline active),
        then sends the raw command followed by carriage return. No bracketed-paste
        markers — works on any platform (zsh, bash, cmd.exe, PowerShell).
        """
        pty_handle = self.compute_node.get_pty(self.id)
        if not pty_handle:
            raise RuntimeError("No PTY session — call start_pty() first")
        await self._wait_for_shell_ready()
        await pty_handle.write(f"{text}\r".encode())

    async def wait_for_input_ready(self, timeout: float = 5.0) -> None:
        """Public gate: block until the PTY is at its prompt (readline initialised)
        so an injected write lands. ``write``/``write_then_submit`` gate on this
        internally; a raw ``write_raw`` (e.g. ``AgenticProcess.input``) must call
        this FIRST, or a freshly-(re)booted TUI silently drops the keystrokes.
        """
        await self._wait_for_shell_ready(timeout=timeout)

    @contextlib.asynccontextmanager
    async def _output_feed(self):
        """This terminal's output feed (``_OutputFeed``), or ``None`` without a live PTY. The queue is
        registered BEFORE the snapshot is taken, so no chunk falls between the two."""
        from flow_sdk.compute.providers.desktop.pty_session_manager import pty_registry  # noqa: PLC0415

        await self.ensure_live_compute_node_binding()
        provider_id = self.compute_node.node_provider_id if self.compute_node else None
        session = pty_registry.states.get((self.compute_node_id, provider_id, self.id)) if provider_id else None
        if session is None:
            yield None
            return
        queue: asyncio.Queue = asyncio.Queue()
        session.sequenced_output_queues.append(queue)
        try:
            stream = session.pty_stream_file
            if stream is not None:
                initial, snapshot_max_seq = await asyncio.to_thread(
                    stream.read_output_snapshot_after_seq, session.generation_start_seq
                )
            else:
                initial, snapshot_max_seq = b"", session.generation_start_seq
            yield _OutputFeed(initial, queue, snapshot_max_seq)
        finally:
            try:
                session.sequenced_output_queues.remove(queue)
            except ValueError:
                pass

    async def wait_for_composer_ready(
        self,
        pattern: "re.Pattern[str]",
    ) -> bool:
        """Block until ``pattern`` appears in this PTY's ANSI-stripped output.

        The vendor-marker gate for typed first deliveries (QA C09b): output
        quiescence is NOT composer-readiness — a blocking boot interstitial
        (directory trust / login screen) is quiet too, and typing into it eats
        the prompt. This subscribes to the live output feed FIRST (synchronous
        queue registration — no subscribe/read gap), then scans the accumulated
        history and every subsequent paint via ``pump_composer_ready``.

        Event-driven: only ever waits on the next PTY paint. Returns False when
        the PTY is gone or closes before the marker appears — the caller must
        not type. Callers own cancellation (e.g. the prompt turn's nudge task
        is cancelled when the turn stream closes).

        Readiness LATCHES per generation. The scan is bounded to the tail of the
        accumulated output, but the vendor emits its marker only on a full
        composer redraw — after one long turn that paint sits far outside the
        window, and since an idle composer has no reason to repaint, the gate
        would wait for something that is never coming and every later prompt
        would fall through to the turn loop's blind last-resort delivery.
        Latching keeps the cold-boot interstitial protection (an unbooted
        generation has no latch, so it still scans) while making a booted one
        answer in O(1).
        """
        from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (
            pump_composer_ready,
        )
        from flow_sdk.compute.providers.desktop.pty_session_manager import pty_registry

        await self.ensure_live_compute_node_binding()
        provider_id = self.compute_node.node_provider_id if self.compute_node else None
        session = pty_registry.states.get((self.compute_node_id, provider_id, self.id)) if provider_id else None
        if session is None:
            return False
        # Already confirmed ready for THIS generation — a respawn advances
        # ``generation_start_seq`` past the latch and forces a fresh scan.
        if session.composer_ready_seq is not None and session.composer_ready_seq > session.generation_start_seq:
            return True
        async with self._output_feed() as feed:
            if feed is None:
                return False

            async def next_chunk() -> bytes | None:
                chunk = await feed.next()
                return None if feed.closed else chunk

            ready = await pump_composer_ready(pattern, feed.initial, next_chunk)
        if ready:
            session.composer_ready_seq = session.seq
        return ready

    async def write_raw(self, data: bytes) -> None:
        """Send raw bytes verbatim to PTY stdin (no \\r, no bracketed paste).

        Use for control sequences: b"\\x1b" (Escape), b"\\x03" (Ctrl-C),
        b"\\x04" (Ctrl-D), or any binary PTY input.
        """
        pty_handle = self.compute_node.get_pty(self.id)
        if not pty_handle:
            raise RuntimeError("No PTY session — call start_pty() first")
        await pty_handle.write(data)

    async def paste_then_submit(self, text: str) -> None:
        """Paste *text* (bracketed) into a TUI's composer, then press Enter as its own key once the
        terminal is quiet. Glued to the text, the Enter of a long or multi-line prompt is read as
        part of the paste: the prompt is typed and never sent."""
        await self.wait_for_input_ready()
        await self.write_raw(f"\x1b[200~{text}\x1b[201~".encode())
        await self.wait_for_input_ready()
        await self.write_raw(b"\r")

    async def write_then_submit(self, text: str, submit_delay: float = 0.4) -> None:
        """Type *text* into the PTY, settle, then send Enter as a SEPARATE write.

        Unlike :meth:`write` (text and ``\\r`` in one write), this splits the
        keystrokes the way a human pastes-then-presses-Enter. Required by
        rich TUI agents (GitHub Copilot CLI, Codex) whose input box treats a
        paste with a trailing ``\\r`` as literal text and never submits — the
        text silently accumulates and later turns get concatenated into one
        message. A discrete Enter after the input settles submits reliably.
        """
        pty_handle = self.compute_node.get_pty(self.id)
        if not pty_handle:
            raise RuntimeError("No PTY session — call start_pty() first")
        await self._wait_for_shell_ready()
        await pty_handle.write(text.encode())
        await asyncio.sleep(submit_delay)
        await pty_handle.write(b"\r")

    async def read(self) -> bytes:
        """Return all accumulated PTY output so far (from disk stream file).

        Non-destructive. Returns b"" if stream file does not exist yet.
        """
        record = get_shell_record(self.pty_pid or self.id)
        if record is None:
            return b""
        try:
            p = shell_pty_stream_path(record.id, record.__dict__.get("pty_pid"))
        except ValueError:
            return b""
        if not p.exists():
            return b""
        from flow_sdk.compute.providers.desktop.pty_stream_file import PtyStreamFile

        return PtyStreamFile(p).read_all()

    def output(self):
        """Stream live PTY output as it arrives. Delegates to self.pty.output()."""
        pty_handle = self.compute_node.get_pty(self.id)
        if pty_handle is None:

            async def _empty():
                return
                yield

            return _empty()
        return pty_handle.output()

    # ── Worker process ────────────────────────────────────────────────────────

    async def launch(
        self,
        cmd: "AgentOptions",
        instruction: str | None = None,
    ) -> "WorkerExecutionInfo":
        """Inject cmd into the PTY, poll for worker PID, persist on entity.

        Sends cmd.to_shell_string(instruction) into the PTY via write().
        Polls up to 1s for the child PID to appear in the process tree.
        Stores worker_pid, worker_name, and last_launch_cmd on the entity.

        Returns:
            WorkerExecutionInfo with pid (or None if not found within 1 s).

        Raises:
            RuntimeError: PTY session is not alive.
        """
        from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import WorkerExecutionInfo

        cn = self.compute_node
        pty_handle = cn.get_pty(self.id)
        if pty_handle is None or not pty_handle.is_alive:
            raise RuntimeError("PTY session is not alive")

        shell_pid = cn.compute_provider.get_pty_shell_pid(cn.node_provider_id, self.id)
        executable = cmd._build_worker_args()[0]  # e.g. "claude"
        command = cmd.to_shell_string(instruction=instruction)

        await self.write(command)

        worker_pid = await self._poll_for_worker_pid(shell_pid, executable, timeout=1.0)

        self.worker_pid = worker_pid
        self.worker_name = executable
        try:
            self.last_launch_cmd = cmd.to_json()
        except Exception:
            pass
        await self.save()

        return WorkerExecutionInfo(
            pid=worker_pid,
            name=executable,
            cmd=command[:200],
            started_at=datetime.now(timezone.utc).isoformat(),
        )

    async def set_worker_pid_direct(self, cmd: "AgentOptions", *, save: bool = True) -> "WorkerExecutionInfo":
        """Record worker_pid when Claude IS the PTY process (direct spawn, no polling).

        Used by AgenticProcess when shell_mode=False. The PTY PID is Claude's PID directly,
        so we read it immediately from the provider without any child-process hunting.
        """
        from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import WorkerExecutionInfo

        cn = self.compute_node
        pty_pid = cn.compute_provider.get_pty_shell_pid(cn.node_provider_id, self.id)
        executable = cmd._build_worker_args()[0]  # "claude"
        self.worker_pid = pty_pid
        self.worker_name = executable
        try:
            self.last_launch_cmd = cmd.to_json()
        except Exception:
            pass
        if save:
            await self.save()
        return WorkerExecutionInfo(
            pid=pty_pid,
            name=executable,
            cmd=None,
            started_at=datetime.now(timezone.utc).isoformat(),
        )

    async def worker_alive(self) -> bool:
        """True if worker_pid process is still running and matches worker_name.

        Raises:
            RuntimeError: If the PTY session itself is dead.
        """
        if not self.worker_pid:
            return False
        await self.ensure_live_compute_node_binding()

        if self.compute_node_id:
            pty_handle = self.compute_node.get_pty(self.id)
            if pty_handle is not None and not pty_handle.is_alive:
                raise RuntimeError("PTY session is not alive")

        if not psutil.pid_exists(self.worker_pid):
            return False

        if self.worker_name:
            try:
                cmdline = psutil.Process(self.worker_pid).cmdline()
                expected_session_id = None
                if isinstance(self.last_launch_cmd, dict):
                    expected_session_id = self.last_launch_cmd.get("session_id")
                if not self._cmdline_matches_expected(
                    cmdline,
                    expected_exe=self.worker_name,
                    expected_session_id=expected_session_id,
                ):
                    return False
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                return False

        return True

    async def _poll_for_worker_pid(self, shell_pid: int | None, executable: str, timeout: float = 1.0) -> int | None:
        """Poll for a child process of shell_pid whose argv[0] matches executable."""
        import os as _os

        if shell_pid is None:
            return None
        expected = _os.path.splitext(_os.path.basename(executable))[0].casefold()
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            try:
                children = psutil.Process(shell_pid).children(recursive=True)
                for child in children:
                    try:
                        cmdline = child.cmdline()
                        # argv[0] OR argv[1] — covers Node-shebang npm CLIs
                        # whose argv[0] is the runtime (e.g. ``node``) and
                        # argv[1] is the script path (e.g. ``codex``).
                        if cmdline and any(
                            _os.path.splitext(_os.path.basename(c))[0].casefold() == expected for c in cmdline[:2]
                        ):
                            return child.pid
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                break
            await asyncio.sleep(0.1)
        return None

    # ── Environment ───────────────────────────────────────────────────────────

    async def set_env(self, **vars: str) -> None:
        """Persist env vars on the Shell entity and inject them live if running."""
        import sys

        self.env = {**(self.env or {}), **vars}
        await self.save()
        if self.status == "running":
            try:
                pty_handle = self.compute_node.get_pty(self.id)
                if pty_handle:
                    is_windows = sys.platform == "win32"
                    lines = []
                    for key, val in vars.items():
                        if is_windows:
                            lines.append(f"set {key}={val}\r\n")
                        else:
                            lines.append(f"export {key}={val}\n")
                    await pty_handle.write("".join(lines).encode())
            except Exception as e:
                logging.warning(f"[Shell.set_env] PTY inject failed: {e}")

    # ── Class utilities ───────────────────────────────────────────────────────

    @classmethod
    async def active(cls, compute_node_typeid: str | None = None) -> list["Shell"]:
        """All non-closed shells ordered by tab_order."""
        all_shells = await cls.get_all()
        hidden_statuses = {ShellStatus.CLOSING.value, ShellStatus.CLOSED.value, ShellStatus.ERROR.value}
        shells = [s for s in all_shells if s.status not in hidden_statuses]
        shells.sort(key=lambda s: s.tab_order)
        return shells

    @classmethod
    async def next_tab_order(cls) -> int:
        """Return a tab_order value that places a new shell after all existing
        ones. Never returns 0 — 0 means "unassigned" on the base-Entity field
        (lets AgenticProcess lazily claim its own order in ``_make_shell``)."""
        all_shells = await cls.get_all()
        if not all_shells:
            return 1
        return max(getattr(s, "tab_order", 0) for s in all_shells) + 1

    # ── Record sync ───────────────────────────────────────────────────────────
    # Field sync (disk↔DB) is handled generically by the base ``Entity``:
    # ``Entity.from_record`` hydrates the entity from the record's meta_dict,
    # and ``Entity.store``/``save`` mirror the persisted fields (per ShellMeta)
    # back to metadata.json. Shell-specific side effects on adopt — tab ordering
    # and compute-node binding — live in the PTY action that owns that context
    # (faas/pty_actions.py), not in a per-type override here.

    # ── HTTP actions ──────────────────────────────────────────────────────────

    @action.post(action_name="open")
    async def _http_open(self) -> ApiResponse:
        """HTTP: Start PTY and set status=running.

        POST body: {connection_id?, cols?, rows?}
        """
        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        working_dir = body.get("working_dir")
        if working_dir:
            self.workdir = working_dir
        try:
            await self.start_pty(
                rows=body.get("rows", 24),
                cols=body.get("cols", 80),
                connection_id=body.get("connection_id"),
            )
        except RuntimeError as e:
            return ApiFailResponse(message=str(e))
        payload = self.model_dump(mode="json")
        payload["pty_id"] = self.pty_pid or self.id
        return ApiSuccessResponse(data=payload)

    @action.post(action_name="close")
    async def close(self) -> ApiResponse:
        """Kill worker + PTY + delete disk record + delete entity. Permanent teardown."""
        owner = None
        if self.agentic_process_id:
            try:
                from flow_sdk.builtin.agentic_process import AgenticProcess
                from flow_sdk.builtin.agentic_process.session_status import StatusEvent

                owner = await AgenticProcess.get_by_id(self.agentic_process_id)
                if owner is not None and owner.shell_id == self.id:
                    owner.apply_status(StatusEvent.EXIT_REQUESTED)
                    owner.context_data = {
                        **owner.context_data,
                        "_shell_exit_pending": True,
                    }
                    await owner.save()
            except Exception as e:
                logging.warning(f"[Shell.close] owner stop transition failed: {e}")

        try:
            await self.terminate_worker()
        except Exception as e:
            logging.warning(f"[Shell.close] worker termination failed: {e}")

        try:
            record = await self.get_record()
            if record:
                await record.delete()
        except Exception as e:
            logging.warning(f"[Shell.close] DomainObject close failed: {e}")

        try:
            pty_handle = self.compute_node.get_pty(self.id)
            if pty_handle:
                await pty_handle.close()
        except Exception as e:
            logging.warning(f"[Shell.close] PTY kill failed: {e}")

        await self.delete()

        # A direct shell close is an explicit lifecycle action, not an
        # externally interrupted worker that restart recovery should preserve.
        # Persist the terminal owner state before returning so the next entity
        # read cannot race the PTY reader thread's on_exit callback.
        if owner is not None:
            try:
                from flow_sdk.builtin.agentic_process.session_status import StatusEvent

                latest_owner = await type(owner).get_by_id(owner.id)
                if latest_owner is not None and latest_owner.shell_id == self.id:
                    latest_owner.context_data = {
                        key: value for key, value in latest_owner.context_data.items() if key != "_shell_exit_pending"
                    }
                    latest_owner.sidecar_shell_id = None
                    latest_owner.apply_status(StatusEvent.WORKER_EXITED)
                    latest_owner.visible = False
                    await latest_owner.save()
            except Exception as e:
                logging.warning(f"[Shell.close] owner stopped transition failed: {e}")

        return ApiSuccessResponse(data=self.model_dump(mode="json"))

    @action.post(action_name="run-command")
    async def _http_run_command(self) -> ApiResponse:
        """HTTP: type a command into this terminal and answer at once with its ``marker`` — the
        sentinel the output carries when the command finishes, with its exit code.

        POST body: {command: str, clear?: bool}.
        """
        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        command = str(body.get("command") or "")
        if not command.strip():
            return ApiFailResponse(message="command is required")
        try:
            marker = await self.run_command(command, clear=bool(body.get("clear")))
        except RuntimeError as exc:  # no live terminal
            return ApiFailResponse(message=str(exc))
        return ApiSuccessResponse(data={"marker": marker, "osc": self.SENTINEL_OSC})

    @action.post(action_name="interrupt")
    async def _http_interrupt(self) -> ApiResponse:
        """HTTP: stop the command running in this terminal; the terminal stays. ``stopped`` is
        whether nothing of it is left running.

        POST body: {marker?: str} — the run's marker (``run-command``), which makes the stop exact.
        """
        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        marker = str(body.get("marker") or "") or None
        return ApiSuccessResponse(data={"stopped": await self.interrupt(marker=marker)})

    @action.get(action_name="run-state")
    async def _http_run_state(self) -> ApiResponse:
        """HTTP: whether a command runs in this terminal now (``running_pid``), and its status."""
        return ApiSuccessResponse(data={"running_pid": await self.running(), "status": self.status})

    @action.post(action_name="run-detached")
    async def run_detached(self) -> ApiResponse:
        """HTTP: Execute a command in a subprocess OUTSIDE the terminal (nothing shows in it) and
        answer with its ``CliResult``. To run in the terminal, ``run-command``.

        POST body: {command: str}. ``returncode`` is the process's own exit;
        ``exit_code`` is the verdict (``OK`` only for a 0).
        """
        from flow_sdk.schema.data_spec.returned_value_spec import CliResult  # noqa: PLC0415

        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        command = body.get("command")
        if not command:
            return ApiFailResponse(message="command is required")
        env = {**os.environ, **(self.env or {})}
        started = time.monotonic()
        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.workdir or None,
                env=env,
            )
        except (OSError, ValueError) as exc:
            answer = CliResult.of_process(command, None, "", f"{type(exc).__name__}: {exc}", executor=str(self.typeid))
            return ApiSuccessResponse(data=answer.model_dump(mode="json"))
        stdout, stderr = await proc.communicate()
        answer = CliResult.of_process(
            command,
            proc.returncode,
            stdout.decode("utf-8", errors="replace"),
            stderr.decode("utf-8", errors="replace"),
            duration_s=time.monotonic() - started,
            executor=str(self.typeid),
        )
        return ApiSuccessResponse(data=answer.model_dump(mode="json"))

    @action.post(action_name="set-env")
    async def _http_set_env(self) -> ApiResponse:
        """HTTP: Set environment variables on this session.

        POST body: {vars: {key: value, ...}}
        """
        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        vars_dict: dict = body.get("vars", {})
        if not vars_dict:
            return ApiFailResponse(message="vars is required")
        await self.set_env(**vars_dict)
        # Return the MERGED env, not just the keys we were handed: the server owns
        # the merge, so the caller can apply the authoritative result to its local
        # instance instead of waiting on the `data_op_msg` WS round-trip (which is
        # a race for anyone reading `shell.env` right after the await).
        return ApiSuccessResponse(data={"env": dict(self.env or {})})

    # ── Tab integration (docs/tab-management.md) ──────────────────────────────
    async def teardown_for_tab(self) -> None:
        """``Tab.close`` dispatch hook: closing a shell tab is a full PTY
        teardown (today's terminal-close semantics), so delegate to ``close``."""
        await self.close()

    async def rename(self, name: str) -> None:
        """Tab-rename reflection (``Tab.rename`` → ``target.rename``): mirror the
        new name onto this shell and pin it — ``auto_rename=False`` stops PTY OSC
        titles from overwriting a user-chosen name. The FE also sends the PTY
        ``/rename``. Extends the generic ``Entity.rename`` with that pin."""
        if name and self.name != name:
            self.name = name
            self.auto_rename = False
            await self.save()
