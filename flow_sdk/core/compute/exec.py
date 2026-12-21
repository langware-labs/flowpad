"""Run one wizard command and report how it exited.

Stdlib, asyncio and ``DataSpec`` — no Entity import, no registry import. That
is what lets the runner's tests exercise the whole state machine in
milliseconds with a stub in this module's place.

The subprocess discipline is ported from ``hook_models._exec_script``, which
learned it the hard way: killing the child alone leaves its forks holding the
stdout pipe open, so the follow-up ``communicate()`` blocks for as long as they
run and ``timeout_seconds`` bounds nothing. Killing the whole process group is
what makes the timeout real.

Shell string, not argv, and deliberately: the per-OS values are one-liners with
pipes and redirects (``command -v git >/dev/null 2>&1``), the same contract as
``CapabilitySpec.install_commands``. ``win32`` is POWERSHELL rather than
cmd.exe, because that is what the built-in terminal spawns there.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from flow_sdk import toplog
from flow_sdk.schema.data_spec.returned_value_spec import CliResult, last_line  # noqa: F401 -- last_line is re-exported
from flow_sdk.utils.process_tree import CAN_KILLPG, kill_process_tree

# Spawn kwargs for a child in its own process GROUP but this process's SESSION. ``preexec_fn``, not
# ``process_group=0``: uvloop's subprocess refuses ``process_group`` ("unexpected kwargs").
OWN_GROUP: dict = {"preexec_fn": os.setpgrp} if CAN_KILLPG else {}

logger = logging.getLogger(__name__)


async def _waited(proc) -> int:
    code = await proc.wait()
    toplog.log("shell_exec", "reaped pid=%s returncode=%s", proc.pid, code)
    return code


async def _spawn(command: str, *, cwd: str, env: dict, platform: str):
    if platform == "win32":
        return await asyncio.create_subprocess_exec(
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            command,
            cwd=cwd,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.DEVNULL,
        )
    return await asyncio.create_subprocess_shell(
        command,
        cwd=cwd,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.DEVNULL,
        # Its own process GROUP, so a timeout can kill the whole tree — and never its own SESSION: a tool
        # that grants a sign-in to the session that asked (1Password's CLI) would ask again on every command.
        **OWN_GROUP,
    )


def flow_env() -> dict[str, str]:
    """How a command reaches THIS Flowpad: ``$FLOWPAD_FLOW`` is this install's ``flow`` and
    ``FLOW_INSTANCE`` this process's instance, and ``FLOWPAD_PYTHON`` its SDK interpreter.

    A step that asks Flowpad something (``"$FLOWPAD_FLOW" source step …``) must reach the backend
    that is running it — not whichever ``flow`` is first on PATH, and not the ``prod`` instance an
    unset ``FLOW_INSTANCE`` means. PATH is left alone: a check such as "is python3 on PATH" must
    see the machine's PATH, not this install's.

    Under the ``test`` instance, ``TestInstanceSettings`` defaults its sandbox to
    ``<tempdir>/flowpad-test-<pid>`` when ``FLOWPAD_TEST_SANDBOX`` is unset. Exporting the parent's
    sandbox alongside ``FLOW_INSTANCE=test`` keeps spawned children on the same ``.flow`` tree
    instead of minting an isolated ``flowpad-test-<child_pid>`` directory.
    """
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415
    from flow_sdk.instance_settings.test_settings import (  # noqa: PLC0415
        ENV_FLOWPAD_TEST_SANDBOX,
        TestInstanceSettings,
    )

    settings = get_instance_settings()
    script = Path(sys.executable).parent / ("flow.exe" if sys.platform == "win32" else "flow")
    env = {"FLOW_INSTANCE": settings.instance_name, "FLOWPAD_PYTHON": sys.executable}
    if isinstance(settings, TestInstanceSettings):
        env[ENV_FLOWPAD_TEST_SANDBOX] = str(settings.user_home)
    if script.exists():
        env["FLOWPAD_FLOW"] = str(script)
    return env


async def _drain(stream: asyncio.StreamReader, on_output: Optional[Callable[[str], None]], name: str = "") -> bytes:
    """Read a stream to EOF, telling ``on_output`` the latest line each time bytes arrive.

    A plain ``read()`` would answer only at the end, so nothing could say the command was still
    producing output. An observer that raises is ignored: reporting must never fail the command.
    """
    chunks: list[bytes] = []
    while True:
        chunk = await stream.read(4096)
        if not chunk:
            toplog.log("shell_exec", "%s EOF", name)
            return b"".join(chunks)
        chunks.append(chunk)
        if on_output is not None:
            try:
                on_output(last_line(chunk.decode("utf-8", "replace")))
            except Exception:  # noqa: BLE001
                logger.debug("shell output observer failed", exc_info=True)


def command_env(extra_env: Optional[dict] = None) -> dict[str, str]:
    """The env one command runs with: this process's, plus the run's identity, plus the caller's.

    Unbuffered Python: stdout is a pipe here, so Python block-buffers it, and the kill on a
    timeout drops the buffer -- a step that printed and then hung would report nothing at all.
    The caller's env still wins."""
    return {**os.environ, "PYTHONUNBUFFERED": "1", **flow_env(), **(extra_env or {})}


