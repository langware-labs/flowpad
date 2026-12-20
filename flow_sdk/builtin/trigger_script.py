"""Script triggers — a background process that fires its own rule.

A trigger file with a ``script`` block is a TAG row (``tag_pattern`` is ``SCRIPT_FIRE_TAG``,
``tag_target`` the row itself) plus ``script_commands``. The tag half is armed like any TAG
trigger; this module is the other half: ONE process per rule, started while the rule is on and
stopped when it goes off, is edited, is deleted, or the backend stops.

The process fires the rule with ``flow trigger fire --data '<json>'``, which posts the tag to the
relay route (``tags/relay.py``). From there it is an ordinary tag fire: gate, storm cap, wizard.

A process that ends is started again when the rule says ``restart: on_exit`` — unless it ended
within ``MIN_UPTIME_SECONDS`` of starting. That is a script that cannot run (a missing
interpreter, a syntax error): starting it again would only repeat the failure, so it is left
stopped and the reason is logged. Turning the rule off and on starts it again.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from flow_sdk.schema.data_spec.trigger_types import DEFAULT_SCRIPT_RESTART

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.builtin.trigger import Trigger

logger = logging.getLogger(__name__)

#: A process that ends sooner than this after starting is not started again.
MIN_UPTIME_SECONDS = 5.0

#: How much of a process's output is read at a time, and the most of an unfinished line that is kept.
DRAIN_CHUNK_BYTES = 65536


@dataclass
class ScriptRun:
    """One rule's live background process."""

    command: str
    restart: str
    supervisor: "asyncio.Task[None]" = field(init=False, repr=False)
    process: Optional[asyncio.subprocess.Process] = field(default=None, repr=False)


#: trigger id -> its background process.
_runs: dict[str, ScriptRun] = {}


def bind_script_tag(trigger: "Trigger") -> None:
    """A row made or edited on the screen (no file) that has a script: make it the tag row a script
    trigger is — the fire tag, aimed at the row itself. A row with no script is left as it is."""
    if trigger.script_commands:
        from flow_sdk.schema.data_spec.trigger_types import (  # noqa: PLC0415
            SCRIPT_FIRE_TAG,
            TriggerType,
            script_fire_target,
        )

        trigger.trigger_type = TriggerType.TAG
        trigger.tag_pattern = SCRIPT_FIRE_TAG
        trigger.tag_target = script_fire_target(str(trigger.id))


def script_command(trigger: "Trigger") -> Optional[str]:
    """This machine's command for the rule's process, or None when it has none here."""
    command = (trigger.script_commands or {}).get(sys.platform, "").strip()
    return command or None


def script_workdir(trigger: "Trigger") -> Path:
    """Where the process runs: the trigger's own folder, else its data folder (a rule with no file)."""
    return Path(trigger.asset_ref) if trigger.asset_ref else trigger.data_dir


async def sync_trigger_script(trigger: "Trigger", *, replace: bool) -> None:
    """Make the rule's process match the rule: running while it is on and has a command for this
    machine, stopped otherwise. Idempotent — a re-index leaves a running process alone.
    ``replace=True`` (a create, an edit, a switch) starts it afresh."""
    trigger_id = str(trigger.id)
    command = script_command(trigger) if trigger.enabled else None
    restart = trigger.script_restart or DEFAULT_SCRIPT_RESTART
    run = _runs.get(trigger_id)
    stale = run is not None and (
        replace or command is None or run.command != command or run.restart != restart or run.supervisor.done()
    )
    if stale:
        await stop_trigger_script(trigger_id)
    if command is not None and trigger_id not in _runs:
        run = ScriptRun(command=command, restart=restart)
        _runs[trigger_id] = run
        run.supervisor = asyncio.create_task(
            _supervise(run, trigger_id, trigger.name or trigger_id, script_workdir(trigger)),
            name=f"trigger-script-{trigger_id}",
        )


async def stop_trigger_script(trigger_id: str) -> None:
    """End the rule's process and everything it started. A rule with none is not an error."""
    run = _runs.pop(trigger_id, None)
    if run is not None:
        run.supervisor.cancel()
        await asyncio.gather(run.supervisor, return_exceptions=True)
        process = run.process
        if process is not None and process.returncode is None:
            from flow_sdk.core.app_ports import kill_trees  # noqa: PLC0415

            # By pid, through psutil: Windows has no process group, and the command runs under a shell.
            await asyncio.to_thread(kill_trees, [process.pid])
            logger.info("Script trigger %s: process %s stopped", trigger_id, process.pid)


async def stop_trigger_scripts() -> None:
    """Backend shutdown: no rule's process outlives the backend that started it."""
    await asyncio.gather(*(stop_trigger_script(trigger_id) for trigger_id in list(_runs)))


async def _supervise(run: ScriptRun, trigger_id: str, name: str, workdir: Path) -> None:
    """Run the command; start it again when it ends, as the rule's ``restart`` says."""
    keep_running = True
    while keep_running:
        started = time.monotonic()
        try:
            run.process = await _spawn(run.command, trigger_id, name, workdir)
        except (OSError, ValueError) as exc:
            logger.warning("Script trigger %s: could not start %r: %s", name, run.command, exc)
            keep_running = False
        else:
            logger.info("Script trigger %s: started pid=%s: %s", name, run.process.pid, run.command)
            last_line = await _drain(run.process, name)
            returncode = await run.process.wait()
            uptime = time.monotonic() - started
            keep_running = run.restart == "on_exit" and uptime >= MIN_UPTIME_SECONDS
            logger.warning(
                "Script trigger %s: process ended with code %s after %.1fs (%s)%s",
                name,
                returncode,
                uptime,
                "starting it again" if keep_running else "not started again",
                f": {last_line}" if last_line else "",
            )


async def _spawn(command: str, trigger_id: str, name: str, workdir: Path) -> asyncio.subprocess.Process:
    """Start the command under this platform's shell, in its own process group where there is one.

    ``TRIGGER_ID`` is how ``flow trigger fire`` knows which rule to fire; ``flow_env`` is how the
    process reaches THIS Flowpad — the same variables a trigger's ``run_script`` gets."""
    from flow_sdk.core.compute.exec import OWN_GROUP, command_env  # noqa: PLC0415

    pipes = {
        "cwd": str(workdir),
        "env": command_env({"TRIGGER_ID": trigger_id, "TRIGGER_NAME": name}),
        "stdin": asyncio.subprocess.DEVNULL,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.STDOUT,
    }
    if sys.platform == "win32":
        process = await asyncio.create_subprocess_exec(
            "powershell", "-NoProfile", "-NonInteractive", "-Command", command, **pipes
        )
    else:
        process = await asyncio.create_subprocess_shell(command, **OWN_GROUP, **pipes)
    return process


async def _drain(process: asyncio.subprocess.Process, name: str) -> str:
    """Read the process's output to its end, so a full pipe never blocks it. Returns the last line —
    what a script that could not run said."""
    debug = logger.isEnabledFor(logging.DEBUG)
    last_line = b""
    pending = b""
    # By chunk, not by line: a line longer than the stream's limit must not end the read.
    while chunk := await process.stdout.read(DRAIN_CHUNK_BYTES):
        *lines, pending = (pending[-DRAIN_CHUNK_BYTES:] + chunk).split(b"\n")
        for raw in lines:
            if raw.strip():
                last_line = raw
                if debug:
                    logger.debug("Script trigger %s: %s", name, raw.decode(errors="replace").rstrip())
    tail = pending if pending.strip() else last_line
    return tail.decode(errors="replace").rstrip()
