"""A rule as a sentence: When … → Then ….

``describe_when`` and ``describe_then`` read a ``Trigger`` (saved or not) into the
structured parts every surface renders. Names are resolved here — "Run LLM
setup", not "callback builtin_run_llm_setup" — so no surface has to know what a
callback name or a TypeId means.
"""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime
from functools import lru_cache
from typing import Any, Optional

from flow_sdk.schema.data_spec.automation_spec import (
    READY_STEPS,
    USAGE_SUMMARY_OP,
    AutomationActionKind,
    AutomationKind,
    EventWhen,
    FileWhen,
    HookWhen,
    ThenKind,
    ThenPart,
    WhenPart,
)
from flow_sdk.schema.data_spec.trigger_action import ActionType
from flow_sdk.schema.data_spec.trigger_types import MESSAGE_CLASSIFIER, TriggerType

logger = logging.getLogger(__name__)

#: Trigger kinds in the words the screen uses.
KIND_OF: dict[str, AutomationKind] = {
    TriggerType.SCHEDULE.value: "schedule",
    TriggerType.TAG.value: "event",
    TriggerType.FSOP.value: "file",
    TriggerType.HOOK.value: "agent_hook",
}

#: Callbacks that open a wizard; their target is the wizard.
WIZARD_CALLBACKS = frozenset({"builtin_run_wizard", "builtin_run_llm_setup"})


#: What a step makes its automation do (``AutomationMark.action``), the main ones first: a rule that runs an agent
#: and then archives is one that runs an agent.
_ACTION_OF: dict[ThenKind, AutomationActionKind] = {
    "run_agent": "run_agent",
    "run_process": "continue_session",
    "run_script": "run_script",
    "workflow": "start_workflow",
    "open_wizard": "run_setup",
    "builtin_step": "builtin_step",
    "notify": "notify",
    "find_pull_requests": "find_pull_requests",
    "archive": "archive",
    "mark_read": "mark_read",
}


def kind_of(trigger: Any) -> AutomationKind:
    return KIND_OF.get(str(trigger.trigger_type), "agent_hook")


@lru_cache(maxsize=1)
def event_catalog() -> dict[str, tuple[str, str]]:
    """tag name → (title, description), from the shipped tag vocabulary (fixed per process)."""
    from flow_sdk.builtin.tag import SYSTEM_TAG_SEED  # noqa: PLC0415

    return {name: (title, description) for name, title, description in SYSTEM_TAG_SEED}


def describe_event(pattern: str, target: Optional[str] = None,
                   catalog: Optional[dict[str, tuple[str, str]]] = None) -> EventWhen:
    catalog = catalog if catalog is not None else event_catalog()
    title, description = catalog.get(pattern, ("", ""))
    if not title and pattern.endswith(".*"):
        family = catalog.get(pattern[:-2])
        if family:
            title, description = f"Any {family[0].lower()}", family[1]
    return EventWhen(pattern=pattern, title=title, description=description, target=target or None)


def day_and_time(moment: datetime) -> str:
    """"Dec 5, 14:30" in this machine's time zone. The day is not ``%-d``: that is glibc-only and
    Windows' strftime rejects it with "Invalid format string"."""
    local = moment.astimezone()
    return f"{local:%b} {local.day}, {local:%H:%M}"


def life_words(trigger: Any) -> str:
    """" · ran 2 of 4 · until 08:00" while it runs; " · done, ran 3 times" / " · expired" once it ended."""
    from flow_sdk.automations import lifecycle  # noqa: PLC0415

    if str(getattr(trigger, "sched_trigger_type", "")) == "date" and not getattr(trigger, "ended_reason", None):
        return ""
    state, runs, limit = lifecycle.status(trigger), int(trigger.counter or 0), lifecycle.run_limit(trigger)
    if state == "done":
        return f" · done, ran {runs} time{'s' if runs != 1 else ''}"
    if state in ("expired", "cancelled"):
        return f" · {state} after {runs} run{'s' if runs != 1 else ''}"
    parts = [f"ran {runs} of {limit}" if limit else (f"ran {runs}" if runs else "")]
    until = getattr(trigger, "expires_at", None)
    if until:
        parts.append(f"until {day_and_time(until)}")
    return "".join(f" · {p}" for p in parts if p)


