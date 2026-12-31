"""Cross-vendor primitives for the CLI driver layer.

Single base module that holds everything ``AgenticProcess`` needs to talk to a
worker without knowing which one — and the ``WorkerDriver`` Protocol that each
vendor (Claude, Codex, …) implements in its sub-package.

Modules layout::

    flow_sdk/builtin/agentic_process/cli_drivers/
        cli_worker_base_driver.py  ← this file
        claude/                    ← ClaudeDriver + Claude CLI specifics
        codex/                     ← CodexDriver + Codex CLI specifics
        copilot/                   ← CopilotDriver + GitHub Copilot specifics

Bringing all the cross-vendor types into one file (instead of a ``base/``
sub-package) keeps the import graph flat: vendor drivers depend on this
module only, and ``AgenticProcess`` imports the driver factory plus the
``WorkerDriver`` Protocol from here.

Public exports:
- ``AgenticContext`` — per-turn execution context passed to workers.
- ``AgenticWorker`` — minimal ABC for execute()/inject()/close_session().
- ``AgentOptions`` — base CLI command builder (cd + env + worker_args).
- ``WorkerExecutionInfo`` — Pydantic model returned by Shell.launch().
- ``WorkerDriver`` — Protocol vendors implement; ``AgenticProcess`` calls it.
- ``factory(cli_json, worker_type)`` — legacy CLI-options factory.
- ``get_driver(worker_type)`` — returns the WorkerDriver for the given type.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import os
import re
import shlex
import shutil
import signal
import sys
import uuid
from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable, Mapping, Protocol, Sequence

import psutil
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

from flow_sdk._compat import StrEnum
from flow_sdk.builtin.agentic_process.cli_drivers.auth_probe import (
    DeviceLoginSpec,
    WorkerAuthResult,
    probe_worker_auth,
)
from flow_sdk.builtin.agentic_process.cli_drivers.cli_serialization import (
    quote_powershell_literal,
    quote_shell_arg,
)
from flow_sdk.builtin.agentic_process.cli_drivers.subagent_envelope import AGENT_OWNER_ATTRIBUTE
from flow_sdk.builtin.agentic_process.model_tiers import VENDOR_DEFAULT_TIERS
from flow_sdk.builtin.compute_node import ComputeNode
from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData
from flow_sdk.flowpad_types.vendors import default_vendor, vendor_or_none
from flow_sdk.transcript_analyzer import TranscriptDescriptor
from flow_sdk.utils.process_tree import wait_procs

if TYPE_CHECKING:
    from flow_sdk.assets.directory import AssetDir
    from flow_sdk.builtin.agent_hook import HookEventType
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.events import AgenticProcessEventName
    from flow_sdk.builtin.agentic_process.launch_health import LaunchErrorCode
    from flow_sdk.builtin.agentic_process.naming.providers import NamingAdapter
    from flow_sdk.builtin.hooks.types import AgentHookResponse, HookCapabilities, HookOutcome
    from flow_sdk.core.flow.models.webhook_flow_data import AgentHookData
    from flow_sdk.responses.response import ApiResponse
    from flow_sdk.schema.data_spec.mcp_spec import McpSpec
    from flow_sdk.transcript_analyzer.worker_status import StatusDetail, WorkerStatus


# Per-line StreamReader limit shared by every JSONL CLI transport. Asyncio's
# default 64 KiB limit is too small for events that wrap large tool results in
# one physical line (browser snapshots, fetched HTML, large diffs, ...). 4 MiB
# gives bounded headroom and matches the limit historically used by Claude.
STREAM_JSON_LINE_LIMIT_BYTES = 4 * 1024 * 1024
CLI_RUN_ID_ENV_VAR = "FLOWPAD_CLI_RUN_ID"

logger = logging.getLogger(__name__)

_PROCESS_GONE = (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess)
_PROCESS_LOOKUP_ERRORS = (*_PROCESS_GONE, OSError)
_FORCE_KILL_WAIT_SECONDS = 2.0


def stamp_cli_run_id(env: dict[str, str]) -> str:
    """Tag one CLI launch so descendants remain identifiable after reparenting."""
    run_id = str(uuid.uuid4())
    env[CLI_RUN_ID_ENV_VAR] = run_id
    return run_id


def _process_descendants(pid: int) -> list[psutil.Process]:
    """Snapshot descendants before their CLI wrapper can be reaped."""
    try:
        return psutil.Process(pid).children(recursive=True)
    except _PROCESS_GONE:
        return []


def _processes_for_cli_run(run_id: str | None, *, exclude: set[int]) -> list[psutil.Process]:
    """Find a launch's descendants even after their direct wrapper has exited."""
    if not run_id:
        return []
    matches: list[psutil.Process] = []
    for process in psutil.process_iter(["pid"]):
        if process.info["pid"] in exclude:
            continue
        try:
            if process.environ().get(CLI_RUN_ID_ENV_VAR) == run_id:
                matches.append(process)
        except _PROCESS_LOOKUP_ERRORS:
            pass
    return matches


async def _processes_for_cli_run_async(
    run_id: str | None,
    *,
    exclude: set[int],
) -> list[psutil.Process]:
    # environ() can block on OS process inspection, especially on Windows.
    return await asyncio.to_thread(_processes_for_cli_run, run_id, exclude=exclude)


def _merge_processes(*groups: list[psutil.Process]) -> list[psutil.Process]:
    merged: list[psutil.Process] = []
    seen: set[psutil.Process] = set()
    for group in groups:
        for process in group:
            if process in seen:
                continue
            seen.add(process)
            merged.append(process)
    return merged


def _signal_processes(processes: list[psutil.Process], *, force: bool) -> None:
    # psutil returns descendants parent-first. Signal leaves first so an
    # intermediate wrapper cannot strand its tool/native child on exit.
    for process in reversed(processes):
        try:
            process.kill() if force else process.terminate()
        except _PROCESS_GONE:
            pass


async def _wait_for_asyncio_process_tree(
    process: asyncio.subprocess.Process,
    descendants: list[psutil.Process],
    deadline: float,
) -> list[psutil.Process]:
    """Wait under one deadline; asyncio owns the root, psutil the descendants."""
    if process.returncode is None:
        remaining = max(0.0, deadline - asyncio.get_running_loop().time())
        try:
            await asyncio.wait_for(process.wait(), timeout=remaining)
        except asyncio.TimeoutError:
            pass

    remaining = max(0.0, deadline - asyncio.get_running_loop().time())
    if descendants:
        _, descendants = await asyncio.to_thread(
            wait_procs,
            descendants,
            remaining,
        )
    return descendants


async def _refresh_descendants(
    process: asyncio.subprocess.Process,
    descendants: list[psutil.Process],
    run_id: str | None,
    *,
    sweep_run_marker: bool,
) -> list[psutil.Process]:
    refreshed = _process_descendants(process.pid) if process.returncode is None else []
    for descendant in descendants:
        try:
            refreshed.extend(descendant.children(recursive=True))
        except _PROCESS_GONE:
            pass
    if sweep_run_marker or process.returncode not in (None, 0):
        refreshed.extend(
            await _processes_for_cli_run_async(
                run_id,
                exclude={os.getpid(), process.pid},
            )
        )
    return _merge_processes(descendants, refreshed)


async def _kill_asyncio_process_tree(
    process: asyncio.subprocess.Process,
    descendants: list[psutil.Process],
    run_id: str | None,
    *,
    sweep_run_marker: bool,
) -> None:
    descendants = await _refresh_descendants(
        process,
        descendants,
        run_id,
        sweep_run_marker=sweep_run_marker,
    )
    if process.returncode is None or descendants:
        logger.warning(
            "CLI process tree did not exit in grace; force-killing (pid=%s)",
            process.pid,
        )
        _signal_processes(descendants, force=True)
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass

    if process.returncode is None:
        try:
            await asyncio.wait_for(process.wait(), timeout=_FORCE_KILL_WAIT_SECONDS)
        except asyncio.TimeoutError:
            logger.error("CLI wrapper did not exit after force-kill (pid=%s)", process.pid)

    survivors: list[psutil.Process] = []
    if descendants:
        _, survivors = await asyncio.to_thread(
            wait_procs,
            descendants,
            _FORCE_KILL_WAIT_SECONDS,
        )

    # Close the fork-after-snapshot race for abnormal exits. Clean turns do not
    # sweep the marker: background servers intentionally launched by an agent
    # must survive a successful CLI wrapper exit.
    if sweep_run_marker or process.returncode not in (None, 0):
        late_descendants = await _processes_for_cli_run_async(
            run_id,
            exclude={os.getpid(), process.pid},
        )
        late_targets = _merge_processes(survivors, late_descendants)
        if late_targets:
            _signal_processes(late_targets, force=True)
            _, late_survivors = await asyncio.to_thread(
                wait_procs,
                late_targets,
                _FORCE_KILL_WAIT_SECONDS,
            )
            survivors = late_survivors

    if survivors:
        logger.error(
            "%d CLI descendant process(es) survived force-kill (pid=%s)",
            len(survivors),
            process.pid,
        )


async def terminate_asyncio_process_tree(
    process: asyncio.subprocess.Process,
    grace_seconds: float,
    *,
    force: bool = False,
    run_id: str | None = None,
) -> None:
    """Terminate an asyncio child and all descendants without racing waitpid.

    npm-installed CLIs are wrappers around native children. Killing only the
    wrapper can orphan the real worker, so descendants are captured before any
    signal. Asyncio exclusively waits on the direct child; psutil waits only on
    descendants. ``force=True`` skips SIGTERM because a passive grace already
    expired at the caller.
    """
    # Never resolve a completed asyncio child's bare PID through psutil: the OS
    # may already have reused it. The per-launch marker is safe to sweep because
    # it is unique and inherited by native/tool descendants.
    descendants = _process_descendants(process.pid) if process.returncode is None else []
    descendants = _merge_processes(
        descendants,
        await _processes_for_cli_run_async(
            run_id,
            exclude={os.getpid(), process.pid},
        ),
    )
    if process.returncode is not None and not descendants:
        return
    if not force:
        _signal_processes(descendants, force=False)
        if process.returncode is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
        deadline = asyncio.get_running_loop().time() + max(grace_seconds, 0.0)
        descendants = await _wait_for_asyncio_process_tree(process, descendants, deadline)

    # Always do the final marker sweep. A wrapper may handle SIGTERM, exit 0,
    # and reparent a native child that was not in the original tree snapshot.
    await _kill_asyncio_process_tree(
        process,
        descendants,
        run_id,
        sweep_run_marker=True,
    )


async def interrupt_then_terminate_asyncio_process_tree(
    process: asyncio.subprocess.Process,
    grace_seconds: float,
    *,
    run_id: str | None = None,
) -> bool:
    """SIGINT the root first, then run the standard tree teardown for survivors.

    SIGINT lets a CLI wind its turn down itself — record its own abort in its
    session store and reap its tool children — which keeps the vendor
    transcript coherent for resume. Descendants are snapshotted BEFORE the
    signal so a child reparented by the root's exit is still reachable even
    without a run-id marker. Anything alive after the grace (root or
    descendants) goes through the existing force-kill path — the same
    ``grace_seconds`` budget the plain teardown uses.

    Returns ``True`` when the root wound down on its own (already exited, or
    exited within the SIGINT grace before any force-kill was needed) — i.e. the
    CLI had the chance to record its own abort. ``False`` means the root ignored
    SIGINT and had to be force-killed, so it recorded nothing.
    """
    # Already exited before we signalled → it wound down on its own.
    wound_down_cleanly = process.returncode is not None
    descendants = _process_descendants(process.pid) if process.returncode is None else []
    if process.returncode is None:
        try:
            process.send_signal(signal.SIGINT)
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(process.wait(), timeout=max(grace_seconds, 0.0))
            wound_down_cleanly = True
        except asyncio.TimeoutError:
            logger.warning(
                "CLI root ignored SIGINT within grace; escalating to tree kill (pid=%s)",
                process.pid,
            )
    await _kill_asyncio_process_tree(
        process,
        descendants,
        run_id,
        sweep_run_marker=True,
    )
    return wound_down_cleanly


