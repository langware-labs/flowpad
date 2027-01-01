"""Scheduled agent runs — a schedule is a child trigger ASSET of the agent.

    agentic-assets/agent/<name>/agentic-assets/trigger/<slug>/trigger.json

holding a ``schedule`` block and one ``run_agent`` action whose empty ``agent``
means "my parent". Nothing about it is special once written: the indexer indexes
it (recursively, like a wizard's own trigger), ``arm_after_index`` registers the
APScheduler job, and a fire dispatches ``RUN_AGENT`` — so the schedule runs on
whichever machine indexed the agent, a deployed sandbox included.

This module is the single WRITER of that document, for three reasons the
generic routes cannot serve: ``Trigger.create`` mints file-less rows,
``Trigger.update`` is row-only (the next re-index reverts it), and ``fs/write``
resyncs with ``mint=False``, so a new ``trigger.json`` written from the UI would
never be indexed or armed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from flow_sdk.schema.data_spec.trigger_action import delivery_address
from flow_sdk.schema.data_spec.trigger_spec import TriggerSpec

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.builtin.agent import Agent
    from flow_sdk.builtin.trigger import Trigger

logger = logging.getLogger(__name__)

TRIGGER_FAMILY = "trigger"
SCHEDULE_KINDS = ("cron", "interval", "date")


class ScheduleError(ValueError):
    """A schedule request the caller has to fix. ``status_code`` rides to HTTP."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


async def _deployed_as(agent: "Agent") -> bool:
    """Whether this machine is a deployment of *agent*: signed in to the hub as it, not as a person."""
    from flow_sdk.sources.hub_conversations import try_resolve_login_agent  # noqa: PLC0415

    return await try_resolve_login_agent() == str(agent.id)


async def schedule_block(agent: "Agent") -> str:
    """What a deployed agent is told about scheduling itself; ``""`` anywhere else."""
    if not await _deployed_as(agent):
        return ""
    return "\n".join(
        [
            "## Scheduling (built-in, added by Flowpad)",
            "When someone asks you to do something later or repeatedly, add a schedule. Do not use cron, sleep or "
            "your own timers: this machine pauses when idle, and only a Flowpad schedule wakes it.",
            f'  flow agent schedule {agent.id} "<what to do on one run>" --name "<short name>" '
            '--cron "<min hour day month weekday>" --timezone "<their IANA zone>"',
            "Asked in a Flowpad conversation (source `conversations`), each result goes to that conversation, for "
            'everyone in it. Add --deliver-to "<their email or id>" only when they want the results in a separate '
            "conversation of their own, or when they asked anywhere else. Ask for their timezone when you do not "
            "know it.",
            "It answers with a `link`. Confirm in one line and add, exactly: [View schedule](<link>)",
            "You may have at most 10, none more often than every 15 minutes. A refusal says why: tell them.",
            "When someone asks you to stop or change one, list yours, then cancel the one they mean (ask when more "
            "than one fits). To change one, cancel it and add it again. You can cancel only schedules you made: for any "
            "other (`cancellable: false`, or a refusal), say who can switch it off.",
            f"  flow agent schedules {agent.id}",
            f"  flow agent unschedule {agent.id} <schedule id>",
        ]
    )


async def add_cloud_schedule(agent: "Agent", body: dict[str, Any]) -> Optional[dict[str, Any]]:
    """On a deployment of *agent* the schedule belongs to Flowpad cloud (a hub Trigger), whose clock wakes a
    paused machine; this machine's own cannot. The hub's row, or ``None`` when this machine is not one."""
    if not await _deployed_as(agent):
        return None
    deliver_to = _address(body)
    spec = _validate(_document(body, None))
    run = next(a.run_agent for a in spec.actions if a.run_agent is not None)
    row = {
        "name": spec.name,
        "description": spec.description,
        "sched_trigger_type": spec.schedule.every,
        "expr": spec.schedule.expr,
        "timezone": spec.schedule.timezone,
        "prompt": run.prompt,
        "deliver_to": deliver_to,
        "asked_in": await _asked_in(str(body.get("process_id") or "")),
    }
    return await _ask_cloud(agent, "self_schedule", row)


