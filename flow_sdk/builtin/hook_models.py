"""Shared models for hook and trigger functionality.

This module contains models used by both AgentHook and Trigger
to avoid circular imports.
"""

import asyncio
import inspect
import logging
import os
import re
import stat
import sys
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.schema.data_spec.returned_value_spec import CliResult

from pydantic import BaseModel, PrivateAttr

from flow_sdk._compat import StrEnum
from flow_sdk.builtin.change_event import ChangeEvent
from flow_sdk.claude_hook_events.hook_event_data import HookEventData as HookEventData
from flow_sdk.schema.data_spec.trigger_action import ActionType, TriggerAction
from flow_sdk.utils.process_tree import CAN_KILLPG, kill_process_tree

_log = logging.getLogger(__name__)

_DEFAULT_SCRIPT_TIMEOUT_S = 30.0

# POSIX-only: Windows has no process groups in this sense, so there the script
# is spawned and killed as a lone child (a Windows script that forks a detached
# grandchild can still outlive its timeout — a known gap, not a regression).
#
# Deliberately NOT cli_drivers' psutil-based `terminate_asyncio_process_tree`,
# which solves the same failure mode for CLI workers: that one is keyed on a
# per-launch run_id marker and knows about npm wrapper processes, neither of
# which a one-shot trigger script has, and it sits a layer above this module.


def _kill_script_tree(proc) -> None:
    """SIGKILL the timed-out script AND everything it forked.

    The rule and the reason it exists now live in one place — see
    ``flow_sdk/utils/process_tree``; the wizard runner needs the same discipline
    and cannot import this module (it holds entities).
    """
    kill_process_tree(proc)


class RelationshipSubAction(StrEnum):
    """Sub-actions for relationship operations."""

    ADD = "add"
    REMOVE = "remove"


class ErrorMessage(StrEnum):
    """Common error messages for API responses."""

    REQUEST_INFO_NOT_AVAILABLE = "Request info not available"
    REQUEST_BODY_REQUIRED = "Request body is required"
    AGENT_HOOK_ID_REQUIRED = "agent_hook_id is required in request body"
    TRIGGER_ID_REQUIRED = "trigger_id is required in request body"
    INVALID_AGENT_HOOK_ID_FORMAT = "Invalid agent_hook_id format"
    INVALID_TRIGGER_ID_FORMAT = "Invalid trigger_id format"
    UNKNOWN_SUB_ACTION = "Unknown sub-action"
    METHOD_NOT_ALLOWED = "Method not allowed for action"


class SuccessMessage(StrEnum):
    """Common success messages for API responses."""

    AGENT_HOOK_CONNECTED = "Agent hook connected successfully"
    AGENT_HOOK_DISCONNECTED = "Agent hook disconnected successfully"
    TRIGGER_CONNECTED = "Trigger connected successfully"
    TRIGGER_DISCONNECTED = "Trigger disconnected successfully"


class ExecutedAction(BaseModel):
    """Result of executing a trigger action."""

    trigger_id: str
    trigger_name: str
    action_type: ActionType
    counter: int
    # Keep invocation evidence out of the existing hook wire response.
    _execution: Any = PrivateAttr(default=None)


class WebhookHandleResult(BaseModel):
    """Result of handling an agent hook webhook."""

    status: str
    matched_triggers: int
    executed_actions: list[Any]
    agentic_process_id: Optional[str] = None
    flow_id: Optional[str] = None
    session_id: Optional[str] = None


class TriggerActionHandler(ABC):
    """Base class for trigger action handlers.

    All handlers receive a `changes: list[ChangeEvent]`. Schedule/hook fires
    pass an empty list; FSOp fires pass 1..N events per debounce window.
    """

    @abstractmethod
    async def execute(
        self,
        trigger: Any,
        action: Optional["TriggerAction"] = None,
        changes: Optional[list["ChangeEvent"]] = None,
    ) -> None:
        """Execute the action on the trigger."""
        pass


class NopActionHandler(TriggerActionHandler):
    """Handler for NOP action - does nothing."""

    async def execute(
        self, trigger: Any, action: Optional["TriggerAction"] = None, changes: Optional[list["ChangeEvent"]] = None
    ) -> None:
        pass