async def wait_for_asyncio_process_or_kill_tree(
    process: asyncio.subprocess.Process,
    grace_seconds: float,
    *,
    run_id: str | None = None,
) -> None:
    """Await a wrapper; clean exits preserve background tools, failures reap them."""
    if process.returncode == 0:
        return
    descendants = _process_descendants(process.pid) if process.returncode is None else []
    deadline = asyncio.get_running_loop().time() + max(grace_seconds, 0.0)
    if process.returncode is None:
        remaining = max(0.0, deadline - asyncio.get_running_loop().time())
        try:
            await asyncio.wait_for(process.wait(), timeout=remaining)
        except asyncio.TimeoutError:
            pass

    if process.returncode == 0:
        return
    if process.returncode is not None:
        descendants = _merge_processes(
            descendants,
            await _processes_for_cli_run_async(
                run_id,
                exclude={os.getpid(), process.pid},
            ),
        )
    if process.returncode is None or descendants:
        await _kill_asyncio_process_tree(
            process,
            descendants,
            run_id,
            sweep_run_marker=False,
        )


class WorkerSpawnError(RuntimeError):
    """A worker turn cannot spawn its CLI subprocess.

    Raised by the stream workers' ``_build_spawn`` when the vendor CLI is not
    installed (no harness capability discovered) or its executable cannot be
    resolved on the spawn PATH. Turn runners route it into the standard
    failure path — ``status=FAILED`` + the ``start_failure`` latch — via
    :func:`latch_spawn_failure` instead of leaving the process spinning.
    ``code`` names the verdict when the CLI is there but the spawn is refused
    for another reason (``MODEL_UNAVAILABLE``: the budget lacks the model size).
    """

    def __init__(self, worker_type: str, message: str, code: LaunchErrorCode | None = None) -> None:
        self.worker_type = worker_type
        self.code = code
        super().__init__(message)


# ─────────────────────────────────────────────────────────────────────────────
# WorkerExecutionInfo — small Pydantic record returned by Shell.launch()
# ─────────────────────────────────────────────────────────────────────────────


class WorkerExecutionInfo(BaseModel):
    """Info about a worker process launched via ``Shell.launch()``."""

    pid: int | None  # OS PID of the worker (None if not detected within timeout)
    name: str  # executable name, e.g. "claude"
    cmd: str | None  # first 200 chars of the shell command string
    started_at: str  # ISO timestamp


class AgenticProcessContextKey(StrEnum):
    """Internal ``AgenticProcess.context_data`` keys shared by drivers."""

    WORKER_STARTED_AT = "_worker_started_at"


#: How often a worker's exit is looked for once it may hold no pipe open.
_EXIT_WATCH_SECONDS = 0.2


async def worker_spawned(worker: Any, proc: "asyncio.subprocess.Process") -> None:
    """Right after a stream worker's CLI started, before it wrote anything.

    * Its output ends when it exits: a tool it left running can hold the pipe open, and a read
      waiting for EOF then never returns — the turn would stay ``working`` with no worker.
    * Who it is goes on the row now (``worker.on_spawn``, set by the turn runner), so a worker that
      dies before its first line is still found.
    """

    async def _eof_on_exit() -> None:
        # Not ``proc.wait()``: before Python 3.12 it returns only once every pipe closed — the very
        # thing a leftover tool prevents. The child watcher sets ``returncode`` at the exit itself.
        while proc.returncode is None:
            await asyncio.sleep(_EXIT_WATCH_SECONDS)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None and not stream.at_eof():
                stream.feed_eof()

    worker._exit_watch = asyncio.create_task(_eof_on_exit())
    if (on_spawn := getattr(worker, "on_spawn", None)) is not None:
        await on_spawn(proc.pid)


def apply_worker_env(env: dict[str, str], process: "AgenticProcess") -> dict[str, str]:
    """Stamp the standard worker environment — the ONE chokepoint every spawn
    path (PTY, driver headless, inline print-mode turn) calls.

    * ``FLOWPAD_EXECUTION_SCOPE`` — process identity, so worker `flow`
      commands (show/record/context/…) resolve their calling process.
    * ``FLOWPAD_PYTHON`` — the interpreter that can ``import flow_sdk``, named
      outright so a worker never has to resolve one. Skills that run Flowpad's
      own Python (e.g. flow-diagnose's ``report.py``) cannot use ``uv run``:
      uv ignores PATH and resolves an environment by walking up from the
      working directory, which for a worker is a user workspace with no
      Flowpad in it. Nor can they use bare ``python``/``python3`` — the
      capability bin folder is prepended AFTER our PATH pin at spawn time
      (see :meth:`AgenticProcess.start_pty` and
      :func:`build_worker_spawn_env`), so the name can resolve to an unrelated
      interpreter, and a Windows venv ships no ``python3.exe`` at all. An
      absolute path is the only form immune to both.
    * ``PATH`` — pinned to this backend's `flow` CLI (version-skew guard,
      see :func:`flow_cli_env_path`).
    * ``CLAUDE_CONFIG_DIR`` — for explicitly configured Claude roots, pinned
      to the same canonical root Flowpad uses for transcript discovery. The
      native default stays unset because Claude keeps ``~/.claude.json`` beside
      its default ``~/.claude/`` transcript directory.

    * ``FLOWPAD_INVOCATION_ID`` / ``FLOWPAD_PARENT_CALL_ID`` — the FlowCall run
      that spawned this worker (``context_data`` ``invocation_id`` / ``call_id``),
      so its calls join that run's trace.

    ``setdefault`` semantics for the scope (an explicit override wins);
    mutates and returns ``env``.

    The interpreter is assigned rather than ``setdefault``-ed on purpose: it is
    derived machine state, not launch config, and its value moves whenever the
    install does (upgrade, reinstall). A stale one persisted in a process's
    ``cli_config["env_vars"]`` would silently point workers at an interpreter
    that no longer exists — the same failure this var was added to remove. Same
    reasoning as ``FLOW_INSTANCE`` below.
    """
    import json as _json  # noqa: PLC0415

    env.setdefault(
        "FLOWPAD_EXECUTION_SCOPE",
        _json.dumps([{"type": process.get_type(), "id": process.id}]),
    )
    # FLOWPAD-2112: the worker-only signal the self-protection gate reads. Set HERE (the one spawn
    # chokepoint) and nowhere else, so it marks a worker and everything under it — never the FlowPad
    # desktop terminal, which does not pass through this function. Assigned, not setdefault-ed: it is
    # not launch config a caller may override.
    from flow_sdk.utils.environment import WORKER_ENV  # noqa: PLC0415

    env[WORKER_ENV] = "1"
    # Whose worker this is, inherited by every tool it runs, even one in its own OS session: what
    # ``worker_identity.kill_session`` finds a dead worker's leftover tools by.
    from flow_sdk.builtin.agentic_process.worker_identity import MARKER_ENV  # noqa: PLC0415

    env[MARKER_ENV] = process.id
    env["FLOWPAD_PYTHON"] = sys.executable
    # The FlowCall run this worker serves (``runner._agent`` / a process call stamp it on
    # ``context_data``): its own `flow op run` calls join that run, under the call that spawned it.
    # From the process row, never inherited: a worker no call spawned is a root of its own.
    from flow_sdk.api.api_types.identifier import is_valid_entity_id  # noqa: PLC0415
    from flow_sdk.utils.environment import INVOCATION_ENV, PARENT_CALL_ENV  # noqa: PLC0415

    context = getattr(process, "context_data", None) or {}
    for key, name in (("invocation_id", INVOCATION_ENV), ("call_id", PARENT_CALL_ENV)):
        if is_valid_entity_id(str(context.get(key) or "")):
            env[name] = str(context[key])
        else:
            env.pop(name, None)
    # `$FLOWPAD_FLOW` (this install's `flow`) and `FLOW_INSTANCE`, the pair a step's completion
    # check runs with (`flow_env`): an agent handed that check as its bar must be able to run the
    # same command, or it is told "done when this exits 0" about a command it cannot execute.
    from flow_sdk.core.compute.exec import flow_env  # noqa: PLC0415

    env.update(flow_env())
    if process.driver.name == "claude":
        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415
        from flow_sdk.instance_settings.base_settings import (  # noqa: PLC0415
            ENV_CLAUDE_CONFIG_DIR,
            _canonical_lexical_path,
            pinned_claude_config_dir,
        )

        claude_home = get_instance_settings().claude_home
        worker_override = env.get(ENV_CLAUDE_CONFIG_DIR)
        if worker_override is not None:
            worker_home = _canonical_lexical_path(worker_override)
            if worker_home != claude_home:
                raise ValueError(
                    f"Claude worker {ENV_CLAUDE_CONFIG_DIR} must match Flowpad's configured Claude home "
                    f"(got {worker_home} and {claude_home})"
                )
        pinned = pinned_claude_config_dir(claude_home, worker_override)
        if pinned is not None:
            env[ENV_CLAUDE_CONFIG_DIR] = str(pinned)
        else:
            env.pop(ENV_CLAUDE_CONFIG_DIR, None)
    for key, configured_root in getattr(process.driver, "session_store_env", {}).items():
        supplied = env.get(key)
        if supplied and Path(supplied).expanduser().resolve() != Path(configured_root).resolve():
            raise ValueError(f"Worker {key} must match Flowpad's configured session store")
        env[key] = configured_root
    if (getattr(process, "context_data", None) or {}).get("compute_op"):
        # An install step's agent (a compute op's agent rung) answers "is X installed?" by what
        # its shell finds, and the caller re-checks from a shell with NO Flowpad on PATH. Pinned
        # first, this backend's venv bin dir hands the agent Flowpad's own `python` — on a box
        # with no Python it reported "already installed" and never installed anything. So the
        # agent sees the machine the check sees. It still has `flow` via the user's install.
        # The marker carries the decision to the spawn step, which re-inserts the harness's own
        # bin folder — for deepagents that folder IS this venv's (see `hide_flowpad_interpreter`).
        env[HIDE_FLOWPAD_PYTHON_ENV] = "1"
        env["PATH"] = path_without_flowpad_interpreter(env.get("PATH", os.environ.get("PATH", "")))
    else:
        pinned = flow_cli_env_path(env.get("PATH"))
        if pinned:
            env["PATH"] = pinned
            if process.driver.name == "claude" and sys.platform != "win32":
                env.setdefault(CLAUDE_ENV_FILE, _claude_shell_env_file())
    return env


#: Names a file Claude Code runs before each shell command.
CLAUDE_ENV_FILE = "CLAUDE_ENV_FILE"


def _claude_shell_env_file() -> str:
    """The file that keeps the ``flow`` pin in Claude's own shell; codex has its ``_shell_path_flags``.

    Claude saves the person's shell once, with the PATH it was started with, and runs each command in that copy. When
    saving takes over 10 s (a busy machine), it runs them in a login shell instead: the profile puts its folders in
    front of the pin, and ``flow`` is the installed release (2026-12-25: an agent could not hang up a call).

    A file this backend was itself started with runs first: the person's own, or that of the Flowpad whose session
    launched this one.
    """
    from flow_sdk.capsules.atomic import atomic_write  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    path = Path(get_instance_settings().instance_dir) / "claude_shell_env.sh"
    pin = f'export PATH={shlex.quote(str(Path(sys.executable).parent))}:"$PATH"\n'
    outer = os.environ.get(CLAUDE_ENV_FILE)
    first = f"[ -f {shlex.quote(outer)} ] && . {shlex.quote(outer)}\n" if outer and outer != str(path) else ""
    atomic_write(path, (first + pin).encode())
    return str(path)