def describe_when(trigger: Any, catalog: Optional[dict[str, tuple[str, str]]] = None) -> WhenPart:
    from flow_sdk.automations.decision_subjects import for_pattern  # noqa: PLC0415
    from flow_sdk.automations.schedule import read_schedule, schedule_text  # noqa: PLC0415

    kind = kind_of(trigger)
    if kind == "schedule":
        schedule = read_schedule(trigger.expr or "", trigger.sched_trigger_type, trigger.timezone)
        return WhenPart(kind=kind, text=schedule_text(schedule) + life_words(trigger), schedule=schedule)
    if kind == "event" and getattr(trigger, "awaits_reply", None):
        event = describe_event(str(trigger.tag_pattern or ""), trigger.tag_target, catalog)
        until = getattr(trigger, "expires_at", None)
        when = f" · until {day_and_time(until)}" if until else ""
        return WhenPart(kind=kind, text=f"When the message is answered{when}", event=event)
    if kind == "event":
        event = describe_event(str(trigger.tag_pattern or ""), trigger.tag_target, catalog)
        subject = for_pattern(event.pattern)
        tags = list(getattr(trigger, "message_tags", None) or [])
        if tags or subject is not None:
            event = event.model_copy(update={
                "message_tags": tags,
                "condition": str((trigger.gate or {}).get("sentence") or ""),
                "channels": list(trigger.tag_scope or []),
            })
        if tags:
            return WhenPart(kind=kind, text=f"When a message is tagged {' or '.join(tags)}", event=event)
        if subject is not None and subject.when_text:
            return WhenPart(kind=kind, text=subject.when_text, event=event)
        label = event.title or event.pattern or "an event"
        return WhenPart(kind=kind, text=f"When {label} happens", event=event)
    if kind == "file":
        path = str(trigger.watch_path or "")
        file = FileWhen(path=path, glob=trigger.watch_glob or None, recursive=bool(trigger.recursive),
                        is_folder=bool(path) and os.path.isdir(path))
        what = f"{file.glob} in {file.path}" if file.glob else file.path or "a file"
        return WhenPart(kind=kind, text=f"When {what} changes", file=file)
    hook = HookWhen(events=list(trigger.hook_events or []))
    events = ", ".join(hook.events) or "an agent event"
    return WhenPart(kind=kind, text=f"When an agent reports {events}", hook=hook)


class _Names:
    """Resolves TypeIds to display names once per request."""

    def __init__(self) -> None:
        self._cache: dict[str, Optional[str]] = {}

    async def name(self, typeid: Optional[str]) -> Optional[str]:
        if not typeid:
            return None
        if typeid in self._cache:
            return self._cache[typeid]
        found: Optional[str] = None
        try:
            from flow_sdk.core.entity.entity_model import Entity  # noqa: PLC0415

            row = await Entity.get_by_typeid(typeid)  # resolves `type-<id>` and `type-@uname`
            found = (getattr(row, "name", None) or getattr(row, "title", None)) if row else None
        except Exception:  # noqa: BLE001 — a name is display sugar; never fail the list over it
            logger.debug("could not resolve %s", typeid, exc_info=True)
        self._cache[typeid] = found
        return found

    async def agent(self, ref: Optional[str]) -> Optional[str]:
        """An agent step's agent: by TypeId, or by the name a "Prompt" step is saved with (``prompt-runner``)."""
        from flow_sdk.automations.then import agent_name  # noqa: PLC0415

        key = f"agent:{ref}"
        if key not in self._cache:
            self._cache[key] = await self.name(ref) or await agent_name(ref or "") or None
        return self._cache[key]