class NotifyEntityActionHandler(TriggerActionHandler):
    """Handler for NOTIFY_ENTITY action — bumps trigger.counter by 1 ONLY when
    invoked from a context that didn't already count (i.e. HOOK triggers via
    `Trigger.execute_action`, which calls `handler.execute(self)` with no
    `changes` kwarg). FSOp `_fire` and Schedule `_fire_schedule_job` both pass
    an explicit `changes` list (possibly empty) AND already incremented the
    counter themselves — double-counting them was a pre-existing bug that the
    batch refactor would have amplified to `2 * len(changes)`.
    """

    async def execute(
        self, trigger: Any, action: Optional["TriggerAction"] = None, changes: Optional[list["ChangeEvent"]] = None
    ) -> None:
        if changes is None:
            trigger.counter += 1


class CallbackActionHandler(TriggerActionHandler):
    """Handler for CALLBACK action — dispatches to a Python handler registered
    via `@trigger_callbacks.register(name)`.

    Invokes `cb(trigger, changes)`. Sync handlers are called directly; async
    handlers are awaited. Missing callback name → warning logged, no crash.
    Exceptions raised by the user's handler propagate out — the fire-loop is
    responsible for isolating them and continuing to the next action.
    """

    async def execute(
        self,
        trigger: Any,
        action: Optional["TriggerAction"] = None,
        changes: Optional[list["ChangeEvent"]] = None,
    ) -> None:
        if action is None or action.callback_name is None:
            _log.warning("CALLBACK action on %s has no callback_name", getattr(trigger, "name", "?"))
            return
        from flow_sdk.builtin import trigger_callbacks  # avoid circular import at module load

        cb = trigger_callbacks.get(action.callback_name)
        if cb is None:
            _log.warning(
                "CALLBACK on %s: no handler registered for name %r",
                getattr(trigger, "name", "?"),
                action.callback_name,
            )
            return
        result = cb(trigger, changes or [])
        if inspect.isawaitable(result):
            await result


def _ensure_executable(path: Path) -> None:
    """chmod +x (owner/group/other); idempotent — skips when any exec bit is set."""
    mode = path.stat().st_mode
    if mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH):
        return
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


async def _exec_script(
    script_path: Path,
    trigger: Any,
    changes: Optional[list["ChangeEvent"]],
    timeout_seconds: float = _DEFAULT_SCRIPT_TIMEOUT_S,
) -> "CliResult":
    """Run an external script via asyncio.create_subprocess_exec. Never raises:
    a script that cannot start, fails or hangs is a ``CliResult`` (``command`` is
    the path that actually ran).

    Env vars: TRIGGER_ID / TRIGGER_NAME / CHANGES_COUNT / FIRST_CHANGED_PATH /
    FIRST_CHANGE_TYPE for quick access; the full batch is serialized to a
    tempfile (cross-platform via tempfile.NamedTemporaryFile) and its path
    passed via CHANGES_JSON_PATH so scripts that need the batch can read it.
    FLOWPAD_PYTHON (the interpreter that can ``import flow_sdk``), FLOWPAD_FLOW and
    FLOW_INSTANCE (``flow_env``) say how to reach THIS Flowpad, the same three a
    worker gets: a script that writes dataset rows through the Python SDK must not
    guess an interpreter, and a ``flow`` call must reach the backend that fired it.

    Captures stdout/stderr whole. Kills the
    process at `timeout_seconds`. Cleans up the tempfile after the subprocess.
    """
    import json
    import tempfile

    changes = changes or []
    first = changes[0] if changes else None
    payload = [{"path": str(c.path), "change_type": c.change_type} for c in changes]

    # Captured up-front so the outer finally can clean up even if
    # tempfile setup or json.dump/flush raises midway.
    changes_json_path: str | None = None
    try:
        tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8")
        # tmp.name is valid as soon as NamedTemporaryFile returns; capture it
        # before the dump so a json.dump / flush failure still hits cleanup.
        changes_json_path = tmp.name
        try:
            json.dump(payload, tmp)
            tmp.flush()
        finally:
            tmp.close()

        from flow_sdk.core.compute.exec import flow_env  # noqa: PLC0415

        env = {
            **os.environ,
            "TRIGGER_ID": str(getattr(trigger, "id", "")),
            "TRIGGER_NAME": str(getattr(trigger, "name", "")),
            "CHANGES_COUNT": str(len(changes)),
            "FIRST_CHANGED_PATH": str(first.path) if first else "",
            "FIRST_CHANGE_TYPE": first.change_type if first else "",
            "CHANGES_JSON_PATH": changes_json_path,
            "FLOWPAD_PYTHON": sys.executable,
            **flow_env(),
        }
        from flow_sdk.schema.data_spec.returned_value_spec import CliResult  # noqa: PLC0415

        t0 = time.monotonic()
        try:
            proc = await asyncio.create_subprocess_exec(
                str(script_path),
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(Path(script_path).parent),
                # Own process GROUP so a timeout can kill the whole tree — see
                # _kill_script_tree() for why the child alone is not enough.
                start_new_session=CAN_KILLPG,
            )
        except (OSError, ValueError) as exc:
            return CliResult.of_process(str(script_path), None, "", f"{type(exc).__name__}: {exc}")
        timed_out = False
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
        except asyncio.TimeoutError:
            _kill_script_tree(proc)
            timed_out = True
            try:
                stdout, stderr = await proc.communicate()
            except Exception:
                stdout, stderr = b"", b""
        return CliResult.of_process(
            str(script_path),
            proc.returncode,
            stdout.decode(errors="replace") if stdout else "",
            stderr.decode(errors="replace") if stderr else "",
            timed_out=timed_out,
            duration_s=time.monotonic() - t0,
        )
    finally:
        if changes_json_path is not None:
            try:
                os.unlink(changes_json_path)
            except OSError:
                pass