#: Set by :func:`apply_worker_env` on a worker that must not see Flowpad's own interpreter; read
#: by the spawn steps, which only get the env, not the process.
HIDE_FLOWPAD_PYTHON_ENV = "FLOWPAD_HIDE_OWN_PYTHON"


def hide_flowpad_interpreter(env: dict[str, str]) -> dict[str, str]:
    """Drop this backend's interpreter dirs from ``env["PATH"]`` when the worker asked for it.

    Called AFTER a spawn step puts the harness's bin folder first. For every harness but one
    that folder is the vendor's own (npm, ~/.local/bin) and is kept. For deepagents it is this
    venv's bin dir — the harness runs in-process — and re-adding it would hand an install
    agent Flowpad's `python` again. deepagents spawns by absolute interpreter path
    (``deepagents/cli.py``), so nothing needs that dir on PATH to start. Mutates and returns.
    """
    if env.get(HIDE_FLOWPAD_PYTHON_ENV) == "1" and "PATH" in env:
        env["PATH"] = path_without_flowpad_interpreter(env["PATH"])
    return env


def path_without_flowpad_interpreter(path: str | None) -> str:
    """*path* minus every directory that holds the interpreter this backend runs on.

    That is the venv's bin dir (``python``, ``pip``, every console script of the backend's own
    dependencies) and the base interpreter it was built from. Entries are compared the way the
    OS compares them — case-insensitively on Windows — so a differently-cased copy still goes.
    """
    exe = Path(sys.executable)
    base = Path(sys.base_prefix)
    own = {exe.parent, base, base / "Scripts", base / "bin", Path(sys.prefix) / "Scripts", Path(sys.prefix) / "bin"}
    drop = {os.path.normcase(os.path.normpath(str(d))) for d in own}
    kept = [p for p in (path or "").split(os.pathsep) if p and os.path.normcase(os.path.normpath(p)) not in drop]
    return os.pathsep.join(kept)


async def resolve_worker_language(process: "AgenticProcess") -> str | None:
    """English name of the language this worker must reply in, or ``None``.

    Read from the owning project's ``locale`` — the value the footer language
    selector already writes and that already travels with a shared project.
    ``None`` (unset, or English) leaves the worker on its default behaviour of
    inferring the language from the conversation. That default is what drifts to
    English mid-session; naming the language outright is the fix.

    Resolution only. The ``# Language`` text reaches every worker, on every turn
    path, as the ``LANGUAGE`` layer of ``system_prompt.compose_layers`` — the same
    channel as every other standing instruction.
    """
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.i18n.supported_locales import language_name  # noqa: PLC0415

    # Every turn path runs ``get_project()`` first, which stashes the locale from its
    # own project fetch — so a turn costs no second lookup. A bare call still resolves.
    if "_project_locale" in getattr(process, "__dict__", {}):
        locale = process.__dict__["_project_locale"]
    else:
        project_id = getattr(process, "project_id", None)
        if not project_id:
            return None
        try:
            project = await Project.get_by_id(project_id)
        except Exception:
            logger.debug("language: project lookup failed", exc_info=True)
            return None
        locale = getattr(project, "locale", None) if project else None
    name = language_name(locale)
    if name:
        logger.debug("[lang] process=%s locale=%s language=%s", process.id, locale, name)
    return name