async def _asked_in(process_id: str) -> str:
    """The hub message the agent's session *process_id* is answering, or ``""`` when it answers none (another
    channel, a scheduled run). The hub reads who asked, and where, from it: nothing here is the agent's own word."""
    from flow_sdk.builtin.agent_serve import current_turn, driver_class  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.sources.hub_conversations import HubConversationSource  # noqa: PLC0415

    process = await AgenticProcess.get_by_id(process_id) if process_id else None
    source_id, _, origin = (current_turn(process) if process is not None else "").partition(":")
    source = await DataSource.get_by_id(source_id) if origin else None
    driver = driver_class(source) if source is not None else None
    # The agent's own conversations: not a help-desk ticket, where a customer asks.
    if driver is None or not (issubclass(driver, HubConversationSource) and driver.principal_channel):
        return ""
    return origin.rpartition(":")[2]


async def _ask_cloud(agent: "Agent", action: str, payload: dict[str, Any], method: str = "POST") -> dict[str, Any]:
    """One of the hub's self-schedule actions, for the placement this machine is."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

    deployment = await agent.local_deployment()  # the hub's own id (``agent_places.adopt_deployment``)
    payload = {**payload, "runs_on": str(deployment.id)}
    sent = {"params": payload} if method == "GET" else {"payload": payload}
    try:
        return await HubProxy.call(method, "agent", str(agent.id), action, strict=True, **sent)
    except HubError as exc:
        raise ScheduleError(f"Flowpad cloud refused: {exc.reason}", status_code=502) from exc


async def list_schedules(agent: "Agent") -> list[dict[str, Any]]:
    """The agent's schedules: this computer's; on a deployment of it, also this placement's on Flowpad cloud."""
    from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

    rows = await Trigger.get_all({"parent_type_id": str(agent.typeid), "trigger_type": "schedule"})
    if not await _deployed_as(agent):
        return [row.model_dump(mode="json") for row in rows]
    # The ones that came as files with the project run on this machine's own clock: listed too, so the agent can
    # say they exist. A person wrote them (the agent's own are made on the cloud), so it may not cancel them.
    here = str((await agent.local_deployment()).id)
    shown = {"id", "name", "sched_trigger_type", "expr", "timezone", "enabled", "next_run", "deliver_to"}
    files = [
        {
            **row.model_dump(mode="json", include=shown),
            "prompt": next((a.prompt for a in row.actions if a.prompt), ""),
            "cancellable": False,
        }
        for row in rows
        if not row.runs_on or row.runs_on == here
    ]
    return files + (await _ask_cloud(agent, "self_schedules", {}, method="GET"))["schedules"]


async def remove_deployed_schedule(agent: "Agent", trigger_id: str) -> bool:
    """Cancel a schedule on a deployment of *agent*: one Flowpad cloud holds is cancelled there (the hub lets the
    agent remove only what it made); one that is a file here is a person's, and refused. ``False`` when this
    machine is no deployment of *agent* (``remove_schedule``)."""
    from flow_sdk.api.api_types.identifier import is_valid_entity_id  # noqa: PLC0415
    from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

    if not await _deployed_as(agent):
        return False
    if is_valid_entity_id(trigger_id) and await Trigger.get_by_id(trigger_id) is not None:
        raise ScheduleError(
            "a person wrote this schedule into the project: only they can switch it off, in Automations",
            status_code=403,
        )
    await _ask_cloud(agent, "self_unschedule", {"trigger_id": trigger_id})
    return True


def agent_folder(agent: "Agent") -> Path:
    """The agent's own folder — where its child assets nest."""
    ref = str(getattr(agent, "asset_ref", "") or "")
    if not ref:
        raise ScheduleError(f"agent {agent.name!r} has no folder on disk", status_code=409)
    path = Path(ref)
    return path.parent if path.suffix == ".md" else path