async def _script_at(given: str, trigger: Any) -> Optional[Path]:
    """The script ``given`` names, when it is on disk: an absolute path as it is, a relative one under
    the trigger's project folder (``trigger.project_id``). None when there is no such file."""
    path = Path(given)
    if path.is_absolute():
        return path if path.exists() else None
    from flow_sdk.diagnose.runner import project_path_of  # noqa: PLC0415

    root = await project_path_of(getattr(trigger, "project_id", None))
    if root and (Path(root) / path).exists():
        return Path(root) / path
    return None


class RunScriptActionHandler(TriggerActionHandler):
    """Subprocess-execute a script. Source order: external `action.script_path` →
    embedded `trigger.data_dir / action.script_filename` → warn + no-op.

    One subprocess per fire (i.e. per debounce batch), not per event. The full
    batch is delivered via CHANGES_JSON_PATH; FIRST_* env vars give quick access
    to the head of the batch for simple scripts.

    Always answers a ``CliResult`` — never ``None``: a script that is not where
    the trigger says is NOT_FOUND, a call with no action NOT_APPLICABLE.
    """

    async def execute(
        self,
        trigger: Any,
        action: Optional["TriggerAction"] = None,
        changes: Optional[list["ChangeEvent"]] = None,
        timeout_seconds: float = _DEFAULT_SCRIPT_TIMEOUT_S,
    ) -> "CliResult":
        from flow_sdk.schema.data_spec.returned_value_spec import CliResult  # noqa: PLC0415

        name = getattr(trigger, "name", "?")

        def missing(message: str, command: str = "") -> "CliResult":
            _log.warning("RUN_SCRIPT on %s: %s", name, message)
            return CliResult.not_found(message, command=command)

        if action is None:
            _log.warning("RUN_SCRIPT on %s: no action supplied", name)
            return CliResult.not_applicable("No action was supplied, so there is no script to run.")

        # Resolution mode 1: external script path (preferred if it exists on disk). A relative one is
        # the trigger's project's: a trigger checked into a project runs the same on every clone.
        if action.script_path:
            ext = await _script_at(action.script_path, trigger)
            if ext is not None:
                return await _exec_script(ext, trigger, changes, timeout_seconds=timeout_seconds)
            # External path was set but file is missing — fall through to embedded.

        # Resolution mode 2: embedded script in trigger's data folder.
        if action.script_filename:
            data_dir = getattr(trigger, "data_dir", None)
            if data_dir is None:
                return missing(f"script {action.script_filename} is named but the trigger has no data folder.")
            embedded = Path(data_dir) / action.script_filename
            if not embedded.exists():
                return missing(f"embedded script {action.script_filename} does not exist in {data_dir}.", str(embedded))
            # Ensure +x before exec (embedded files won't have it from write_file).
            _ensure_executable(embedded)
            return await _exec_script(embedded, trigger, changes, timeout_seconds=timeout_seconds)

        return missing("no script_path on disk and no script_filename.", action.script_path or "")