async def _process_project(process: "AgenticProcess"):
    """The process's project: its ``project_id``, else the project above it; None when there is none."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    project = None
    project_id = getattr(process, "project_id", None)
    if project_id:
        project = await Project.get_by_id(project_id)
    if project is None:
        try:
            project = await Project.get_ancestor(process.typeid)
        except Exception:
            project = None
    return project


async def credentials_prompt_block(process: "AgenticProcess") -> str | None:
    """The "Credentials:" block a worker's system-prompt file carries: ``flow credentials list`` for the
    process's project — names, variables, available — and where the values are (this machine's environment).
    None when the project declares no credential. Never a value."""
    from flow_sdk.builtin.credential_listing import listing, prompt_block  # noqa: PLC0415
    from flow_sdk.builtin.credential_status import credentials_status  # noqa: PLC0415

    project = await _process_project(process)
    if project is None:
        return None
    try:
        status = await credentials_status(project, str(getattr(process, "deployment_id", "") or ""), sign_ins=False)
    except Exception:
        logger.exception("AgenticProcess %s: could not list the project's credentials", process.id)
        return None
    return prompt_block(listing(status.model_dump(mode="json"), scope="project"))


def shell_secret_env(command_env: dict[str, str], resolved_env: dict[str, str]) -> dict[str, str]:
    """Keep final auth overrides in the transient shell, not in its later command exports."""
    injected = {key: value for key, value in resolved_env.items() if command_env.get(key) != value}
    for key in injected:
        command_env.pop(key, None)
    return injected


async def apply_worker_secret_env(env: dict[str, str], process: "AgenticProcess") -> dict[str, str]:
    """Resolve declared credentials (user scope + the process's project) into
    this transient worker env.

    This must only be called on spawn-time env dicts. It must not mutate
    AgentOptions.env_vars because those are persisted and rendered.
    """
    from flow_sdk.builtin.mcp_credentials import apply_credential_env  # noqa: PLC0415
    from flow_sdk.request_context.calling_process import called_by  # noqa: PLC0415

    process.__dict__["_spawn_api_auth"] = None  # Failed/not-yet-bound, never reuse an older launch.
    process.resolved_llm_endpoint_typeid = None
    process.resolved_model_slug = None
    project = await _process_project(process)

    # Node attachment gates the worker too, not only the connector's commands.
    # None = nothing curated on this node, i.e. every declared variable. With no
    # project, only user-scope credentials apply. Values come from where the process's
    # Deployment keeps them, else this computer. An explicitly-set env var wins —
    # except one an MCP server's ``${VAR}`` names: its credential (vault first) is
    # the authority there. The CLI expands ``${VAR}``; no config file gets a value.
    if not (process.cli_config or {}).get("ignore_user_env"):
        with called_by(process.id):  # a sealed vault says this session waits for it
            await apply_credential_env(env, project, process=process)

    # API-key auth (harness in "api" mode): inject the provider env block + key.
    # Lazy import avoids a cycle with the driver registry. This wins over device
    # creds by design; the key lands only in this transient spawn env.
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import resolve_worker_api_auth
    from flow_sdk.builtin.agentic_process.cli_drivers.credential_artifacts import materialize

    try:
        if "_prepared_api_auth" in process.__dict__:
            api_auth = process.__dict__.pop("_prepared_api_auth")
        else:
            api_auth = await resolve_worker_api_auth(process, include_device=True)
    except WorkerSpawnError:
        await process.save()
        raise
    if api_auth is not None:
        process.__dict__["_spawn_api_auth"] = api_auth
        for key, value in api_auth.env.items():
            env[key] = value
        if api_auth.credential_artifact is not None:
            env.update(materialize(process, api_auth.credential_artifact))
        # Stamp what actually resolved — the tier ('sm'/'md'/'lg') or a models_allow fallback
        # both collapse into one concrete slug here, and this is the one place that slug is
        # known. Skipped when unchanged so a restart on an unmodified spawn writes nothing.
        if api_auth.endpoint_typeid:
            process.resolved_llm_endpoint_typeid = api_auth.endpoint_typeid
            process.resolved_model_slug = api_auth.model_slug
            if api_auth.source_notice:
                process.source_notice = api_auth.source_notice
            try:
                await process.save()
            except Exception:
                logger.exception("AgenticProcess %s: failed to persist resolved_model_slug", process.id)
    return env


def flow_cli_env_path(existing_path: str | None = None) -> str | None:
    """PATH value that pins the worker's ``flow`` CLI to THIS backend's install.

    Workers shell out to ``flow`` (navigate/show/record/…). Resolved from the
    inherited PATH, that is typically the globally installed release
    (``~/.local/bin/flow``), which may predate CLI verbs this backend serves —
    version skew that silently breaks worker↔backend contracts. The backend's
    own venv bin dir (``sys.executable``'s directory) carries the matching
    ``flow``; prepend it so the worker always runs the same CLI version as the
    backend that spawned it. Returns None when no ``flow`` sits next to the
    interpreter (e.g. system python) — callers skip the override then.
    """
    bin_dir = Path(sys.executable).parent
    exe = "flow.exe" if sys.platform == "win32" else "flow"
    if not (bin_dir / exe).exists():
        return None
    base = existing_path if existing_path is not None else os.environ.get("PATH", "")
    if str(bin_dir) == (base.split(os.pathsep, 1)[0] if base else ""):
        return base  # already first — idempotent across restarts
    return f"{bin_dir}{os.pathsep}{base}" if base else str(bin_dir)


# ─────────────────────────────────────────────────────────────────────────────
# ProcessHookRuntime / AgenticContext — launch context handed to workers
# ─────────────────────────────────────────────────────────────────────────────


class ProcessHookRuntime(BaseModel):
    """Immutable, launch-only artifacts prepared from persisted hook intent."""

    model_config = ConfigDict(frozen=True)

    plugin_dirs: tuple[str, ...] = ()
    config_overrides: tuple[tuple[str, Any], ...] = ()
    bypass_hook_trust: bool = False


class ProcessMcpRuntime(BaseModel):
    """Immutable, launch-only artifacts prepared from persisted MCP intent.

    Sibling of ``ProcessHookRuntime``. Every field here is a RENDERED form
    (a serialized JSON string, ``-c`` pairs, a config fragment) and therefore
    launch-only: none of it reaches ``AgentOptions.to_json()``, so a change of
    rendering can never churn ``last_started_hash``. The *intent* that does move
    the restart hash is the spec list itself, via ``mcp_projection.mcp_snapshot``.

    The union-of-vendors shape mirrors ``ProcessHookRuntime`` (whose
    ``plugin_dirs`` serve claude/copilot while ``config_overrides`` serve codex):
    each driver fills only the fields its own channel reads.
    """

    model_config = ConfigDict(frozen=True)

    #: claude ``--mcp-config`` / copilot ``--additional-mcp-config`` — both take
    #: a JSON STRING, so no file is written for either.
    mcp_config_json: str = ""
    #: codex ``-c`` pairs; appended to the hook overrides on the same option.
    config_overrides: tuple[tuple[str, Any], ...] = ()
    #: opencode's ``mcp`` config key.
    config_fragment: dict[str, Any] = Field(default_factory=dict)
    #: claude ``--strict-mcp-config``. Off only when Flowpad's own ``browser`` server is
    #: the whole set: the session adds it to the user's servers rather than replacing them.
    strict: bool = True


class AgenticContext(BaseModel):
    """Execution context for a single worker turn."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        arbitrary_types_allowed=True,
    )

    compute_node: ComputeNode | None = None
    compute_node_id: str | None = None

    instructions: str | None = None
    workdir: str | None = None
    env_vars: dict[str, str] = Field(default_factory=dict)

    model: str | None = None
    #: Concrete model selected by the token-source binding, not an unbound CLI preference.
    bound_model: str | None = None
    max_thinking_tokens: int = 1024
    permission_mode: str = "bypassPermissions"
    #: The agent's ``ignore_user_instructions``: the harness leaves the machine owner's instruction files out.
    ignore_user_instructions: bool = False
    #: The agent's ``ignore_user_env``: the worker gets no stored credential and none of the backend's environment.
    ignore_user_env: bool = False
    #: The agent's ``disallowed_tools`` (Claude-shaped: ``Write``, ``Bash(rm -rf:*)``), for a harness that
    #: enforces them itself rather than through a CLI flag built elsewhere.
    disallowed_tools: list[str] = Field(default_factory=list)
    #: The agent's ``allowed_tools``: under ``permission_mode`` ``dontAsk``, all the worker may use.
    allowed_tools: list[str] = Field(default_factory=list)
    #: ``opencode.json`` ``provider`` fragment for a turn spending a hub LLMEndpoint. It rides the
    #: CONTEXT because opencode is configured by file and two different prompt paths generate that
    #: file; putting it anywhere else lets them disagree about what is in it.
    provider_options: dict[str, dict] = Field(default_factory=dict)

    amd_support: bool = False
    stack_frame: dict[str, Any] | None = None
    tracing: bool = False

    resume_session_id: str | None = None
    fork_session: bool = False

    # Pre-assigned session id — when set, the worker passes ``--session-id``
    # to the CLI for fresh runs (no ``--resume``). Lets callers reserve a
    # session id before the worker starts so transcript discovery doesn't
    # have to wait for the first ``system:init`` event.
    session_id: str | None = None

    # Reasoning-effort override for the parent CLI ("low"/"medium"/"high"/...).
    # Claude and Copilot use --effort. Codex uses a process-local config override.
    effort: str | None = None

    # Extra directories to mount via the worker's add-dir mechanism (currently
    # Claude's ``--add-dir``). Drivers populate this from process configuration
    # so print-mode workers see the same skill/agent surface as PTY-mode runs.
    add_dirs: list[str] = Field(default_factory=list)
    # Prepared process-local plugins. Runtime-only: never persisted or hashed.
    plugin_dirs: list[str] = Field(default_factory=list)
    system_prompt_file: str | None = None
    #: An agent's conversation: its instructions are the agent's definition NOW, which an upgrade changes midway.
    follows_definition: bool = False
    developer_instructions: str | None = None
    custom_instruction_dirs: list[str] = Field(default_factory=list)
    # Tool patterns the worker may never run — its agent's ``disallowed_tools``, from ``cli_config``.
    # Honoured by Claude (``--disallowedTools``); ignored by vendors without a deny list.
    disallowed_tools: list[str] = Field(default_factory=list)

    # Extra `-c key=val` config overrides for API-key auth (currently codex's
    # OpenRouter provider block). Derived per-spawn from the harness Capability,
    # so — like fork/resume — excluded from the restart hash. Same name as
    # CodexAgentOptions.extra_config_overrides so apply_api_model_to_options can
    # stamp either object.
    extra_config_overrides: list[tuple[str, Any]] = Field(default_factory=list)
    # Rendered per-process MCP config for this launch. Vendor-neutral carrier:
    # claude/copilot read ``mcp_config_json``, codex takes its servers through
    # ``extra_config_overrides`` above, and opencode reads
    # ``mcp_config_fragment`` into its generated config. Re-derived on every
    # spawn, so — like plugin_dirs — never persisted or hashed.
    mcp_config_json: str = ""
    mcp_config_fragment: dict[str, Any] = Field(default_factory=dict)
    # ``--strict-mcp-config`` and ``--chrome`` for this launch — the session's browser
    # (``browser_choice``). Re-derived every spawn, never persisted.
    mcp_strict: bool = True
    browser_extension: bool = False
    # One-launch acknowledgement for CLIs that gate dynamically supplied hooks
    # behind an explicit trust flag (currently Codex). Never persisted.
    bypass_hook_trust: bool = False

    @classmethod
    def from_cli_config(cls, cli_config: Mapping[str, Any], **turn: Any) -> "AgenticContext":
        """Copy shared launch options, leaving omitted fields at their context defaults."""
        for key in ("model", "effort", "permission_mode", "ignore_user_env"):
            if key in cli_config:
                turn.setdefault(key, cli_config[key])
        return cls(**turn)

    @model_validator(mode="after")
    def set_defaults(self) -> "AgenticContext":
        if self.workdir is None:
            self.workdir = str(Path.cwd())
        if self.compute_node is not None and self.compute_node_id is None:
            self.compute_node_id = self.compute_node.id
        return self

    def to_persistable_dict(self) -> dict[str, Any]:
        data = self.model_dump(
            exclude={
                "compute_node",
                "stack_frame",
                "plugin_dirs",
                "extra_config_overrides",
                "bypass_hook_trust",
                "mcp_config_json",
                "mcp_config_fragment",
                "mcp_strict",
                "browser_extension",
                # Resolved per turn from the process's endpoint; persisting it would let a
                # stale baseURL outlive the binding it came from.
                "provider_options",
                "bound_model",
            }
        )
        if self.compute_node is not None:
            data["compute_node_id"] = self.compute_node.id
        return data


# ─────────────────────────────────────────────────────────────────────────────
# AgenticWorker — ABC for the per-turn subprocess wrapper
# ─────────────────────────────────────────────────────────────────────────────


class AgenticWorker(ABC):
    """Minimal worker interface for agentic execution.

    Workers implement ``execute(prompt, context)`` to stream FlowData chunks.
    Optional methods (``pause``, ``resume``, ``inject``, ``close_session``,
    ``get_session_id``, ``manages_history``) are no-ops by default; concrete
    workers override what makes sense for their CLI.
    """

    def turn_failure(self):  # (LaunchError, evidence) a turn ended with — taken once per turn; None by default
        return None

    def turn_succeeded(self) -> bool:  # the turn just ended answered without error; False when unknown
        return False

    #: The process-local JSONL tee this worker writes, when it keeps one.
    #: Declared here (not just on the workers that have one) so callers can ask
    #: every worker without a hasattr dance — claude has no tee and leaves it
    #: None, which is an answer, not a missing attribute.
    transcript_path: Path | None = None

    @abstractmethod
    async def execute(
        self,
        prompt: str,
        context: AgenticContext,
    ) -> AsyncIterator[FlowData]:
        """Execute prompt and stream FlowData responses."""
        raise NotImplementedError

    def pause(self) -> None:
        pass

    def resume(self) -> None:
        pass

    async def inject(self, message: str) -> None:
        pass

    async def close_session(self) -> None:
        pass

    def get_session_id(self) -> str | None:
        return None

    def get_history(self) -> list[FlowData] | None:
        return None

    def set_history(self, history: list[FlowData]) -> None:
        pass

    def manages_history(self) -> bool:
        return False

    @property
    def cancelled_gracefully(self) -> bool:
        """True when ``close_session()`` stopped the turn via the vendor's own
        cancellation channel (so the vendor recorded its own abort in its
        session store). The cancel choke point skips the flowpad abort sidecar
        marker in that case — a marker would replay as a duplicate
        turn-terminated STATUS. Kill-based cancels leave this False."""
        return False


# ─────────────────────────────────────────────────────────────────────────────
# AgentOptions — cross-platform shell command builder
# ─────────────────────────────────────────────────────────────────────────────


class AgentOptions:
    """Base class for worker CLI commands.

    Converts a structured configuration into a shell command string suitable
    for PTY injection. Subclasses declare ``EXECUTABLE`` and override
    ``_emit_flags()`` to provide their raw CLI arguments.

    Model **tier** resolution lives here, once: ``self.model`` keeps the raw
    persisted intent (``sm``/``md``/``lg`` or a concrete model), while
    ``self.resolved_model`` applies this class's ``MODEL_TIERS`` map for the
    worker command. A subclass declares its own ``MODEL_TIERS``. A concrete
    model name is always passed through.
    """

    # Native aliases. Other tiers must be resolved by the source binding before emission.
    MODEL_TIERS: Mapping[str, str | None] = VENDOR_DEFAULT_TIERS

    # ── Vendor spec (declarative; overridden per worker) ─────────────────────
    # The bare executable name (claude/codex/copilot). ``_resolve_binary`` may
    # refine it (e.g. claude resolves via ``shutil.which``).
    EXECUTABLE: str = ""
    # Where the per-turn prompt is delivered: 'argv' (claude, ``-- <text>``) or
    # 'stdin' (codex/copilot pipe it). Drives both ``cli_cmd`` and ``stdin_text``.
    PROMPT_CHANNEL: str = "argv"
    # The flag a vendor reads its system-prompt FILE from (``system_prompt.render``
    # projected by ``prepare_instruction_assets``), or None when it reaches the
    # text another way (developer_instructions / custom dirs / generated config).
    SYSTEM_PROMPT_FILE_FLAG: str | None = None
    # How this worker renders the session's browser (``browser_choice``) — CLI switches only,
    # declared per worker. None: the worker has no such switch (a browser that rides one is
    # not for this worker; the MCP set is additive).
    EXTENSION_FLAG: str | None = None
    #: The browser extension's store id — to find the browser profiles it is installed in.
    EXTENSION_ID: str | None = None
    STRICT_MCP_FLAG: str | None = None
    # Stamped per launch: drive the user's browser through the extension; keep the MCP set strict.
    browser_extension: bool = False
    mcp_strict: bool = True

    def extension_flags(self, extension: bool = False) -> list[str]:
        """The extension switch, when this worker declares one and the launch wants it."""
        return [self.EXTENSION_FLAG] if (self.browser_extension or extension) and self.EXTENSION_FLAG else []

    def strict_mcp_flags(self) -> list[str]:
        """The strict-MCP switch, when this worker declares one and the launch's set is strict."""
        return [self.STRICT_MCP_FLAG] if self.mcp_config_json and self.mcp_strict and self.STRICT_MCP_FLAG else []

    def __init__(
        self,
        workdir: str | None = None,
        env_vars: dict[str, str] | None = None,
    ) -> None:
        self.workdir: str | None = workdir
        self.env_vars: dict[str, str] = dict(env_vars or {})
        # Source history for providers that support native session forks.
        self.fork_session_id: str | None = None
        # Launch-time system-prompt file (``apply_instruction_assets``); derived
        # state — not a ctor param, not serialized, so restart hashing is unaffected.
        self.system_prompt_file: str | None = None
        # Rendered per-process MCP for this launch — see ``ProcessMcpRuntime``
        # for why it is launch-only. On the base so every vendor can be stamped
        # without a hasattr dance, though each reads only its own channel's field.
        self.mcp_config_json: str = ""
        self.mcp_config_fragment: dict[str, Any] = {}

    def configure_fork(self, source_session_id: str) -> None:
        """Set provider-specific launch intent without reusing the parent's identity."""
        raise NotImplementedError(f"{self.WORKER_TYPE} does not support session forks")

    @property
    def model(self) -> str | None:
        return getattr(self, "_model", None)

    @model.setter
    def model(self, value: str | None) -> None:
        self._model = value

    @property
    def resolved_model(self) -> str | None:
        # Resolve only for command emission. ``model`` itself stays the raw
        # AP/cli_config value so the UI can reflect and save portable tiers.
        from flow_sdk.builtin.agentic_process.model_tiers import resolve_model_tier

        return resolve_model_tier(self.MODEL_TIERS, self.model)

    def add_env(self, key: str, value: str) -> None:
        self.env_vars[key] = value

    def prepare_launch(self, workdir: "str | None", dependency_dirs: "Sequence[str]" = ()) -> None:
        """Adjust this argv for a real launch in ``workdir`` (a check the pure argv must not make). No-op here."""

    def apply_instruction_assets(self, assets: "Any") -> None:
        """Route FlowPad's generated instruction/skill assets into this argv.

        The one seam for "how does a vendor receive system instructions".
        The default covers every vendor that reads them off the filesystem via
        a directory flag (``--add-dir`` / custom-instruction dirs) plus a
        system-prompt file. A vendor with a different channel — opencode reaches
        them only through a generated config file — overrides this instead of
        the shared caller growing another ``hasattr`` arm.
        """
        if hasattr(self, "add_dirs"):
            add_dirs = list(getattr(self, "add_dirs", []) or [])
            assets_path = str(assets.assets_dir)
            if assets_path not in add_dirs:
                add_dirs.append(assets_path)
                self.add_dirs = add_dirs
        # None when the process has assets but no instruction text; the MOUNT
        # above still applies. See ``SystemInstructionAssets``.
        self.system_prompt_file = assets.system_prompt_file
        if hasattr(self, "developer_instructions"):
            self.developer_instructions = assets.instructions
        if hasattr(self, "custom_instruction_dirs"):
            self.custom_instruction_dirs = [str(assets.assets_dir)]
            if hasattr(self, "no_custom_instructions"):
                self.no_custom_instructions = False

    def apply_process_mcp(self, runtime: "ProcessMcpRuntime", process_id: str = "") -> None:
        """Route a rendered ``ProcessMcpRuntime`` into this argv.

        The MCP counterpart of ``apply_instruction_assets`` — one seam, owned by
        the argv class. The default stamps every field and appends codex's
        ``-c`` pairs to whatever the hook projection already put there; opencode
        overrides it because its channel is a generated file, not argv.
        """
        self.mcp_config_json = runtime.mcp_config_json
        self.mcp_strict = runtime.strict
        self.mcp_config_fragment = dict(runtime.config_fragment)
        if runtime.config_overrides:
            self.extra_config_overrides = [
                *(getattr(self, "extra_config_overrides", None) or []),
                *runtime.config_overrides,
            ]

    # ── Unified arg construction (argv is canonical; shell is derived) ───────

    def _resolve_binary(self) -> list[str]:
        """argv prefix — ``[EXECUTABLE]`` by default. A list so a vendor can wrap
        the binary (e.g. claude on win32 → ``[comspec, "/c", path]``); claude also
        resolves the real path via ``shutil.which``."""
        return [self.EXECUTABLE]

    def _emit_flags(self) -> list[str]:
        """Vendor hook: every argv token AFTER the binary, EXCEPT the per-turn
        instruction (placed by ``cli_cmd`` per ``PROMPT_CHANNEL``) and the
        system-prompt file (placed per ``SYSTEM_PROMPT_FILE_FLAG``). This is the
        ONLY arg builder a vendor writes — the shell string is derived from it."""
        raise NotImplementedError

    def cli_cmd(self, instruction: str | None = None) -> list[str]:
        """Canonical argv. The single source of truth; the shell string and the
        spawn tuple both derive from this."""
        argv: list[str] = [*self._resolve_binary(), *self._emit_flags()]
        if self.system_prompt_file and self.SYSTEM_PROMPT_FILE_FLAG:
            argv.extend([self.SYSTEM_PROMPT_FILE_FLAG, self.system_prompt_file])
        if self.PROMPT_CHANNEL == "argv" and instruction:
            argv.extend(["--", instruction])
        return argv

    def stdin_text(self, instruction: str | None = None) -> str | None:
        """The text to pipe to the worker's stdin, or None for argv-channel
        vendors. Only the user turn — standing instructions never ride the
        prompt body (see ``system_prompt``)."""
        if self.PROMPT_CHANNEL != "stdin":
            return None
        return instruction or ""

    def to_spawn(self, instruction: str | None = None) -> tuple[list[str], dict[str, str], str | None]:
        """The one IO contract a worker needs: (argv, env, stdin|None)."""
        return (
            self.cli_cmd(instruction=instruction),
            dict(self.env_vars),
            self.stdin_text(instruction),
        )

    def to_spawn_args(self, instruction: str | None = None) -> tuple[list[str], dict[str, str]]:
        """Back-compat (argv, env) accessor — the prompt rides whichever channel
        ``PROMPT_CHANNEL`` declares."""
        return self.cli_cmd(instruction=instruction), dict(self.env_vars)

    def to_shell_string(self, instruction: str | None = None) -> str:
        return self._render_shell_string(sys.platform, instruction)

    # ── Serialisation (declarative) ─────────────────────────────────────────
    #
    # ``to_json`` is a WIRE FORMAT: AgenticProcess.last_started_hash is an md5
    # over it, so a renamed key or a changed value type invalidates every stored
    # restart snapshot. Each subclass therefore declares only WHAT is on the
    # wire (``SERIALIZED_FIELDS`` + ``WORKER_TYPE``) and how a raw value is
    # normalised on the way back in (``_COERCE``); the mechanics live here once.
    #
    # Fields absent from ``data`` are NOT passed to the constructor, so a missing
    # key falls through to the constructor default — the single place a default
    # is written down.

    #: Attribute names serialized on top of ``workdir``/``env_vars``.
    SERIALIZED_FIELDS: tuple[str, ...] = ()
    #: Fields written only when set (non-empty). A field added to SERIALIZED_FIELDS lands on every
    #: process's ``cli_config`` and changes every stored restart hash; a sparse one changes only
    #: the processes that use it.
    SPARSE_FIELDS: tuple[str, ...] = ()
    #: Value of the ``worker_type`` discriminator; "" ⇒ omitted (base only).
    WORKER_TYPE: str = ""
    #: field name → callable applied to a PRESENT value when reading.
    _COERCE: "dict[str, Callable[[Any], Any]]" = {}

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "workdir": self.workdir,
            "env_vars": self.env_vars,
        }
        if self.WORKER_TYPE:
            data["worker_type"] = self.WORKER_TYPE
        for name in self.SERIALIZED_FIELDS:
            data[name] = getattr(self, name)
        for name in self.SPARSE_FIELDS:
            if value := getattr(self, name):
                data[name] = value
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "AgentOptions":
        kwargs: dict[str, Any] = {}
        for name in ("workdir", "env_vars", *cls.SERIALIZED_FIELDS, *cls.SPARSE_FIELDS):
            if name not in data:
                continue
            coerce = cls._COERCE.get(name)
            kwargs[name] = coerce(data[name]) if coerce is not None else data[name]
        return cls(**kwargs)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, AgentOptions):
            return NotImplemented
        return self.to_json() == other.to_json()

    def _build_worker_args(self) -> list[str]:
        """Raw worker argv without the instruction or resolved binary path.

        ``Shell`` reads ``args[0]`` as the worker name. Shell quoting happens
        later in :meth:`_render_shell_string`, exactly once per argv value.
        """
        return [self.EXECUTABLE, *self._emit_flags()]

    def _render_shell_string(self, platform: str, instruction: str | None) -> str:
        """Render raw worker argv for the target shell platform."""
        args = [quote_shell_arg(arg, platform) for arg in self._build_worker_args()]
        for sk in getattr(self, "skill_names", []):
            args.append(f"# skill={quote_shell_arg(sk, platform)}")
        if platform == "win32":
            return self._build_win32(args, instruction)
        return self._build_posix(args, instruction)

    def _build_posix(self, args: list[str], instruction: str | None) -> str:
        workdir = self.workdir or "."
        cd_part = f"cd {quote_shell_arg(workdir, 'linux')}"
        env_part = " ".join(f"{k}={quote_shell_arg(v, 'linux')}" for k, v in self.env_vars.items())
        cmd = f"{cd_part} && {env_part} {' '.join(args)}" if env_part else f"{cd_part} && {' '.join(args)}"
        if instruction:
            escaped = instruction.replace("\\", "\\\\").replace("'", "\\'").replace("\r", "").replace("\n", "\\n")
            cmd += f" -- $'{escaped}'"
        return cmd

    def _build_win32(self, args: list[str], instruction: str | None) -> str:
        import base64 as _b64

        workdir = self.workdir or "."
        cd_part = f"cd {quote_powershell_literal(workdir)}"
        env_commands = [f"$env:{k} = {quote_powershell_literal(v)}" for k, v in self.env_vars.items()]
        env_part = "; ".join(env_commands) + "; " if env_commands else ""
        cmd_part = " ".join(args)
        if instruction:
            prompt_b64 = _b64.b64encode(instruction.encode("utf-8")).decode("ascii")
            decode_cmd = f"[System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{prompt_b64}'))"
            cmd_part += f" ({decode_cmd})"
        return f"{cd_part}; {env_part}{cmd_part}"