#: The form's "Run a skill": the shipped prompt worker told to use one skill, then what the person told it
#: (`skillPrompt` in `ts_sdk/src/entities/trigger.ts` is its one writer; this is its one reader).
_SKILL_PROMPT = re.compile(r"Use the (\S+) skill\.(?:\n(.*))?", re.S)


def _agent_part(target: Optional[str], who: Optional[str], prompt: Optional[str]) -> ThenPart:
    """An agent step in words; one that is the form's "Run a skill" also names the skill."""
    from flow_sdk.core.compute.process_call import PROMPT_AGENT  # noqa: PLC0415

    told = _SKILL_PROMPT.fullmatch(prompt or "") if who == PROMPT_AGENT else None
    if told:
        return ThenPart(kind="run_agent", text=f"Run the {told[1]} skill", target=target, target_name=who,
                        skill=told[1], prompt=told[2] or "")
    return ThenPart(kind="run_agent", text=f"Run {who or 'an agent'}", target=target, target_name=who, prompt=prompt)


async def _describe_then_wizard(spec: Any, *, names: _Names, parent_type_id: str = "") -> list[ThenPart]:
    """A ``then`` wizard in words: the sugar's one agent or script, else the steps."""
    if spec.run_agent is not None:
        target = spec.run_agent.agent or parent_type_id or None
        who = await names.agent(target)
        return [_agent_part(target, who, spec.run_agent.prompt)]
    if spec.run_script is not None:
        return [ThenPart(kind="run_script", text=f"Run {spec.run_script}", target_name=spec.run_script)]
    if spec.ref:
        return [ThenPart(kind="workflow", text=f"Run the wizard {spec.ref}", target_name=spec.ref)]
    # A sequence a person built on the rule page reads step by step; any other reads as its size.
    from flow_sdk.automations.then import inline_ops  # noqa: PLC0415
    from flow_sdk.schema.data_spec.compute_op_spec import OpSubkind  # noqa: PLC0415

    ops = inline_ops(spec)
    parts: list[ThenPart] = []
    for step in spec.steps:
        op = ops.get(step.ref)
        if step.ref in READY_STEPS:
            kind, text = READY_STEPS[step.ref]
            parts.append(ThenPart(kind=kind, text=text))
        elif op is not None and op.subkind is OpSubkind.AGENT:
            who = await names.agent(op.exe_data.agent)
            parts.append(_agent_part(op.exe_data.agent, who, op.exe_data.prompt))
        elif op is not None and op.subkind is OpSubkind.CLI:
            command = next(iter(op.exe_data.commands.values()), "")
            parts.append(ThenPart(kind="run_script", text=f"Run {command}", target_name=command))
        else:
            return [ThenPart(kind="workflow", text=f"Run {len(spec.steps)} steps", detail=", ".join(s.id for s in spec.steps))]
    return parts


async def describe_then(trigger: Any, *, names: Optional[_Names] = None,
                        workflows: Optional[list[str]] = None) -> list[ThenPart]:
    """What the rule does, one part per action — plus the workflows it starts."""
    from flow_sdk.automations.then import then_of  # noqa: PLC0415

    names = names or _Names()
    try:
        then = then_of(trigger)
    except ValueError:
        # One rule whose steps cannot be read is that rule's problem, never the whole list's.
        return [ThenPart(kind="nothing", text="Do nothing yet",
                         problem="The steps of this automation can't be read. Choose what it does again and save.")]
    if then is not None:
        parts = await _describe_then_wizard(then, names=names, parent_type_id=str(trigger.parent_type_id or ""))
    else:
        parts = await _describe_actions(trigger, names)
    for name in workflows or []:
        parts.append(ThenPart(kind="workflow", text=f"Start workflow {name}", target_name=name))
    if not parts:
        parts.append(ThenPart(kind="nothing", text="Do nothing yet"))
    return parts