class RunAgentActionHandler(TriggerActionHandler):
    """Handler for RUN_AGENT — run an Agent headlessly with the action's prompt.

    The agent comes from the action's ``target_type_id``, else the trigger's
    own parent: a trigger nested inside an agent folder runs that agent, the
    same containment rule ``run_wizard`` uses. The run goes through
    ``Agent.launch``, so the agent's worker, model, system prompt and MCP
    servers all apply, and it is born headless and tab-less.

    Deliberately no unattended trust gate (``_run_wizard_trigger`` has one): an
    enabled trigger on an indexed agent runs, on whichever machine indexed it.

    Answers the launch's ``PromptResult`` — its ``executor`` is how the fire
    logs the run — and never ``None``: another machine's place is
    NOT_APPLICABLE, a place switched off REFUSED. A missing prompt, or no agent
    to run, is a broken trigger document, and raises (reported as
    ``trigger.failed``).
    """

    async def execute(
        self,
        trigger: Any,
        action: Optional["TriggerAction"] = None,
        changes: Optional[list["ChangeEvent"]] = None,
    ) -> Any:
        from flow_sdk.builtin.agent_registry import get_agent  # noqa: PLC0415 — entity layer imports this module
        from flow_sdk.builtin.agent_serve import workdir_for  # noqa: PLC0415
        from flow_sdk.schema.data_spec.returned_value_spec import PromptResult  # noqa: PLC0415

        prompt = str(getattr(action, "prompt", "") or "").strip()
        if not prompt:
            raise ValueError(f"RUN_AGENT on {getattr(trigger, 'name', '?')!r} has no prompt")

        agent = None
        for candidate in (getattr(action, "target_type_id", None), getattr(trigger, "parent_type_id", None)):
            # By TypeId — or by name, as the form's "Run a skill" saves the shipped prompt worker.
            agent = await get_agent(str(candidate or ""))
            if agent is not None:
                break
        if agent is None:
            # The document names nothing runnable — a broken trigger, like a
            # missing prompt; raising is what reports it as `trigger.failed`.
            raise LookupError(f"RUN_AGENT on {getattr(trigger, 'name', '?')!r}: no agent to run")

        from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

        runs_on = str(getattr(trigger, "runs_on", "") or "")
        if runs_on:
            from flow_sdk.builtin.agent_places import place_of  # noqa: PLC0415

            deployment = await place_of(agent, runs_on, local=True)
            if deployment is None:
                return PromptResult.not_applicable(
                    f"RUN_AGENT on {getattr(trigger, 'name', '?')!r}: place {runs_on} is not "
                    "this agent's place on this machine."
                )
        else:
            # Resolved once here and handed to `launch`, which would otherwise resolve it again.
            deployment = await agent.local_deployment()
        # A place can be switched off on its own; a schedule on it is then a QUIET
        # refusal, checked here before `launch` — which would refuse too, but only
        # after announcing a run: every tick of a schedule on a switched-off place
        # would emit `agent.run.requested` / `failed`.
        if not agent.enabled:
            return PromptResult.refused(
                f"RUN_AGENT on {getattr(trigger, 'name', '?')!r}: agent {agent.name!r} is disabled "
                f"on place {deployment.id}."
            )
        deliver_to = str(getattr(trigger, "deliver_to", "") or "")
        if deliver_to:
            from flow_sdk.sources.hub_conversations import try_read_agent_login  # noqa: PLC0415

            if try_read_agent_login() is not None:
                # An Identity may not open a conversation; only a Flowpad cloud schedule gets one made for it.
                raise ValueError(
                    f"RUN_AGENT on {getattr(trigger, 'name', '?')!r}: this machine is signed in as an agent, which "
                    "cannot open a conversation to deliver into. Make it a Flowpad cloud schedule."
                )
            prompt = scheduled_delivery_prompt(prompt, deliver_to, str(getattr(trigger, "name", "") or agent.name))
        answer = await agent.launch(
            prompt,
            deployment=deployment,
            name=f"{getattr(trigger, 'name', '') or agent.name} · scheduled",
            workdir=await workdir_for(agent),
            context_data={"trigger_id": str(getattr(trigger, "id", "") or "")},
        )
        if not answer.ok:
            _log.info("RUN_AGENT on %s: %s", getattr(trigger, "name", "?"), answer.detail)
            return answer
        # A launched run is never finished by anyone: `launch` returns at
        # scheduling time and the lifecycle stays RUNNING forever, so the run
        # history showed every scheduled run as still running. Supervise it to
        # its end — detached, because a "Run now" fires inside a request whose
        # transaction is gone by the time the turn ends.
        from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415

        process = await AgenticProcess.get_by_typeid(answer.executor)
        if process is not None:
            create_detached_task(_finish_agent_run(process), name=f"run-agent-finish-{str(process.id)[:8]}")
        return answer