def restart_payload_from_cli_options(options: AgentOptions) -> dict[str, Any]:
    """Return the worker CLI payload relevant for restart detection.

    Runtime-only env vars are injected after the process identity is known but
    are not user launch config, so they must not force a restart prompt.
    ``FLOWPAD_PYTHON`` is stripped for the same reason and one of its own: it is
    derived from this backend's ``sys.executable``, so it changes on every
    reinstall/upgrade and would light a phantom restart glow on every process.

    ``resume`` is derived from (session_id, transcript-on-disk) by the driver's
    ``cli_options`` and flips False→True as soon as the worker writes its first
    JSONL line. Hashing it would race the snapshot captured at the end of
    ``start_pty()`` against that write and light up a phantom restart glow on
    fresh processes, so it's stripped here.

    ``fork_session_id`` is the same shape of derived/transient input: it points
    at the parent session at fork time, then gets stripped from ``cli_config``
    as soon as the new session materialises on disk (see
    ``ClaudeDriver.headless_prompt``'s fork-strip and ``cli_options``'s
    ``fork_session_id = None`` on resume). Hashing it would flip
    ``restart_required`` purely as a side effect of that strip, so it's
    excluded for the same reason as ``resume``.
    """
    data = dict(options.to_json())
    env_vars = dict(data.get("env_vars") or {})
    env_vars.pop("FLOWPAD_EXECUTION_SCOPE", None)
    env_vars.pop("FLOWPAD_PYTHON", None)
    data["env_vars"] = env_vars
    data.pop("resume", None)
    data.pop("fork_session_id", None)
    return data


# ─────────────────────────────────────────────────────────────────────────────
# capability consumption — workers spawn with the discovered harness folder
# ─────────────────────────────────────────────────────────────────────────────


def worker_capability_kind(worker_type: str) -> str:
    """The capability kind whose discovered value provides this worker's CLI.

    Read from ``VENDORS`` (claude's worker_type is ``claude_code`` but its kind
    is ``harness.claude.cli`` — interpolation once produced a kind nothing
    registers). Interpolated only for a name the table does not know.
    """
    vendor = vendor_or_none(worker_type)
    return vendor.capability_kind if vendor else f"harness.{worker_type}.cli"


def worker_bin_folder(worker_type: str) -> str | None:
    """This worker's CLI bin FOLDER, or ``None`` ⇔ not installed.

    The harness capability's value (RecordType.FOLDER, an FSRef dict) is the
    CLI's bin directory as a standard terminal would resolve it — recorded by
    capability discovery even when the backend's own service PATH (e.g. a
    desktop launchd/named-instance environment) does not contain it.

    THE one place the whole agentic-process tree reads that value:
    ``worker_path_env``, ``build_worker_spawn_env``,
    ``resolve_worker_probe_context`` and ``AgenticProcess.is_installed`` all
    come through here. It RESOLVES rather than merely reads
    (``resolve_capability_value``), so a plain Python spawn works without a
    discovery sweep having run in this process — which is why spawning needs
    neither a live backend nor an ``ensure_discovered()`` handshake.
    """
    from flow_sdk.core.capabilities.discovery import resolve_capability_value

    discovered = resolve_capability_value(worker_capability_kind(worker_type))
    if discovered is None or not isinstance(discovered.value, dict):
        return None
    folder = discovered.value.get("path")
    return str(folder) if folder else None


def worker_is_installed(worker_type: str) -> bool:
    """THE install predicate: this worker's CLI exists on disk in its discovered folder.

    Disk-verified (``worker_executable``), not "discovery once recorded a folder": a CLI
    removed after the sweep must read as absent everywhere at once -- the spawn gate, the
    status record (``core.status.harness_install``) and funding -- instead of the folder
    check saying yes while the probe says ``NOT_INSTALLED``.
    """
    return worker_executable(worker_type) is not None


def worker_path_env(worker_type: str) -> dict[str, str] | None:
    """PATH override for spawning this worker, from the discovered capability.

    Prepending the discovered bin folder to the spawn PATH makes both argv[0]
    and the CLI's ``#!/usr/bin/env node`` shebang resolve regardless of how
    the backend process was launched.

    Returns ``{"PATH": "<folder>:<current>"}`` when the capability has a
    value; ``None`` ⇔ no value discovered (CLI not installed) — callers fail
    fast with a clear error instead of spawning into FileNotFoundError.
    """
    folder = worker_bin_folder(worker_type)
    if folder is None:
        return None
    return {"PATH": prepend_path_dir(folder, os.environ.get("PATH", ""))}