def _document(body: dict[str, Any], base: Optional[dict[str, Any]]) -> dict[str, Any]:
    """The trigger document with the request's fields applied, field by field.

    Only the fields a schedule manages are touched; anything a person authored
    by hand in ``base`` (a second action, a description, ``fire_once``) survives
    an edit from the UI.
    """
    doc = dict(base or {})
    schedule = dict(doc.get("schedule") or {})
    actions = list(doc.get("actions") or [])
    index = next((i for i, a in enumerate(actions) if isinstance(a, dict) and "run_agent" in a), None)
    run_agent = dict(actions[index]["run_agent"] or {}) if index is not None else {}

    for key in ("name", "description"):
        if key in body:
            doc[key] = str(body[key] or "").strip()
    for key in ("every", "expr", "timezone"):
        if key in body:
            schedule[key] = str(body[key] or "").strip()
    if "runs_on" in body:
        runs_on = str(body["runs_on"] or "").strip()
        if runs_on:
            schedule["runs_on"] = runs_on
        else:
            schedule.pop("runs_on", None)
    if "prompt" in body:
        run_agent["prompt"] = str(body["prompt"] or "").strip()

    schedule.setdefault("every", "cron")
    doc["schedule"] = schedule
    entry = {"run_agent": run_agent}
    if index is None:
        actions.append(entry)
    else:
        actions[index] = entry
    doc["actions"] = actions
    return doc


def _address(body: dict[str, Any]) -> str:
    """Who the request says the results go to. Kept on this machine's row, never in the document."""
    try:
        return delivery_address(body.get("deliver_to"))
    except ValueError as exc:
        raise ScheduleError(str(exc)) from exc


def _validate(doc: dict[str, Any]) -> TriggerSpec:
    """Parse the document AND the clock, so a bad cron fails the save, not the fire —
    the shared automation-file check, plus "this has to be a schedule"."""
    from flow_sdk.automations.spec_file import SpecFileError, validate  # noqa: PLC0415

    try:
        spec = validate(doc)
    except SpecFileError as exc:
        raise ScheduleError(str(exc)) from exc
    if spec.schedule is None:
        raise ScheduleError("this trigger is not a schedule")
    if spec.schedule.every not in SCHEDULE_KINDS:
        raise ScheduleError(f"every must be one of {', '.join(SCHEDULE_KINDS)}")
    return spec


def _write(folder: Path, spec: TriggerSpec) -> None:
    from flow_sdk.assets.types.trigger import TRIGGER_JSON  # noqa: PLC0415

    text = json.dumps(spec.model_dump(mode="json", exclude_defaults=True, by_alias=True), indent=2) + "\n"
    (folder / TRIGGER_JSON).write_text(text, encoding="utf-8")


async def _index(folder: Path, *, owner: "Optional[Trigger]" = None) -> "Trigger":
    """Index the folder now — which also arms it (``arm_after_index``)."""
    from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415
    from flow_sdk.fs_store.resolve import index_one, resolve_asset  # noqa: PLC0415

    resolved = await resolve_asset(
        folder,
        write=True,
        type_name=TRIGGER_FAMILY,
        strict=True,
        owner_id=str(owner.id) if owner is not None else None,
    )
    record = await index_one(
        resolved,
        notify=True,
        scope=owner.scope if owner is not None else None,
        project_id=owner.project_id if owner is not None else None,
    )
    if record is not None:
        # Stamp the index sentinel, as the walk does after its commit. Without
        # it the first GET of this trigger sees a stale hash and re-syncs the
        # record from disk — a redundant write that also re-arms the job.
        try:
            record.ensure_asset_ref().write_hash()
        except Exception:  # noqa: BLE001 — freshness is an optimisation, never fail the save
            logger.debug("schedule %s: could not stamp the index sentinel", folder, exc_info=True)
    trigger = await Trigger.get_by_id(str(record.id)) if record is not None else None
    if trigger is None:
        raise ScheduleError(f"schedule at {folder} did not index", status_code=500)
    return trigger