def scheduled_delivery_prompt(prompt: str, deliver_to: str, title: str) -> str:
    """*prompt* plus where the result goes: a NEW conversation with *deliver_to* for this run. The agent chooses
    the format -- a plain message on a quiet day, an app or a file on a busy one.

    For a machine signed in as a person; both values are pasted into a command line, so *deliver_to* must be an
    address (``ValueError``) and *title* loses what a shell reads."""
    from flow_sdk.schema.data_spec.trigger_action import delivery_address  # noqa: PLC0415

    deliver_to = delivery_address(deliver_to)
    title = re.sub(r'["`$\\\r\n]+', " ", title).strip()
    return (
        f"{prompt}\n\n"
        f"(This is a scheduled run, started by the clock, not by a person. Deliver the result as a NEW "
        f'conversation with {deliver_to}: `flow conversation new {deliver_to} "<result>" --title "{title} · <date>"`. '
        "You decide the format: short text when there is little to say; when there is a lot, send a small app "
        "(one self-contained file named app.html, attached with `--file app.html` to `flow conversation send`) "
        "or a file. Do not post into an older conversation.)"
    )


async def _finish_agent_run(process: Any) -> None:
    """Wait for the run's turn to reach a terminal state, then end its lifecycle:
    STOPPED when the worker completed, FAILED when it errored. The same one-shot
    shape as the ingest agent driver (``wait`` then ``exit``)."""
    from flow_sdk.builtin.agentic_process.session_status import is_session_error  # noqa: PLC0415

    try:
        await process.wait()
        if is_session_error(process.status):
            return
        # The turn's own end already wrote how it went (``ready.done`` / ``error.turn.*``).
        await process.exit()
    except Exception:
        _log.exception("RUN_AGENT: could not finish run %s", getattr(process, "id", "?"))


def callback_text(trigger_id: str, prompt: str, repeat: str = "") -> str:
    """What a session reads when a trigger it set calls it back, as one line. ``repeat`` says where a
    repeating one stands ("run 2 of 3, every 10m"), so the session does not schedule it again."""
    where = f" ({repeat} — it repeats by itself; do not schedule it again)" if repeat else ""
    return (
        f"This is trigger {trigger_id} callback{where}: {' '.join(prompt.split())} "
        "(You set this earlier in this session. Before acting, check it is still relevant and still "
        "makes sense; if it is not, say so in one line and do nothing else.)"
    )


def _repeat_words(trigger: Any) -> str:
    """ "run 2 of 3, every 10s" for a repeating schedule; "" for anything that runs once."""
    from flow_sdk.automations.lifecycle import run_limit  # noqa: PLC0415

    limit = run_limit(trigger)
    if limit == 1 or str(getattr(trigger, "trigger_type", "")) != "schedule":
        return ""
    run = f"run {trigger.counter or 0}" + (f" of {limit}" if limit else "")
    every = f"every {trigger.expr}" if trigger.sched_trigger_type == "interval" else f"on {trigger.expr}"
    return f"{run}, {every}"


async def _still_waiting(trigger: Any, process: Any) -> str:
    """The session's other callbacks, so it turns each off once everything it waited for is handled."""
    from flow_sdk.builtin.trigger import callback_ids, pending_callbacks  # noqa: PLC0415

    if not set(callback_ids(process)) - {str(trigger.id)}:
        return ""
    rows = [t for t in await pending_callbacks(process) if str(t.id) != str(trigger.id)]
    if not rows:
        return ""
    listed = "; ".join(f"{t.id} ({_kind(t)}): {t.name}" for t in rows)
    return (
        f"Your other triggers still waiting: {listed}. When every outcome they wait for is handled, turn "
        "each off with `flow process unschedule <id>`; keep only the ones still awaited."
    )