def prepend_path_dir(folder: str, path: str | None) -> str:
    """*path* with *folder* prepended; idempotent when it is already first.

    Use this only where nothing ahead of *folder* needs protecting — i.e. a
    PATH built from ``os.environ`` that carries no Flowpad pin (see
    :func:`worker_path_env`). When the PATH may already begin with this
    backend's venv bin dir, use :func:`insert_capability_path_dir` instead.
    """
    base = path or ""
    if base.split(os.pathsep, 1)[0] == folder:
        return base
    return f"{folder}{os.pathsep}{base}" if base else folder


def insert_capability_path_dir(folder: str, path: str | None) -> str:
    """*path* with *folder* ahead of everything EXCEPT this backend's venv pin.

    The discovered capability folder has to outrank the service PATH, or spawn
    fails with "codex not found despite discovery" (D02) — that is why it is
    prepended at all. But prepending it unconditionally also puts it ahead of
    the venv bin dir that :func:`flow_cli_env_path` pinned first, and vendor
    bin folders are routinely shared directories (``~/.local/bin``) that carry
    their own ``flow``. The version-skew guard then loses to whatever ``flow``
    the vendor dir happens to ship — silently, and precisely for the worker
    calls (``flow record/show/context``) the guard exists to protect.

    ``apply_worker_env``'s docstring already names this ordering as the reason
    ``FLOWPAD_PYTHON`` must be an absolute path; ``flow`` had no equivalent
    escape, so the ordering is fixed here instead.

    So: keep the venv dir first when it is first, and put *folder* immediately
    behind it. Idempotent, and identical to ``prepend_path_dir`` when no pin is
    present.
    """
    base = path or ""
    if not base:
        return folder
    entries = base.split(os.pathsep)
    if entries[0] == folder:
        return base

    venv_bin = str(Path(sys.executable).parent)
    exe = "flow.exe" if sys.platform == "win32" else "flow"
    pinned = entries[0] == venv_bin and (Path(venv_bin) / exe).exists()
    if not pinned:
        return f"{folder}{os.pathsep}{base}"
    if len(entries) > 1 and entries[1] == folder:
        return base  # already immediately behind the pin
    return os.pathsep.join([entries[0], folder, *entries[1:]])


def worker_executable(worker_type: str) -> str | None:
    """This worker's CLI as an absolute path, or ``None`` ⇔ not installed.

    Disk-verified against the DISCOVERED bin folder (same shape as
    ``CliCapabilityRunner.test``): a stale discovered folder — CLI uninstalled
    after discovery — answers ``None`` here rather than surfacing as a spawn
    error later. The executable name is the capability runner's (the vendor key for
    a CLI on PATH; this interpreter for a ``python -m`` harness), so callers must
    pass the DRIVER name.

    Ask this when the question is "is it installed"; ``resolve_worker_probe_context``
    is the same answer plus the env a subprocess needs.
    """
    folder = worker_bin_folder(worker_type)
    return shutil.which(_worker_executable_name(worker_type), path=folder) if folder is not None else None


def _worker_executable_name(worker_type: str) -> str:
    """The executable's file name, as the vendor's registered capability runner declares it."""
    from flow_sdk.core.capabilities.registry import CliCapabilityRunner, get_capability_registry

    try:
        runner = get_capability_registry().get(worker_capability_kind(worker_type))
    except KeyError:
        return worker_type
    return runner.executable if isinstance(runner, CliCapabilityRunner) else worker_type


def resolve_worker_probe_context(worker_type: str) -> tuple[str, dict[str, str]] | None:
    """(abs executable path, probe env) for a short vendor-CLI probe, or
    ``None`` ⇔ not installed.

    The env pins the discovered folder first on PATH so the CLI's
    ``#!/usr/bin/env node`` shebang resolves regardless of how the backend was
    launched.
    """
    path = worker_executable(worker_type)
    if path is None:
        return None
    return path, {**os.environ, **(worker_path_env(worker_type) or {})}


async def run_worker_auth_probe(worker_type: str) -> WorkerAuthResult:
    """Shared body for the drivers' ``auth_probe`` implementations.

    Resolves the executable against the discovered bin folder (None ⇒
    NOT_INSTALLED — the install gate also applies to copilot, whose probe is
    a pure heuristic that must not claim logged-in for an uninstalled CLI),
    then runs the vendor probe off-loop.

    Canonicalizes the worker type FIRST, and that is the whole fix for a bug that
    made Claude device login report "claude_code CLI is not installed" for a working
    CLI. Every other caller arrives via ``get_driver(...).auth_probe()`` and so passes
    the driver name (``claude``); device login alone keys off the CAPABILITY's
    worker_type (``claude_code``) and reached here un-normalized, where both the
    binary lookup and the vendor dispatch then missed. ``get_driver``'s alias table is
    the one canonicalizer in the tree — use it rather than teaching this layer, or the
    import-free ``auth_probe``, a fourth set of aliases.
    """
    try:
        worker_type = get_driver(worker_type).name
    except ValueError:
        pass  # unregistered worker: fall through and report NOT_INSTALLED as before
    ctx = resolve_worker_probe_context(worker_type)
    path, env = ctx if ctx is not None else (None, {})  # env unread on the NOT_INSTALLED path
    # Copilot's heuristic reads its instance-redirectable config dir. Avoid
    # resolving unrelated settings for the executable probes used by the other
    # vendors.
    copilot_home = None
    if worker_type == "copilot":
        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        copilot_home = get_instance_settings().copilot_home
    if worker_type == "opencode" and ctx is not None:
        # OpenCode reads its credentials from ``$XDG_DATA_HOME/opencode/auth.json``, and a spawn
        # redirects that per instance -- probe the store the WORKER will read, not the user's own.
        env = {**env, **get_driver(worker_type).session_store_env}
    return await asyncio.to_thread(probe_worker_auth, worker_type, path, env, Path.home(), copilot_home)


def no_worker_message(worker_type: str) -> str:
    """Why this spawn cannot happen, distinguishing the two cases that matter.

    "codex is not installed" and "nothing is installed" call for different
    actions, and the caller cannot tell us which it is: ``get_driver(None)``
    resolves the DEFAULT vendor from ``FLOWPAD_DEFAULT_WORKER`` — a name, never
    an availability — so a defaulted worker is indistinguishable from a chosen
    one by the time we get here. Answer it from what actually resolves instead.
    """
    from flow_sdk.flowpad_types.vendors import VENDORS

    # One `which` per vendor, and only ever here — the failure path. A hit is
    # already memoized; a miss deliberately is not (see
    # ``resolve_capability_value``), so a caller retrying a broken install
    # re-probes each time. That is the price of letting an install done outside
    # Flowpad be noticed without a restart.
    # A hidden vendor is never something a person is told to go and install or pick.
    offered = [v for v in VENDORS if not v.hidden]
    installed = [v.key for v in offered if worker_is_installed(v.key)]
    if not installed:
        known = ", ".join(v.key for v in offered)
        return (
            f"no harness is installed — none of {known} was found on PATH or "
            f"recorded by capability discovery. Install one, then retry."
        )
    return (
        f"{worker_type} CLI not found — no {worker_capability_kind(worker_type)} "
        f"installation discovered (installed: {', '.join(installed)})"
    )


#: All a worker keeps of the backend's environment when its agent sets ``ignore_user_env``: what the OS, the
#: locale and the network need. Nothing a person or the backend was handed (a key, a token) is in this list.
OS_ENV = frozenset(
    "PATH HOME USER LOGNAME SHELL LANG LC_ALL LC_CTYPE TMPDIR TEMP TMP TERM TZ "
    "USERNAME USERPROFILE HOMEDRIVE HOMEPATH APPDATA LOCALAPPDATA PROGRAMDATA SYSTEMROOT SYSTEMDRIVE WINDIR "
    "COMSPEC PATHEXT HTTP_PROXY HTTPS_PROXY NO_PROXY SSL_CERT_FILE SSL_CERT_DIR NODE_EXTRA_CA_CERTS".split()
)


def build_worker_spawn_env(
    worker_type: str,
    env_from_opts: dict[str, str],
    base_env: dict[str, str] | None = None,
    *,
    os_only: bool = False,
) -> dict[str, str]:
    """Spawn env for a per-turn worker subprocess: base ⊕ options env, with the
    discovered CLI bin folder pinned FIRST on PATH.

    ``env_from_opts`` (the options' env_vars) wins over the base for every
    key — including PATH, which ``apply_worker_env`` routinely pins to the
    backend venv. That pinned PATH is built from the backend's own (possibly
    stripped) service PATH, so the capability folder is re-prepended AFTER the
    overlay — otherwise a service PATH that never contained the nvm bin dir
    resurfaces as "codex not found" despite discovery having recorded it.

    Raises :class:`WorkerSpawnError` when no capability value was discovered
    (CLI not installed).
    """
    folder = worker_bin_folder(worker_type)
    if folder is None:
        raise WorkerSpawnError(
            worker_type,
            no_worker_message(worker_type),
        )
    env = dict(os.environ if base_env is None else base_env)
    if os_only:  # the agent's ``ignore_user_env``
        env = {name: value for name, value in env.items() if name.upper() in OS_ENV}
    env.update(env_from_opts)
    env["PATH"] = insert_capability_path_dir(folder, env.get("PATH"))
    return hide_flowpad_interpreter(env)


def resolve_worker_argv0(worker_type: str, argv: list[str], env: dict[str, str]) -> list[str]:
    """Pin ``argv[0]`` to the absolute executable resolved against the SPAWN
    env's PATH (not the parent process PATH).

    subprocess/libuv resolve a bare argv[0] against the parent process PATH
    before the child's env applies on some platforms, so a backend started
    with a stripped service PATH would fail to exec a CLI that capability
    discovery found through nvm. Resolving against ``env["PATH"]`` — which
    :func:`build_worker_spawn_env` guarantees starts with the discovered bin
    folder — makes the spawn independent of how the backend was launched.

    Mutates and returns *argv*. Raises :class:`WorkerSpawnError` when the
    executable is missing even on the discovery-augmented PATH (e.g. the CLI
    was uninstalled after discovery).
    """
    resolved = shutil.which(argv[0], path=env.get("PATH"))
    if resolved is None:
        raise WorkerSpawnError(
            worker_type,
            f"{worker_type} executable {argv[0]!r} not found on worker PATH ({env.get('PATH')})",
        )
    argv[0] = resolved
    return argv


async def latch_spawn_failure(process: "AgenticProcess", error: WorkerSpawnError) -> None:
    """Route a :class:`WorkerSpawnError` into the standard start-failure path.

    Mirrors what ``start_pty``'s except-clause and ``_on_pty_exit``'s
    instant-exit classification do for PTY launches: ``status=FAILED`` plus the
    ``start_failure`` latch, so the UI surfaces the message and auto-recovery
    stops relaunching until an explicit user retry (``open(retry=True)``).
    """
    from flow_sdk.builtin.agentic_process.launch_health import LaunchError  # noqa: PLC0415

    logger.error("AgenticProcess %s: worker spawn failed — %s", process.id, error)
    process.latch_launch_failure(LaunchError.classify(error, error.worker_type), evidence=str(error))
    try:
        await process.save()
    except Exception:
        logger.exception("AgenticProcess %s: failed to persist spawn-failure latch", process.id)


async def clear_spawn_latch(process: "AgenticProcess") -> None:
    """A new turn is a new spawn: the refusal latched by an earlier one no longer says why this one ends."""
    if (getattr(process, "launch_failure", None) or {}).get("phase") != "spawn":
        return
    process.clear_launch_failure()
    await process.save()