async def run_shell(
    command: str,
    *,
    timeout_seconds: float,
    workdir: Path,
    extra_env: Optional[dict] = None,
    platform: str = "",
    stop: Optional[asyncio.Event] = None,
    on_output: Optional[Callable[[str], None]] = None,
    on_spawn: Optional[Callable[[int], None]] = None,
    fresh: bool = False,  # noqa: ARG001 -- every command here IS a fresh process (see ``SharedShell``)
) -> CliResult:
    """Run one shell one-liner. Never raises — a failure IS the result.

    ``on_output`` is called with the latest line each time the command writes to stdout or stderr:
    the one real sign of life a shell step gives, so a caller can tell a quiet install from a hung
    one, and say what it is doing. ``on_spawn`` is
    told the process id once it exists, so a caller can look at what the command has started (a
    window an installer opened) while it runs.

    ``stdin`` is DEVNULL on purpose. An installer that decides to ask a
    question must fail on a closed stdin rather than block a headless run
    forever waiting for an answer nobody is there to give.

    ``fresh`` asks for a process of its own, closed stdin and all -- what an installer needs. Every
    command here already is one; a shell that shares one process across commands honours it.

    Setting *stop* ends the run early, the same way a timeout does: the whole
    process group is killed and what it printed is kept. Cancelling the call
    kills the process group too — a cancelled caller must not leave it running.
    """
    platform = platform or sys.platform
    env = command_env(extra_env)
    t0 = time.monotonic()
    try:
        proc = await _spawn(command, cwd=str(workdir), env=env, platform=platform)
    except (OSError, ValueError) as exc:
        # No shell, no powershell, unusable cwd. The step must see a verdict.
        logger.warning("wizard: could not spawn %r: %s", command, exc)
        return CliResult.of_process(command, None, stderr=str(exc), duration_s=time.monotonic() - t0)

    toplog.log("shell_exec", "spawned pid=%s timeout=%ss command=%r", proc.pid, timeout_seconds, command)
    if on_spawn is not None:
        try:
            on_spawn(proc.pid)
        except Exception:  # noqa: BLE001 — an observer must never fail the command
            logger.debug("shell spawn observer failed", exc_info=True)

    timed_out = False
    # Not `wait_for(communicate())`: cancelling communicate on timeout throws
    # away what it had already read, so a command that printed and then hung
    # came back with no output at all — exactly the output that says where it
    # hung. Reading to EOF under a shield keeps it; the kill closes the pipes.
    finished = asyncio.ensure_future(
        asyncio.gather(_drain(proc.stdout, on_output, "stdout"), _drain(proc.stderr, on_output, "stderr"), _waited(proc))
    )
    stopper = asyncio.ensure_future(stop.wait()) if stop is not None else None
    waiters = [finished, stopper] if stopper is not None else [finished]
    try:
        await asyncio.wait(waiters, timeout=timeout_seconds, return_when=asyncio.FIRST_COMPLETED)
    except asyncio.CancelledError:
        # Reap before re-raising, exactly as a timeout does: the kill closes the
        # pipes, and returning earlier leaves the process and its transports open.
        kill_process_tree(proc)
        try:
            await asyncio.shield(finished)
        except BaseException:  # noqa: BLE001 — being cancelled already decided the outcome
            pass
        raise
    finally:
        if stopper is not None:
            stopper.cancel()
    stopped = False
    if not finished.done():
        toplog.log("shell_exec", "deadline pid=%s after %.2fs, killing group", proc.pid, time.monotonic() - t0)
        kill_process_tree(proc)
        stopped = stop is not None and stop.is_set()
        timed_out = not stopped
    try:
        # Already done on the fast path; on the kill path the closed pipes end it.
        stdout, stderr, _ = await finished
    except Exception:  # noqa: BLE001 — the kill already decided the outcome
        stdout, stderr = b"", b""
    # ``of_process`` keeps the END of each stream: that is where the error is.
    return CliResult.of_process(
        command,
        proc.returncode,
        stdout.decode(errors="replace") if stdout else "",
        stderr.decode(errors="replace") if stderr else "",
        timed_out=timed_out,
        duration_s=time.monotonic() - t0,
        detail="The run was stopped." if stopped else "",
    )