def _kind(trigger: Any) -> str:
    if trigger.awaits_reply:
        return "reply"
    return "repeat" if trigger.sched_trigger_type in ("interval", "cron") else "once"


class PromptProcessActionHandler(TriggerActionHandler):
    """Handler for PROMPT_PROCESS — call back into the session that set the trigger.

    The session is the action's ``target_type_id``. It is started when stopped and gets the
    prompt once idle (``AgenticProcess.deliver_when_idle``); the answer is admission, like
    every launch-only action. A session that no longer exists is NOT_FOUND — a failed run.
    """

    async def execute(
        self,
        trigger: Any,
        action: Optional["TriggerAction"] = None,
        changes: Optional[list["ChangeEvent"]] = None,
        event: Any = None,
    ) -> Any:
        from flow_sdk.schema.data_spec.returned_value_spec import PromptResult  # noqa: PLC0415

        prompt = str(getattr(action, "prompt", "") or "").strip()
        if not prompt:
            raise ValueError(f"PROMPT_PROCESS on {getattr(trigger, 'name', '?')!r} has no prompt")
        process = await trigger.target_process()
        if process is None:
            return PromptResult.not_found("The session this was set from no longer exists.")
        text = callback_text(str(getattr(trigger, "id", "") or ""), prompt, _repeat_words(trigger))
        if getattr(trigger, "awaits_reply", None):
            from flow_sdk.builtin.reply_callbacks import reply_text  # noqa: PLC0415

            text = f"{text}\n{await reply_text(trigger, event)}".strip()
        text = f"{text}\n{await _still_waiting(trigger, process)}".strip()
        from flow_sdk.builtin.agentic_process.prompt_queue import CALLBACK_SOURCE  # noqa: PLC0415

        return await process.deliver_when_idle(text, source=CALLBACK_SOURCE, trigger=trigger)


class RemindActionHandler(TriggerActionHandler):
    """Handler for REMIND — a person's reminder: the thing is back on "needs you". The prompt they wrote for a
    session (optional) is sent as their own words, not as a trigger's callback text."""

    async def execute(
        self,
        trigger: Any,
        action: Optional["TriggerAction"] = None,
        changes: Optional[list["ChangeEvent"]] = None,
    ) -> Any:
        from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415
        from flow_sdk.builtin.needs_you_mark import NeedsYouMark  # noqa: PLC0415
        from flow_sdk.core.entity.entity_model import Entity  # noqa: PLC0415
        from flow_sdk.schema.data_spec.returned_value_spec import PromptResult  # noqa: PLC0415

        process = await Entity.get_by_typeid(action.target_type_id)
        if not isinstance(process, AgenticProcess):  # another kind of thing, or one that is gone
            await NeedsYouMark.bring_back(str(trigger.id))
            return PromptResult.satisfied("Back on Needs you.", value_present=False)
        await process.set_remind_due(True)
        if not action.prompt:
            return PromptResult.satisfied("Back on Needs you.", executor=str(process.typeid), value_present=False)
        return await process.deliver_when_idle(action.prompt, source=REMINDER_SOURCE)


#: The ``source`` of a prompt a person's reminder sent.
REMINDER_SOURCE = "reminder"


_ACTION_HANDLERS: dict[ActionType, TriggerActionHandler] = {
    ActionType.NOP: NopActionHandler(),
    ActionType.NOTIFY_ENTITY: NotifyEntityActionHandler(),
    ActionType.RUN_SCRIPT: RunScriptActionHandler(),
    ActionType.CALLBACK: CallbackActionHandler(),
    ActionType.RUN_AGENT: RunAgentActionHandler(),
    ActionType.PROMPT_PROCESS: PromptProcessActionHandler(),
    ActionType.REMIND: RemindActionHandler(),
}


def get_action_handler(action_type: ActionType) -> TriggerActionHandler | None:
    """Get the handler for an action type."""
    return _ACTION_HANDLERS.get(action_type)