async def latch_turn_failure(process: "AgenticProcess", worker, fd) -> None:
    """At a turn's END frame (so the UI sees it first): latch what the turn failed with, if anything.
    A spent hub budget is noted on the frame that reports it (``worker-unavailable``, reason ``budget_used``)."""
    if fd.attributes.get("reason") == "budget_used":
        from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import note_budget_used  # noqa: PLC0415

        try:
            await note_budget_used(process)
        except Exception:  # reporting a refusal must not become one
            logger.warning("AgenticProcess %s: could not note the spent budget", process.id, exc_info=True)
    if fd.attributes.get("element-type") != "end" or AGENT_OWNER_ATTRIBUTE in fd.attributes:
        return  # a subagent's end is not the turn's
    if failure := worker.turn_failure():
        await latch_credential_failure(process, *failure)
    elif worker.turn_succeeded() and (process.launch_failure or {}).get("code") in CREDENTIAL_CODES:
        process.clear_launch_failure(worker_alive=True)  # the worker answered, so the credential works
        await process.save()


CREDENTIAL_CODES = ("signed_out", "not_authenticated", "key_rejected")


async def latch_credential_failure(process: "AgenticProcess", error, evidence: str) -> None:
    """Latch a first-turn failure; a refused credential is key_rejected (marked) only for a stored key, else signed_out."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import (  # noqa: PLC0415
        list_llm_candidates,
        note_signed_out,
        note_source_refused,
        ran_on,
        scope_of_process,
    )
    from flow_sdk.builtin.agentic_process.launch_health import LaunchError, LaunchErrorCode  # noqa: PLC0415
    from flow_sdk.cli.auth.lm_api_keys import mark_key_rejected  # noqa: PLC0415

    facts = {}
    if error.code is LaunchErrorCode.KEY_REJECTED:
        ran = ran_on(process, await list_llm_candidates(process.driver.name, await scope_of_process(process)))
        if ran is None or ran.endpoint.kind != "api_key":
            error = LaunchError.of(LaunchErrorCode.SIGNED_OUT, error.detail, error.worker_type)
        else:
            mark_key_rejected(ran.endpoint.provider, error.detail, ran.source.detail)
            facts = {"provider": ran.endpoint.provider, "key_hint": ran.source.detail}
    process.latch_launch_failure(error, phase="first_turn", evidence=evidence, facts=facts)
    await process.save()
    try:
        if error.code is LaunchErrorCode.SIGNED_OUT:
            await note_signed_out(process, error.detail)
        elif error.code is LaunchErrorCode.KEY_REJECTED:
            await note_source_refused(process)
    except Exception:  # reporting a refusal must not become one
        logger.warning("AgenticProcess %s: could not note the refused source", process.id, exc_info=True)


# ─────────────────────────────────────────────────────────────────────────────
# factory — string-keyed dispatch to vendor CLI option classes
# ─────────────────────────────────────────────────────────────────────────────


def _vendor_module(vendor, leaf: str):
    """``<vendor.package>.<leaf>``, imported on demand (the vendor packages
    import this base module, so a top-level import would be a cycle)."""
    return importlib.import_module(f"{vendor.package}.{leaf}")


def factory(cli_json: dict, worker_type: str) -> AgentOptions:
    """The AgentOptions subclass for ``worker_type`` — any spelling ``VENDORS``
    knows (the wire form in ``AgenticProcess.cli_config`` is the driver key)."""
    vendor = vendor_or_none(worker_type)
    if vendor is None:
        raise ValueError(f"Unknown worker_type: {worker_type!r}")
    return _vendor_module(vendor, "cli").AGENT_OPTIONS.from_json(cli_json)


def interactive_launch_command(worker_type: str, workdir: str | None = None) -> str:
    """The shell line this machine WOULD run to start ``worker_type``'s
    interactive TUI in ``workdir``.

    Derived, not described: it builds the vendor's real ``AgentOptions`` through
    :func:`factory` and renders it with ``to_shell_string()`` — the same object
    and the same renderer the PTY spawn path uses. A vendor that changes a flag
    changes this line with it, which is the whole point: the caller is a *debug*
    affordance whose only value is being the command we actually run.

    ``json_stream``/``print_mode`` are the one thing forced. Three vendors
    default to their HEADLESS shape and the spawn path flips them when
    ``process.pty_mode``; there is no process here, so the interactive shape is
    stated instead. Each key reaches only the vendors that serialize it — the
    rest ignore it, as they ignore any key outside their ``SERIALIZED_FIELDS``.

    What it deliberately does NOT carry is everything that only exists once a
    process does: ``--add-dir``, ``--agents``, ``--mcp-config``, the session id,
    and the spawn-time env (``FLOWPAD_EXECUTION_SCOPE``, secrets, the pinned
    ``flow`` on PATH). A terminal launched from this line is a FRESH session in
    that folder, not a rehydration of a Flowpad worker.
    """
    vendor = vendor_or_none(worker_type)
    if vendor is not None and not vendor.interactive:
        raise ValueError(f"{vendor.label} is a headless worker: it has no interactive TUI to launch")
    options = factory({"workdir": workdir or "", "json_stream": False, "print_mode": False}, worker_type)
    return options.to_shell_string()


# ─────────────────────────────────────────────────────────────────────────────
# Composer-ready gate — vendor-marker detection over the raw PTY stream
# ─────────────────────────────────────────────────────────────────────────────
#
# A cold interactive TUI can boot into a *blocking interstitial* (directory
# trust prompt, login, migration notice) whose screen is quiet — so "output
# went idle" is NOT a composer-ready signal, and typing the first prompt on
# quiescence alone gets it eaten by the interstitial (QA C09b). Vendors that
# need a typed first delivery declare a ``pty_composer_ready_pattern``; the
# submit path defers typing until the pattern appears in the ANSI-stripped
# PTY output. Detection is event-driven — each PTY paint wakes the scanner;
# there are no sleeps and no poll budgets here.

# TUIs paint with cursor positioning, so scan a bounded tail of the
# accumulated output rather than growing without bound. Markers are a few
# dozen bytes; 64 KiB of tail is orders of magnitude more than one frame.
_COMPOSER_SCAN_WINDOW = 65536

# Order matters: OSC first (its payload may contain '[' etc.), then CSI
# (parameter + intermediate + final byte), then bare two-byte ESC sequences,
# then residual C0 controls (keep \t\n\r as separators is unnecessary — the
# markers are single-line, so drop them all except nothing).
_OSC_RE = re.compile(rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
# A TUI may paint the gap between words as a horizontal cursor jump instead of
# a space: Claude Code renders ``Try "fix lint errors"`` as
# ``Try\x1b[7G"fix\x1b[12Glint…`` on most boots. Dropping the jump would glue
# the words together and hide a marker that IS on screen, so a cursor-forward
# (CUF) or cursor-to-column (CHA) move reads as one space.
_CURSOR_GAP_RE = re.compile(rb"\x1b\[[0-9]*[CG]")
_CSI_RE = re.compile(rb"\x1b\[[0-9;:?<>=!]*[ -/]*[@-~]")
_ESC_RE = re.compile(rb"\x1b[@-_=>]?")
_CTRL_RE = re.compile(rb"[\x00-\x08\x0b-\x1f\x7f]")


def strip_pty_controls(data: bytes) -> str:
    """Reduce raw PTY output to its printable text (best-effort).

    Removes OSC/CSI/ESC escape sequences and C0 controls (a horizontal cursor
    jump becomes one space), then decodes as UTF-8 with replacement. Good enough for marker *search* — it does not
    reconstruct screen layout (a TUI that paints word-by-word yields the words
    concatenated in paint order), so patterns must match text the TUI paints
    contiguously (e.g. the codex ``>_ OpenAI Codex`` banner).
    """
    data = _OSC_RE.sub(b"", data)
    data = _CURSOR_GAP_RE.sub(b" ", data)
    data = _CSI_RE.sub(b"", data)
    data = _ESC_RE.sub(b"", data)
    data = _CTRL_RE.sub(b"", data)
    return data.decode("utf-8", "replace")


async def pump_composer_ready(
    pattern: re.Pattern[str],
    initial: bytes,
    next_chunk,
) -> bool:
    """Block until ``pattern`` appears in the (ANSI-stripped) PTY output.

    ``initial`` is the already-accumulated output (checked first — a warm PTY
    whose composer painted long ago passes instantly); ``next_chunk`` is an
    awaitable callable yielding subsequent raw output chunks, with ``None`` as
    the close sentinel (PTY died / stream ended → returns False: the caller
    must NOT type). Purely event-driven: it only ever waits on the next paint.

    ``initial`` is scanned WHOLE. It is already scoped to this PTY generation
    (``generation_start_seq``), and that — not a byte count — is what keeps a
    pre-restart banner from authorizing input into a new process. Trimming it to
    a trailing window on top of that silently loses the marker instead: a vendor
    paints its composer-ready frame only on a FULL redraw, so one chatty turn
    can leave that paint hundreds of KB back, and an idle composer has no reason
    to repaint it. The gate would then wait for a frame that is never coming.
    The window still bounds the INCREMENTAL buffer, where it only has to hold a
    marker split across consecutive paints.
    """
    if pattern.search(strip_pty_controls(initial)):
        return True
    buf = initial[-_COMPOSER_SCAN_WINDOW:]
    while True:
        chunk = await next_chunk()
        if chunk is None:
            return False
        buf = (buf + chunk)[-_COMPOSER_SCAN_WINDOW:]
        if pattern.search(strip_pty_controls(buf)):
            return True


# ─────────────────────────────────────────────────────────────────────────────
# WorkerDriver — Protocol the vendor sub-packages implement
# ─────────────────────────────────────────────────────────────────────────────
#
# AgenticProcess holds one of these (resolved via ``get_driver(worker_type)``)
# and never branches on worker_type itself. New vendors plug in by implementing
# the Protocol — no edits to ``agentic_process.py`` should be necessary.


class WorkerDriver(Protocol):
    """Vendor-specific glue. ``AgenticProcess`` calls these methods instead of
    ``if worker_type == ...`` ladders.

    Methods are split into three groups:
    - **CLI shape**: how the worker is launched (cmd_line, options).
    - **Per-turn execution**: spawn + drain transcript for one user prompt.
    - **Discovery**: where the transcript lives + how to read its tail.
    """

    name: str  # wire id: "claude" | "codex" | "copilot"
    supports_process_hooks: bool
    # True iff this harness accepts MCP servers scoped to ONE launch. All four
    # do, each through a different channel (see ``mcp_projection``); the flag
    # exists so a fifth vendor starts off unsupported by construction, exactly
    # like ``supports_process_hooks``.
    supports_process_mcp: bool
    process_hooks_use_assets: bool
    preassign_interactive_session_id: bool
    # The key presses that INTERRUPT an in-flight turn in this vendor's interactive
    # TUI and leave the session alive, each sent as its own write. Read via
    # ``getattr``: a vendor that does not declare it gets one Ctrl-C.
    pty_interrupt_sequence: tuple[bytes, ...]
    # True iff this vendor's interactive TUI submits a pasted prompt that ends
    # in ``\r`` (claude). False for TUIs that treat the trailing ``\r`` as
    # literal text and need a discrete Enter after the paste settles (copilot,
    # codex) — see ``Shell.paste_then_submit`` and the ``prompt-pty`` action.
    pty_submits_on_paste: bool
    # Composer-ready marker for the vendor's interactive TUI, or None. When a
    # first prompt must be TYPED into the PTY (``pty_submits_on_paste`` False
    # cold start / hot submit), the delivery is deferred until this pattern
    # appears in the ANSI-stripped PTY output — so a blocking boot interstitial
    # (directory trust / login / migration screen) can never eat the prompt
    # (QA C09b). None → no grounded marker; delivery keeps the legacy
    # settle-then-type behaviour. Matched via ``pump_composer_ready``.
    pty_composer_ready_pattern: "re.Pattern[str] | None"
    # Module with classify / trust_prompt_folder / apply_launch_fix (claude), or None.
    launch_screen: Any
    # The key that switches this vendor's interactive TUI into its own shell mode (claude's
    # ``!``), or None. ``AgenticProcess.run_shell_command`` types it, then the command: the
    # command runs in the session's shell and its output joins the conversation.
    pty_shell_escape: str | None = None
    # True iff, on resume/fork, this vendor pins the worker's launch cwd
    # (``CLAUDE_PROJECT_DIR`` + ``workdir``) to the recorded cwd of the source
    # session's transcript (claude). Codex/copilot don't rewrite the launch cwd
    # from a transcript record, and have no fork. Replaces a ``hasattr(cmd,
    # "fork_session_id")`` proxy that meant "is this the claude options shape".
    pins_resume_cwd: bool

    # ── CLI shape ────────────────────────────────────────────────────────────

    async def get_current_model(self, process: "AgenticProcess") -> str | None:
        """Observe this session's model without sending input or preparing a launch."""
        ...

    def model_after_endpoint(self, process: "AgenticProcess", model: str | None) -> str | None:
        """The vendor's own name for a session's model that only an endpoint knew, for a turn back on the
        login; ``None`` when the CLI can restore the session's model by itself."""
        return None

    def cli_options(self, process: "AgenticProcess") -> AgentOptions:
        """Return a fully-configured options object (model, session_id,
        workdir, add_dirs, agents/skills) for this process — used by
        ``AgenticProcess.cmd_line`` and the spawn paths."""
        ...

    def restart_snapshot(
        self,
        process: "AgenticProcess",
        options: AgentOptions,
    ) -> dict[str, Any]:
        """Return this worker's canonical launch payload for restart hashing."""
        ...

    def hook_capabilities(self) -> "HookCapabilities":
        """Declare which hook scopes/events this harness supports.

        A scope absent from the mapping is unsupported: ``HooksManager`` raises
        ``NotImplementedError`` when asked to configure it, rather than writing a
        hook that could never fire. A vendor that declares nothing (or predates
        this contract) is therefore unsupported everywhere, which is exactly the
        state a newly added driver should start in.
        """
        ...

    def process_hook_snapshot(self, events: Sequence["HookEventType"]) -> dict[str, Any]:
        """Return a pure semantic snapshot for persisted process-hook intent."""
        ...

    def prepare_instruction_assets(self, assets: "AssetDir", instructions: str) -> "Path | None":
        """Write this harness's instruction projection and return the prompt file."""
        ...

    def prepare_process_hooks(
        self,
        assets: "AssetDir",
        process_id: str,
        events: Sequence["HookEventType"],
        *,
        app_launch: bool = False,
    ) -> ProcessHookRuntime:
        """Materialize launch artifacts once and return their runtime inputs.

        ``app_launch`` marks a launch from the Flowpad app, which may add hooks of its own.
        """
        ...

    def prepare_process_mcp(self, specs: Sequence["McpSpec"]) -> ProcessMcpRuntime:
        """Render this harness's per-launch MCP inputs from the attached specs.

        No ``AssetDir``: three of the four vendors take an inline string, and
        opencode's file is written by its existing config generator. An empty
        ``specs`` returns an empty runtime — never a half-written artifact.
        """
        ...

    def normalize_process_hook_data(
        self,
        process_id: str,
        raw_hook_data: dict[str, Any],
    ) -> "AgentHookData":
        """Normalize one vendor-native report into canonical hook data."""
        ...

    def render_hook_response(
        self,
        event: "HookEventType",
        response: "AgentHookResponse",
    ) -> "HookOutcome":
        """Render a typed callback answer into this vendor's stdout shape.

        The mirror of :meth:`normalize_process_hook_data`: that converges a
        vendor payload onto ``AgentHookData`` coming in, this diverges a typed
        ``AgentHookResponse`` back into vendor JSON going out. A vendor that
        cannot consume a decision for ``event`` raises ``NotImplementedError`` —
        the same contract as an unsupported hook cell.
        """
        ...

    # ── Per-turn execution ───────────────────────────────────────────────────

    async def headless_prompt(
        self,
        process: "AgenticProcess",
        instruction: str,
    ) -> "ApiResponse":
        """Headless one-shot turn: spawn the worker, capture session_id onto
        ``process``, manage lifecycle. Returns an ApiResponse the caller can
        send back over HTTP."""
        ...

    def stream_worker(self, process: "AgenticProcess") -> AgenticWorker:
        """Return a worker instance for HTTP print-mode streaming.

        This is separate from ``headless_prompt`` because the HTTP ``prompt``
        action streams FlowData directly to the response while still needing
        the vendor-specific subprocess wrapper and transcript path.
        """
        ...

    async def report_event(
        self,
        process: "AgenticProcess",
        name: "AgenticProcessEventName",
        data: dict[str, Any],
    ) -> dict[str, Any]:
        """Handle a client-reported process event.

        Drivers decide which events matter. Unknown or unsupported events
        should return a debug payload rather than raising.
        """
        ...

    # ── Auth ─────────────────────────────────────────────────────────────────

    async def auth_probe(self) -> WorkerAuthResult:
        """Probe this vendor CLI's login state (≤5s, never raises).

        NOT_INSTALLED when discovery has no bin folder (or it went stale);
        UNKNOWN when the probe couldn't decide (timeout, exec error,
        unparseable output) — implementations must never conflate that with
        LOGGED_OUT. ``verified`` is True only when the vendor CLI itself
        confirmed the state (copilot's heuristic never is).
        """
        ...

    # How this vendor's CLI runs its link(+code) login flow — consumed by the
    # generic engine in ``device_login.py``; no orchestration code branches
    # on vendor (same trait style as ``pty_submits_on_paste``).
    device_login_spec: DeviceLoginSpec

    # ── Transcript discovery ─────────────────────────────────────────────────

    @property
    def session_store_env(self) -> dict[str, str]:
        """Native session-store environment pinned to instance configuration."""
        ...

    @property
    def naming_adapter(self) -> "NamingAdapter":
        """Provider title observations, read on transcript events and lifecycle edges."""
        ...

    def transcript_descriptor(self, process: "AgenticProcess") -> TranscriptDescriptor | None:
        """Resolved transcript path plus the native JSONL format metadata."""
        ...

    # Optional ``transcript_is_final(process, path) -> bool``: True when ``path``
    # is this session's own record, which a live turn only appends to, so its
    # location may be remembered (``agentic_process.transcript_cache``). Read via
    # ``getattr`` with a False default, so a vendor that does not declare it keeps
    # resolving on every read.

    # Optional ``live_session_id(pid) -> str | None``: the session the running worker
    # ``pid`` reports now, for a harness that can move a worker off the id it was
    # launched with. Read via ``getattr``; without it the launch id stands.

    # Optional ``continued_session_id(process) -> str | None``: the session the harness moved the
    # conversation to while no worker was followed there. Adopted before a launch resumes.

    # Optional ``background_workers(process) -> list[psutil.Process]``: the process's workers that
    # run its session outside its terminal. Ended with the terminal's own.

    def transcript_path(self, process: "AgenticProcess") -> Path | None:
        """Where this driver's worker writes its JSONL/event log for the
        given process — or None if no session id is yet assigned."""
        ...

    async def available_assets(self, process: "AgenticProcess"):
        """File-backed executable assets reported by this harness's native resolver."""
        ...

    def asset_search_roots(self, process: "AgenticProcess"):
        """Filesystem locations this worker loads, shared by PTY and headless.

        Unlike the indexer catalog, this excludes other harnesses' formats
        and directories merely accessible through filesystem tools.
        """
        ...

    def skills_root(self, process: "AgenticProcess", assets_dir: Path) -> Path:
        """Directory a skill folder is laid into so this worker discovers it.

        Claude/Copilot mount the process ``assets_dir`` (``--add-dir``) and read
        ``.claude/skills`` from it; Codex reads only ``$CODEX_HOME/skills``. The
        orchestrator routes skill materialization through this seam so it never
        branches on the vendor."""
        ...

    def tail_status(self, transcript_path: Path) -> "WorkerStatus":
        """Map the tail of the transcript to a WorkerStatus."""
        ...

    def status_detail(self, transcript_path: Path) -> "StatusDetail | None":
        """What the CLI wrote about the newest turn's failure. What it means is ``turn_error``'s."""
        ...

    def has_resumable_session(self, process: "AgenticProcess") -> bool:
        """True iff this vendor has a transcript to ``--resume`` for the
        process's ``session_id``. Probes the vendor's own session store —
        used by restart recovery to decide whether to relaunch with resume."""
        ...

    def supports_plan_mode(self, process: "AgenticProcess") -> bool:
        """True iff this vendor supports CLI plan mode in headless turns
        (``--permission-mode plan`` + the ExitPlanMode/AskUserQuestion tools).
        Surfaced on the entity as ``supports_plan_mode`` so the chat UI can
        offer the plan toggle only for capable workers. Defaults False."""
        ...

    # ── History materialisation ──────────────────────────────────────────────

    def load_history(self, process: "AgenticProcess") -> list[FlowData]:
        """Replay transcript as FlowData for the ``/get-history`` action."""
        ...

    # ── Prompt composition ───────────────────────────────────────────────────

    def compose_prompt(
        self,
        instruction: str,
        agents_json: dict | None,
    ) -> str:
        """Return the user prompt, optionally transformed by a vendor driver.

        Current drivers keep this as a passthrough; embedded-agent instructions
        are delivered via generated process instruction assets.
        """
        ...

    # ── External-session probe (used by test invariant) ──────────────────────

    def external_session_dirs(self) -> set[str]:
        """Snapshot of vendor-managed session storage names (e.g.
        ``~/.claude/projects/`` entry names for Claude). Used by tests to
        assert no session leakage when running in ephemeral mode."""
        ...