async def _describe_actions(trigger: Any, names: _Names) -> list[ThenPart]:
    """One part per action, and the bare ``instruction`` a rule with no action carries."""
    from flow_sdk.builtin import trigger_callbacks  # noqa: PLC0415

    parts: list[ThenPart] = []
    for action in trigger.actions or []:
        atype = str(action.action_type)
        target = action.target_type_id or None
        if atype == ActionType.RUN_AGENT.value:
            from flow_sdk.automations.overview import agent_of  # noqa: PLC0415

            # An agent's own schedule names no target: it runs the agent it belongs to.
            target = target or agent_of(trigger)
            who = await names.agent(target)
            parts.append(_agent_part(target, who, action.prompt))
        elif atype == ActionType.PROMPT_PROCESS.value:
            who = await names.name(target)
            parts.append(ThenPart(kind="run_process", text=f"Run process {who or 'a session'} with prompt",
                                  target=target, target_name=who, prompt=action.prompt))
        elif atype == ActionType.REMIND_PROCESS.value:
            who = await names.name(target)
            then = ", then send the prompt" if action.prompt else ""
            parts.append(ThenPart(kind="run_process", text=f"Put {who or 'a session'} back on Needs you{then}",
                                  target=target, target_name=who, prompt=action.prompt))
        elif atype == ActionType.CALLBACK.value:
            cb = action.callback_name or ""
            if cb in WIZARD_CALLBACKS:
                wizard_id = target or (trigger.parent_type_id if str(trigger.parent_type_id or "").startswith("wizard-") else None)
                who = await names.name(wizard_id)
                parts.append(ThenPart(kind="open_wizard", text=f"Open {who or 'a setup wizard'}",
                                      target=wizard_id, target_name=who))
            else:
                problem = None if trigger_callbacks.get(cb) else f"Nothing is registered under the name {cb!r}."
                label = cb.removeprefix("builtin_").replace("_", " ") or "a built-in step"
                parts.append(ThenPart(kind="builtin_step", text=f"Run {label}", target_name=label,
                                      detail=trigger_callbacks.meaning(cb), problem=problem))
        elif atype == ActionType.RUN_SCRIPT.value:
            script = action.script_path or action.script_filename or ""
            parts.append(ThenPart(kind="run_script", text=f"Run script {script.rsplit('/', 1)[-1] or ''}".strip(),
                                  target_name=script or None,
                                  problem=None if script else "No script is set."))
        elif atype == ActionType.NOTIFY_ENTITY.value:
            who = await names.name(target)
            parts.append(ThenPart(kind="notify", text=f"Notify {who or 'the linked item'}", target=target, target_name=who))
    if trigger.instruction:
        parts.append(ThenPart(kind="run_agent", text="Run an agent", prompt=trigger.instruction))
    return parts


async def action_of(trigger: Any) -> Optional[AutomationActionKind]:
    """What the rule does, as the one kind its messages start with; None for a rule that does nothing yet."""
    from flow_sdk.automations.overview import workflows_by_trigger  # noqa: PLC0415
    from flow_sdk.automations.then import step_refs  # noqa: PLC0415

    if getattr(trigger, "awaits_reply", None):
        return "wait_reply"
    if trigger.uname == MESSAGE_CLASSIFIER:
        return "tag_messages"
    if USAGE_SUMMARY_OP in step_refs(trigger.then):
        return "report_usage"
    parts = await describe_then(trigger, workflows=(await workflows_by_trigger()).get(str(trigger.id)))
    kinds = {part.kind for part in parts}
    return next((action for kind, action in _ACTION_OF.items() if kind in kinds), None)


async def why_of(trigger: Any) -> str:
    """Why the person gets this rule's messages, in one sentence: "This automation runs every day at 9:00 AM."."""
    if getattr(trigger, "awaits_reply", None):
        from flow_sdk.builtin.reply_callbacks import why_waited  # noqa: PLC0415

        return await why_waited(trigger)
    from flow_sdk.automations.schedule import spoken_schedule  # noqa: PLC0415

    when = describe_when(trigger)
    said = spoken_schedule(when.schedule) if when.schedule else when.text
    return f"This automation runs {said[:1].lower()}{said[1:]}."