async def _owned(agent: "Agent", trigger_id: str) -> "Trigger":
    from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

    trigger = await Trigger.get_by_id(str(trigger_id or "")) if trigger_id else None
    if trigger is None or trigger.parent_type_id != str(agent.typeid) or not trigger.asset_ref:
        raise ScheduleError("schedule not found on this agent", status_code=404)
    return trigger


async def _check_place(agent: "Agent", body: dict[str, Any]) -> None:
    """A schedule's ``runs_on`` must be one of this agent's own places."""
    runs_on = str(body.get("runs_on") or "").strip()
    if not runs_on:
        return
    from flow_sdk.builtin.agent_places import _require_place  # noqa: PLC0415

    await _require_place(agent, runs_on)


async def add_schedule(agent: "Agent", body: dict[str, Any]) -> "Trigger":
    """Write a new schedule under the agent and index + arm it."""
    from flow_sdk.assets.creation import (  # noqa: PLC0415
        AssetPathCollisionError,
        assert_create_target_available,
        creation_reservation,
        folder_slug,
    )
    from flow_sdk.assets.placement import AGENTIC_ASSETS_DIR  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    name = str(body.get("name") or "").strip()
    if not name:
        raise ScheduleError("name is required")
    await _check_place(agent, body)
    deliver_to = _address(body)
    spec = _validate(_document({**body, "name": name}, None))
    folder = agent_folder(agent) / AGENTIC_ASSETS_DIR / TRIGGER_FAMILY / folder_slug(name.lower(), "schedule")
    info = SchemaRegistry.get(TRIGGER_FAMILY)
    try:
        with creation_reservation(info, folder):
            assert_create_target_available(info, folder, entity_type="schedule", name=name)
            folder.mkdir(parents=True, exist_ok=True)
            _write(folder, spec)
            trigger = await _index(folder)
    except AssetPathCollisionError as exc:
        raise ScheduleError(str(exc), status_code=409) from exc
    # Made here, by the person here: it starts on unless they said off. On/off never goes in the file,
    # and neither does who gets the results.
    from flow_sdk.builtin.trigger import set_trigger_delivery, set_trigger_on  # noqa: PLC0415

    if deliver_to:
        await set_trigger_delivery(trigger, deliver_to)
    return await set_trigger_on(trigger, bool(body.get("enabled", True)))


async def update_schedule(agent: "Agent", trigger_id: str, body: dict[str, Any]) -> "Trigger":
    """Rewrite the managed fields of one of the agent's schedules, then re-index
    (which re-arms: the job is replaced, and paused when disabled)."""
    from flow_sdk.assets.types.trigger import TRIGGER_JSON  # noqa: PLC0415

    trigger = await _owned(agent, trigger_id)
    await _check_place(agent, body)
    deliver_to = _address(body)
    folder = Path(trigger.asset_ref)
    try:
        base = json.loads((folder / TRIGGER_JSON).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ScheduleError(f"cannot read {folder / TRIGGER_JSON}: {exc}", status_code=409) from exc
    spec = _validate(_document(body, base if isinstance(base, dict) else None))
    _write(folder, spec)
    fresh = await _index(folder, owner=trigger)
    if "deliver_to" in body:
        from flow_sdk.builtin.trigger import set_trigger_delivery  # noqa: PLC0415

        fresh = await set_trigger_delivery(fresh, deliver_to)
    if "enabled" in body:
        from flow_sdk.builtin.trigger import set_trigger_on  # noqa: PLC0415

        fresh = await set_trigger_on(fresh, bool(body["enabled"]))
    return fresh


async def remove_schedule(agent: "Agent", trigger_id: str) -> None:
    """Disarm, remove the folder, then the row — in that order, or the indexer
    resurrects a row whose folder is still on disk."""
    from flow_sdk.builtin.trigger_arming import disarm_trigger  # noqa: PLC0415

    trigger = await _owned(agent, trigger_id)
    await disarm_trigger(str(trigger.id))
    folder = Path(trigger.asset_ref)
    if folder.exists():
        await asyncio.to_thread(shutil.rmtree, folder)
    await trigger.delete()