# Module-level cache so AgenticProcess.driver doesn't rebuild every call.
_DRIVER_CACHE: dict[str, WorkerDriver] = {}


def get_driver(worker_type: Any) -> WorkerDriver:
    """Resolve a ``WorkerDriver`` from a worker_type value.

    Accepts the ``WorkerType`` enum, its string value, or ``None``. ``None``
    means "use the project default" — controlled by the
    ``FLOWPAD_DEFAULT_WORKER`` env var (``claude`` if unset). The env hook
    lets the UI vitest run the same suite under both backends without any
    test-side change.

    The returned driver is cached per name; constructing one is cheap but
    caching avoids re-importing the vendor module on every property access.
    """
    vendor = default_vendor() if worker_type is None else vendor_or_none(worker_type)
    if vendor is None:
        raise ValueError(f"No WorkerDriver registered for worker_type={worker_type!r}")

    cached = _DRIVER_CACHE.get(vendor.key)
    if cached is None:
        cached = _DRIVER_CACHE[vendor.key] = _vendor_module(vendor, "driver").DRIVER()
    return cached


__all__ = [
    "CLI_RUN_ID_ENV_VAR",
    "STREAM_JSON_LINE_LIMIT_BYTES",
    "AgenticContext",
    "AgenticProcessContextKey",
    "AgenticWorker",
    "AgentOptions",
    "ProcessHookRuntime",
    "WorkerExecutionInfo",
    "WorkerDriver",
    "WorkerSpawnError",
    "build_worker_spawn_env",
    "factory",
    "get_driver",
    "latch_spawn_failure",
    "clear_spawn_latch",
    "prepend_path_dir",
    "path_without_flowpad_interpreter",
    "hide_flowpad_interpreter",
    "HIDE_FLOWPAD_PYTHON_ENV",
    "insert_capability_path_dir",
    "resolve_worker_argv0",
    "restart_payload_from_cli_options",
    "stamp_cli_run_id",
    "terminate_asyncio_process_tree",
    "wait_for_asyncio_process_or_kill_tree",
    "worker_bin_folder",
    "worker_path_env",
]
