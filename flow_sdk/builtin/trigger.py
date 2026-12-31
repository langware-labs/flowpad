import asyncio
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, FrozenSet, Optional, Union

from pydantic import model_validator
from starlette.requests import Request

from flow_sdk.api.api_types.api_field import APIField, Persist, Sharing
from flow_sdk.api.messages import HttpMethod
from flow_sdk.builtin.hook_models import (
    ErrorMessage,
    ExecutedAction,
    HookEventData,
    RelationshipSubAction,
    SuccessMessage,
)
from flow_sdk.core import action as core_action
from flow_sdk.core.entity.entity_model import Entity
from flow_sdk.core.entity.own_icon import OwnIcon
from flow_sdk.core.entity.projected_fields import ProjectedFields
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.db.drivers.query import QueryFilter
from flow_sdk.flowpad_types.enums.entity_enums import BuiltInRelationshipTypes, RelationshipDirection
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.ingest.models import STORM_CAP_PER_MINUTE
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.trigger_action import SESSION_ACTIONS, ActionType, TriggerAction, delivery_address
from flow_sdk.schema.data_spec.trigger_types import MESSAGE_CLASSIFIER, TriggerType
from flow_sdk.utils.loop_locks import keyed_loop_lock, new_registry

if TYPE_CHECKING:
    from flow_sdk.schema.data_spec.automation_spec import AutomationRun
    from flow_sdk.schema.data_spec.compute_op_spec import DecisionOp

logger = logging.getLogger(__name__)

#: How far back one rule's log tail is read for the top-bar's last-hour count.
LAST_HOUR_ROWS = 50


def _allowlisted_roots() -> list[Path]:
    """Roots under which FSOp triggers are allowed to watch: $HOME + the OS
    tempdir (resolved so macOS /var/folders symlink expansion matches input)."""
    import tempfile as _tempfile

    roots: list[Path] = [Path.home().resolve(), Path(_tempfile.gettempdir()).resolve()]
    # Dedup while preserving order.
    seen: set[Path] = set()
    return [r for r in roots if not (r in seen or seen.add(r))]


def _validate_watch_path(path: Optional[str]) -> None:
    """Reject FSOp watch_paths outside the allowlist. None/empty is allowed.

    Raises ValueError if `path` resolves to a location outside any allowlisted
    root. Prevents "/etc/hosts"-style accidents at trigger save time.
    """
    if not path:
        return
    resolved = Path(path).resolve()
    roots = _allowlisted_roots()
    for root in roots:
        try:
            resolved.relative_to(root)
            return  # under an allowed root
        except ValueError:
            continue
    raise ValueError(f"watch_path {path!r} not in allowlist; allowed roots: {[str(r) for r in roots]}")


# ── APScheduler helpers (Trigger is the only scheduled record) ──────────────────


def _get_scheduler():
    """Get running scheduler, or None if unavailable."""
    try:
        from flow_sdk.server.scheduler import get_scheduler

        return get_scheduler()
    except Exception:
        return None


def _parse_trigger(sched_trigger_type: str, expr: str, tz: Optional[str] = None):
    """Parse sched_trigger_type + expr into an APScheduler trigger object.

    ``tz`` is an IANA zone; None reads the clock in the machine's local zone.
    A ``date`` expr that carries its own offset keeps it — ``tz`` only applies
    to a naive wall-clock time.
    """
    tz = tz or None
    if sched_trigger_type == "interval":
        from apscheduler.triggers.interval import IntervalTrigger

        seconds = _parse_interval_expr(expr)
        return IntervalTrigger(seconds=seconds, timezone=tz)
    elif sched_trigger_type == "date":
        from apscheduler.triggers.date import DateTrigger

        run_date = datetime.fromisoformat(expr)
        return DateTrigger(run_date=run_date, timezone=tz)
    else:
        from apscheduler.triggers.cron import CronTrigger

        fields = expr.split()
        if len(fields) == 5:
            # APScheduler 3.x passes the day-of-week field through with ITS
            # numbering (0 = Monday), so the crontab "1-5" every builder writes
            # fired Tuesday to Saturday. Spell the days out by name instead.
            fields[4] = crontab_weekdays_as_names(fields[4])
            expr = " ".join(fields)
        return CronTrigger.from_crontab(expr, timezone=tz)


_CRONTAB_DAY_NAMES = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


def crontab_weekdays_as_names(field: str) -> str:
    """A crontab day-of-week field (0 or 7 = Sunday) as an explicit list of day names.

    Expanded, never translated range for range: a crontab range that starts on
    Sunday ("0-3") would become "sun-wed", which APScheduler (Sunday last)
    rejects as backwards. ``*`` stays ``*``; a field that does not parse is
    returned unchanged so APScheduler reports the error."""
    if field == "*":
        return field
    days: set[int] = set()
    try:
        for part in field.lower().split(","):
            step = 1
            if "/" in part:
                part, step_text = part.split("/", 1)
                step = int(step_text)
            if part in ("*", ""):
                lo, hi = 0, 6
            elif "-" in part:
                a, b = part.split("-", 1)
                lo, hi = _crontab_day(a), _crontab_day(b)
                if hi == 0:
                    hi = 7  # "5-7"/"5-0": Friday through Sunday
            else:
                lo = hi = _crontab_day(part)
                if step != 1:
                    hi = 6
            days.update(d % 7 for d in range(lo, hi + 1, step))
    except ValueError:
        return field
    return ",".join(_CRONTAB_DAY_NAMES[d] for d in sorted(days))


def _crontab_day(token: str) -> int:
    if token in _CRONTAB_DAY_NAMES:
        return _CRONTAB_DAY_NAMES.index(token)
    day = int(token)
    if not 0 <= day <= 7:
        raise ValueError(token)
    return day


#: The shortest repeat a schedule may have: a shorter one (or zero, or a negative) fires without pause.
MIN_INTERVAL_SECONDS = 10


def _parse_interval_expr(expr: str) -> int:
    """Convert '30s', '5m', '2h', '1d' to seconds."""
    expr = expr.strip().lower()
    if expr.endswith("s"):
        return int(expr[:-1])
    elif expr.endswith("m"):
        return int(expr[:-1]) * 60
    elif expr.endswith("h"):
        return int(expr[:-1]) * 3600
    elif expr.endswith("d"):
        return int(expr[:-1]) * 86400
    return int(expr)


def _schedule_problem(expr: str, sched_trigger_type: Optional[str], tz: Optional[str]) -> Optional[str]:
    """Why a schedule can't be armed, in words — or None. Checked on save, so a bad
    expression is a 422 rather than a row that silently never runs."""
    try:
        _parse_trigger(sched_trigger_type or "cron", expr, tz)
    except Exception as exc:  # noqa: BLE001 — APScheduler raises ValueError, zoneinfo KeyError
        return f"That schedule can't be read: {exc}"
    if sched_trigger_type == "interval" and _parse_interval_expr(expr) < MIN_INTERVAL_SECONDS:
        return f"A repeat can't be shorter than {MIN_INTERVAL_SECONDS} seconds."
    return None


def _scheduled_next_run(trigger_id: str) -> Optional[datetime]:
    """The scheduler's next run for this trigger's job, or None when it has none."""
    try:
        scheduler = _get_scheduler()
        job = scheduler.get_job(trigger_id) if scheduler else None
        return getattr(job, "next_run_time", None) if job is not None else None
    except Exception:  # noqa: BLE001 — display state only; never fail a fire over it
        logger.debug("next_run lookup failed for %s", trigger_id, exc_info=True)
        return None


async def activate_flows_for_trigger(
    trigger_id: str, trigger_name: str, envelope=None, trigger: "Trigger" = None
) -> Optional[str]:
    """Flow activation on any trigger fire — THE shared step for every trigger
    kind (schedule / fsop / tag): enters a run in each flow whose trigger
    node references this Trigger entity. ``envelope`` (tag fires only)
    preserves the triggering FlowEvent's id/actor onto the run entry.

    Returns the error message when activation failed, else None — so a fire's
    log row can say what broke instead of only the bus knowing."""
    from flow_sdk.builtin.trigger_on_tag import emit_trigger_failed

    try:
        from flow_sdk.graph_workflow_manager import get_graph_workflow_manager

        await get_graph_workflow_manager().on_trigger_fired(trigger_id, envelope=envelope)
        return None
    except Exception as exc:
        logger.exception("Trigger %s: flow activation failed", trigger_name)
        # `trigger.failed` is emitted HERE, not at a call site: this except is
        # where the failure is actually caught, and it is the one outcome the
        # Automations runs exist to show that has no natural home above.
        emit_trigger_failed(
            trigger_id,
            str(trigger.trigger_type) if trigger else "",
            trigger_name,
            stage="flow_activation",
            error=str(exc),
            project_id=trigger.project_id if trigger else None,
        )
        return f"Workflow activation failed: {exc}"


class DispatchOutcome:
    """What one dispatch did: each handler's answer, the errors, how long it took.

    In-process only — the log row is what travels. ``process_id`` is the run a
    RUN_AGENT action started, the handle a run detail links to."""

    __slots__ = ("results", "errors", "duration_ms")

    def __init__(self, results: list[Any], errors: list[str], duration_ms: int) -> None:
        self.results = results
        self.errors = errors
        self.duration_ms = duration_ms

    @property
    def process_id(self) -> Optional[str]:
        from flow_sdk.builtin.agent_run import process_id_of  # noqa: PLC0415

        return next((pid for pid in map(process_id_of, self.results) if pid), None)

    @property
    def error(self) -> Optional[str]:
        return "; ".join(self.errors) or None

    @property
    def wizard(self) -> Optional[dict[str, Any]]:
        """How the `then` wizard went, as the log row keeps it (``WizardResult.outline``: verdicts and
        sessions, never a step's output) — None when actions ran instead."""
        from flow_sdk.schema.data_spec.returned_value_spec import WizardResult  # noqa: PLC0415

        found = next((r for r in self.results if isinstance(r, WizardResult)), None)
        return found.outline() if found is not None else None


def _failure_of(result: Any) -> str:
    """Why an action's answer is a FAILED run, or ``""``. Not reaching the goal is a failure; being
    refused here, busy, or not for this machine is not (a schedule on a switched-off place stays quiet)."""
    from flow_sdk.schema.data_spec.returned_value_spec import ExitCode, ReturnedValue  # noqa: PLC0415

    if not isinstance(result, ReturnedValue) or result.ok or result.busy or result.exit_code == ExitCode.REFUSED:
        return ""
    return result.detail or f"ended {result.exit_code.name.lower()}"


async def run_trigger_actions(
    trigger: "Trigger", changes: list, *, inputs: Optional[dict[str, Any]] = None, scope_key: str = ""
) -> DispatchOutcome:
    """Compatibility projection of the shared wizard action sequence."""
    from flow_sdk.automations.execution import AutomationMode, run_automation

    execution = await run_automation(
        trigger,
        mode=AutomationMode.ACTIONS,
        changes=changes,
        inputs=inputs,
        scope_key=scope_key,
    )
    # The compatibility dispatcher has always kept held/refused actions quiet;
    # the actual WizardResult still carries that outcome for structured callers.
    error = None if execution.reason_code in {"busy", "refused"} else execution.error
    return DispatchOutcome([execution.result], [error] if error else [], execution.duration_ms)


#: One-shot schedules whose fire is in flight. A one-shot counts as fired only once its accept step
#: stamps ``last_run``; until then a re-arm (any re-index) must not start it a second time.
_FIRING: set[str] = set()

#: How many callbacks a session may have waiting at once.
MAX_PENDING_CALLBACKS = 20
#: One callback at a time is counted, saved and linked per session: see ``Trigger.save_for_session``.
_SETTING_CALLBACK = new_registry()
NEEDS_AN_END = "A repeating callback needs an end: a number of runs or an end time."


async def _fire_schedule_job(trigger_id: str) -> None:
    """Deliver a scheduler tick to the automation's wizard."""
    _FIRING.add(trigger_id)
    try:
        entity = await Trigger.get_by_id(trigger_id)
        if not (entity and entity.enabled):
            return
        from flow_sdk.builtin.trigger_arming import disarm_trigger, runs_here

        if not await runs_here(entity):
            await disarm_trigger(trigger_id)
            return
        from flow_sdk.automations.lifecycle import may_run  # noqa: PLC0415

        if not await may_run(entity):
            return
        await run_schedule_fire(entity, None, is_test=False)
    except Exception:
        logger.exception("Schedule trigger fire error for %s", trigger_id)
    finally:
        _FIRING.discard(trigger_id)


def callback_ids(process: Any) -> list[str]:
    """Ids of the rules linked to ``process`` — every callback it set, the ended ones too."""
    return [
        tid.id
        for tid in getattr(process, "shared_context_entities", None) or []
        if tid.type == BuiltinEntityType.TRIGGER.value
    ]


async def pending_callbacks(process: Any) -> list["Trigger"]:
    """The callbacks ``process`` set that have not fired yet — found through its context links."""
    ids = callback_ids(process)
    if not ids:
        return []
    from flow_sdk.db.drivers.query import ExpressionNode, QueryOp  # noqa: PLC0415

    rows = await Trigger.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["id", ids])))
    from flow_sdk.automations.lifecycle import status  # noqa: PLC0415

    return [t for t in rows if t.calls_back(process) and status(t) in ("active", "off")]


async def drop_callbacks(process: Any) -> None:
    """A session that is going away takes its waiting callbacks with it."""
    for trigger in await pending_callbacks(process):
        await trigger.delete()


async def run_schedule_fire(
    entity: "Trigger",
    event_id: Optional[str],
    *,
    is_test: bool,
    run_id: Optional[str] = None,
    inputs: Optional[dict[str, Any]] = None,
) -> None:
    """Call the wizard and project its answer onto the existing schedule history."""
    from flow_sdk.automations.execution import AutomationMode, run_automation
    from flow_sdk.automations.fingerprint import spec_hash
    from flow_sdk.fs_store.operations.trigger_log import append_entry

    execution = await run_automation(
        entity,
        mode=AutomationMode.TEST if is_test else AutomationMode.REAL,
        run_id=run_id,
        event_id=event_id,
        inputs=inputs,
        include_graph=True,
        include_instruction=True,
    )
    append_entry(
        entity.name,
        {
            "id": execution.run_id,
            "hook_event": "schedule_fire",
            "trigger": execution.accepted,
            "reason_code": execution.reason_code or None,
            "reason": f"Scheduled ({entity.sched_trigger_type or 'cron'}): {entity.expr}",
            "is_test": is_test,
            "rule_name": entity.name,
            "trigger_id": entity.id,
            "trigger_type": str(entity.trigger_type),
            "event_id": execution.event_id,
            "actor": "system",
            "actions": [{"action_type": str(a.action_type)} for a in entity.actions],
            "agentic_process_id": execution.process_id,
            "error": execution.error,
            "duration_ms": execution.duration_ms,
            "spec_hash": spec_hash(entity),
            "wizard": execution.wizard,
            "invocation_id": execution.result.invocation_id,
        },
    )


class Trigger(ProjectedFields, OwnIcon, Entity):
    """Entity representing a trigger that matches hook data and executes actions."""

    #: ``enabled`` is THIS machine's switch and ``deliver_to`` a person's address here: guarded like a
    #: projection, so the indexer's re-save, a client PUT or a hub frame can never move them — only
    #: ``set_trigger_on`` / ``set_trigger_delivery``.
    projected_fields: ClassVar[FrozenSet[str]] = frozenset({"enabled", "decided", "deliver_to"})
    projection_writer: ClassVar[str] = "flow_sdk.builtin.trigger.set_trigger_on / set_trigger_delivery"

    type: str = APIField(default=BuiltinEntityType.TRIGGER.value)
    name: str = APIField()
    description: Optional[str] = APIField(None)

    # Trigger type: 'hook' (filesystem-based), 'schedule' (APScheduler), or 'fsop' (file/folder watch).
    trigger_type: TriggerType = APIField(default=TriggerType.HOOK)

    # Hook trigger fields
    mask: dict[str, Any] = APIField(default_factory=dict, description="JSON mask for matching hook data")
    # Legacy singular action. Kept for backwards-compat with existing dispatch code
    # (trigger.py:230). New code reads `actions` instead. Always synced with
    # actions[0] when actions is non-empty (see _sync_action_and_actions).
    action: TriggerAction = APIField(default_factory=lambda: TriggerAction(action_type=ActionType.NOP))
    # Plural actions — the new canonical list. Each fired event dispatches every
    # action in order via its action handler.
    actions: list[TriggerAction] = APIField(default_factory=list, description="List of actions to dispatch on fire")
    #: On or off on THIS machine — never read from or written to the trigger's file
    #: (docs/automations.md "On, off and recommended"). A row made here starts on; a rule that
    #: arrived in a file is indexed off and ``decided=False`` until the person here chooses. Both
    #: are kept in the record metadata (Persist.TRUE), so a full index rebuild keeps the choice.
    enabled: bool = APIField(True, sharing=Sharing.PRIVATE, persist=Persist.TRUE)
    #: False only for a rule that came in a file or from the hub and nobody here has turned on or off yet.
    decided: bool = APIField(True, sharing=Sharing.PRIVATE, persist=Persist.TRUE)
    #: Who gets each agent run's result, in a new conversation per run (email or hub user id). Never in the
    #: trigger's file: that is committed to git, and the address is one person's. Empty = nobody.
    deliver_to: Optional[str] = APIField(None, sharing=Sharing.PRIVATE, persist=Persist.TRUE)
    #: The file's advice (``TriggerSpec.recommended``): offered in the project's setup while undecided.
    recommended: bool = APIField(default=True)
    #: The trigger's folder on disk, when it came from one. Empty for a row the
    #: rules API or the service seed minted — those stay rowful and fileless.
    asset_ref: str = APIField(default="", sharing=Sharing.PRIVATE)

    def is_file_backed(self) -> bool:
        """Only triggers adopted from a document have a filesystem asset."""
        return bool(self.asset_ref)

    @property
    def is_builtin(self) -> bool:
        """Flowpad's own: seeded (``builtin_*``), system-scoped, or shipped in the
        running install. Read-only to people — the screen lists it under "Built
        into Flowpad", and update/delete refuse it."""
        if str(self.scope or "") == "system" or str(getattr(self, "uname", "") or "").startswith("builtin_"):
            return True
        if self.asset_ref:
            from flow_sdk.config import is_running_install_path  # noqa: PLC0415

            return is_running_install_path(self.asset_ref)
        return False

    @property
    def switchable(self) -> bool:
        """A person may turn it on or off here: every rule but Flowpad's own -- except the ones Flowpad ships
        off (a ``trigger.json`` that is not ``recommended``, the Daily usage summary): those are an offer --
        and the message classifier, whose switch is the person's."""
        return not self.is_builtin or (self.is_file_backed and not self.recommended) or self.is_message_classifier

    @property
    def is_message_classifier(self) -> bool:
        """The seeded rule that stands for the message classifier (``stream_inbox/message_tags.py``)."""
        return str(getattr(self, "uname", "") or "") == MESSAGE_CLASSIFIER

    #: RUNTIME STATE. `Persist.TRUE` puts these in the SHADOW record (under flow
    #: home, never the asset folder, never git) rather than leaving them to the
    #: DB alone: a spent `fire_once` counter has to survive a full index rebuild,
    #: or rebuilding the index re-arms every one-shot trigger on the machine.
    #: They are not spec header fields, so they can never reach `trigger.json`.
    last_triggered: Optional[datetime] = APIField(
        None, persist=Persist.TRUE, description="Timestamp of last trigger match"
    )
    counter: int = APIField(
        default=0, persist=Persist.TRUE, description="Counter incremented when trigger action is executed"
    )
    hook_events: list[str] = APIField(default_factory=list)
    log_mode: str = APIField(default="activations")
    path: Optional[str] = APIField(None, sharing=Sharing.PRIVATE)

    # Schedule trigger fields
    expr: Optional[str] = APIField(None, description="Cron/interval/date expression (schedule triggers only)")
    sched_trigger_type: Optional[str] = APIField(None, description="APScheduler type: cron, interval, date")
    timezone: Optional[str] = APIField(
        None, description="IANA zone the schedule is read in (schedule triggers only). Empty = machine local."
    )
    runs_on: Optional[str] = APIField(
        None,
        description="Deployment id of the place this rule runs on (any kind); only that place's machine arms it. Empty = every machine that indexes it.",
    )
    next_run: Optional[datetime] = APIField(
        None, persist=Persist.TRUE, description="Next scheduled run (schedule triggers only)"
    )
    last_run: Optional[datetime] = APIField(
        None, persist=Persist.TRUE, description="Last scheduled run (schedule triggers only)"
    )
    instruction: Optional[str] = APIField(
        None, description="Prompt sent to the agentic process when this trigger fires (schedule triggers only)"
    )
    workdir: Optional[str] = APIField(
        None, description="Working directory for the spawned agentic process (schedule triggers only)"
    )

    # FSOp trigger fields
    watch_path: Optional[str] = APIField(None, description="Absolute file or folder path watched (FSOp triggers only)")
    recursive: bool = APIField(default=False, description="For folder watches: descend into subtree (FSOp only)")
    watch_glob: Optional[str] = APIField(None, description="For folder watches: glob filter, e.g. '*.json' (FSOp only)")
    last_seen_mtime: Optional[float] = APIField(
        None,
        persist=Persist.TRUE,
        description="File mtime at last fire (FSOp file triggers — used for restart catch-up)",
    )
    last_seen_size: Optional[int] = APIField(
        None,
        persist=Persist.TRUE,
        description="File size at last fire (FSOp file triggers — used for restart catch-up)",
    )
    step_ms: int = APIField(
        50,
        description="awatch poll interval in ms (FSOp only). Lower = snappier; higher = less CPU. Default matches watchfiles' default.",
    )
    debounce_ms: int = APIField(
        1600,
        description="awatch debounce in ms — max wait before yielding a coalesced batch (FSOp only). Raise on noisy paths (npm install bursts).",
    )
    respect_gitignore: bool = APIField(
        default=False,
        description="If True, walk for .gitignore files under watch_path and drop matching events (FSOp only).",
    )
    ignore_patterns: list[str] = APIField(
        default_factory=list,
        description="Extra gitignore-style ignore patterns (FSOp only). Applied in addition to .gitignore.",
    )

    # TAG trigger fields — a unified-bus subscription (tag_ prefix avoids
    # colliding with the entity's own scope field).
    tag_pattern: Optional[str] = APIField(
        None,
        description="Bus tag pattern, segment-glob (TAG triggers only), e.g. 'entity.created' or 'graph_workflow.*'. Bare '*' is rejected.",
    )
    tag_target: Optional[str] = APIField(
        None, description="Optional target filter in colon form: 'usage_report:*' or an exact 'type:id' (TAG only)"
    )
    tag_scope: list[str] = APIField(
        default_factory=list,
        description="Optional scope filter — colon-form targets the event's ctx.scope must intersect (TAG only)",
    )
    message_tags: list[str] = APIField(
        default_factory=list,
        description="Any-of message tags (including descendants); FIFO once per message, not ordinary event delivery",
    )
    max_fires_per_minute: int = APIField(
        default=STORM_CAP_PER_MINUTE,
        description="Storm guard for TAG triggers: fires beyond this per-minute cap are dropped (one storm_suppressed log entry per window)",
    )
    confirm: Optional[dict[str, Any]] = APIField(
        None,
        description="Optional confirm-against-store gate (TAG only): {type, filter} — the entity query must match or the fire is skipped (event != proof)",
    )
    # ONCE-per-machine, expressed where the durable counter already lives.
    #
    # The alternative was a bespoke "has this fired here" file beside the
    # emitter, which would gate ONE event for ONE feature. Putting it here
    # instead means the emitter needs no gate at all — an ordinary lifecycle
    # event can fire on every boot, and any trigger that wants to answer it
    # only the first time says so itself. `counter` is the record; an
    # in-memory subscription could not hold one, which is why a wizard's
    # declared trigger is a row.
    fire_once: bool = APIField(
        default=False,
        description="Fire at most once ever (TAG only). The trigger's own counter is the durable record; a spent trigger is suppressed, not deleted, so the Triggers screen still shows that it ran.",
    )
    #: The GATE (docs/snippets/stream-inbox-automations.md): a `compute_op.decision` op's exe_data, asked of the
    #: event's subject before the counter moves. A declined fire costs one decision and spends nothing.
    gate: Optional[dict[str, Any]] = APIField(
        None,
        description="The if: a decision op (questions, require, input, sentence) asked before a fire counts. TAG only.",
    )
    #: What it does, as a WIZARD (`trigger.then`): a ref, inline steps, or the run_agent / run_script sugar.
    #: Runs instead of `actions` when set.
    then: Optional[dict[str, Any]] = APIField(
        None, description="What runs on a fire, as a wizard: {ref} | {steps, ops} | {run_agent} | {run_script}."
    )
    #: Where a real run's answer is posted: ``conversation`` -- the conversation of the message that fired it,
    #: as a private message -- or ``automations`` -- the rule's own conversation on the Automations channel.
    #: Unset: the message's conversation when the run has one, else nothing is posted for it.
    report_to: Optional[str] = APIField(None, description="Where a run's answer is posted: conversation | automations.")
    #: A session waiting for the reply to one message (``flow conversation send --on-reply``): the
    #: message, ``flow_message-<id>``. Row-only, like every callback (builtin/reply_callbacks.py).
    awaits_reply: Optional[str] = APIField(
        None, description="The message (flow_message-<id>) whose reply fires this rule (TAG only)."
    )
    #: After this the rule never fires; an unanswered reply wait posts that it was cancelled.
    expires_at: Optional[datetime] = APIField(None, persist=Persist.TRUE, description="When the rule stops by itself.")
    #: Its life (automations/lifecycle.py): at most this many real runs; when and why it ended.
    max_runs: Optional[int] = APIField(None, description="It ends after this many real runs. Empty = no limit.")
    ended_at: Optional[datetime] = APIField(
        None, persist=Persist.TRUE, description="When it ended by itself or was cancelled."
    )
    ended_reason: Optional[str] = APIField(None, persist=Persist.TRUE, description="max_runs | expired | cancelled")

    _api_visible: ClassVar[bool] = True
    _unique: ClassVar[list[str]] = []

    @property
    def gate_op(self) -> Optional["DecisionOp"]:
        """The rule's ``if`` as the op it is — None when it has none, or only a sentence nothing has
        worded. Raises ``pydantic.ValidationError`` for a worded gate that is not a valid op; every
        reader asks here instead of testing the dict."""
        from flow_sdk.schema.data_spec.compute_op_spec import DecisionOp  # noqa: PLC0415

        gate = self.gate
        return DecisionOp.model_validate(gate) if gate and gate.get("questions") else None

    @classmethod
    def arrived_from_hub(cls) -> dict:
        """Off and undecided, as a rule that arrived in a file: only the person here turns it on."""
        return {"enabled": False, "decided": False}

    @model_validator(mode="before")
    @classmethod
    def _word_gate(cls, data: Any) -> Any:
        """A bare ``gate: {"sentence": …}`` — what the screen sends, what a file's string ``if`` is —
        becomes the decision op the event's subject words, on construction. Every writer (a file's
        index, the screen's create / update, a draft for the fast test) converges here. A gate that
        already carries ``questions`` stands; a sentence nothing can word is kept as a sentence-only
        gate, which Check reports."""
        if not isinstance(data, dict):
            return data
        gate = data.get("gate")
        if not isinstance(gate, dict) or gate.get("questions") or not str(gate.get("sentence") or "").strip():
            return data
        from flow_sdk.automations.decision_subjects import gate_for  # noqa: PLC0415

        try:
            worded = gate_for(str(data.get("tag_pattern") or ""), str(gate["sentence"]).strip())
        except LookupError:
            return data
        return {**data, "gate": worded}

    @model_validator(mode="before")
    @classmethod
    def _sync_action_and_actions(cls, data: Any) -> Any:
        """Bidirectional sync between legacy `action` and new `actions`.

        - If `actions` is given and non-empty, it wins. `action` is back-synced to actions[0]
          so legacy dispatch code at trigger.py:230 keeps reading the same thing.
        - If only `action` is given (legacy record JSON), populate `actions = [action]`.
        - If neither is given, both stay at their defaults: action=NOP, actions=[].
        """
        if not isinstance(data, dict):
            return data
        actions_in = data.get("actions")
        action_in = data.get("action")

        def _coerce(item: Any) -> TriggerAction:
            if isinstance(item, TriggerAction):
                return item
            if isinstance(item, dict):
                return TriggerAction(**item)
            return item

        if actions_in:
            coerced = [_coerce(a) for a in actions_in]
            data["actions"] = coerced
            data["action"] = coerced[0]  # back-sync for legacy access
        elif isinstance(actions_in, list):
            # `actions` explicitly EMPTY (a cleared trigger, e.g. the daily-usage
            # cutover to flow routing): it wins — reset the legacy `action` so a
            # stale stored callback can't resurrect `actions` on the next load.
            data["action"] = TriggerAction(action_type=ActionType.NOP)
        elif action_in is not None:
            coerced = _coerce(action_in)
            data["action"] = coerced
            data["actions"] = [coerced]
        return data

    # ── Data folder (for embedded RUN_SCRIPT bodies) ──────────────────────────

    @property
    def data_dir(self) -> Path:
        """Per-trigger data folder. Holds files referenced by `script_filename`
        and any other blob attachments associated with this trigger record.

        Path: ``<records_data_root>/trigger/trigger-@<id>/``. Created on first access.
        Matches the fs-record convention at `flow_sdk/fs_store/record.py:105`.
        """
        # Import lazily so the function works in tests that monkeypatch the root.
        from flow_sdk.fs_store.record_paths import data_dir_for

        path = data_dir_for("trigger", self.id or "unsaved")
        path.mkdir(parents=True, exist_ok=True)
        return path

    def write_file(self, filename: str, content: str) -> None:
        """Write a text file into this trigger's data folder."""
        (self.data_dir / filename).write_text(content)

    def read_file(self, filename: str) -> Optional[str]:
        """Read a text file from this trigger's data folder. Returns None if missing."""
        path = self.data_dir / filename
        if not path.exists():
            return None
        return path.read_text()

    # ── Discovery ─────────────────────────────────────────────────────────────

    @classmethod
    async def every(cls) -> list["Trigger"]:
        """Every rule on this machine. The automations screen and the boot sweep of stale rows read
        them all, and the set is small; this is the one walk over it."""
        return await cls.get_all({})

    @classmethod
    async def list_by_type(cls, trigger_type: "TriggerType") -> list["Trigger"]:
        """List all Trigger entities of the given type."""
        return await cls.get_all({"trigger_type": trigger_type.value})

    # ── Schedule job management ───────────────────────────────────────────────

    async def _register_schedule_job(self) -> None:
        """Register this trigger with APScheduler. Updates next_run on success.

        Uses a lock to serialize concurrent job registrations and prevent race
        conditions where multiple coroutines add the same job multiple times.
        """
        if not self.id or not self.expr:
            return
        if self.id in _FIRING:
            return
        if self._overdue_one_shot():
            # Its time passed while nothing could run it (the app was closed, the machine asleep).
            # The scheduler drops a run that late and a one-shot has no next one, so it would
            # never happen: run it once now instead. Off stays off; turning it on arms it again.
            if self.enabled:
                from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

                _FIRING.add(self.id)
                create_detached_task(_fire_schedule_job(self.id), name=f"overdue-one-shot-{self.id[:8]}")
            return
        if self._spent_one_shot():
            # Re-arming is idempotent for a cron — the job is replaced and its
            # next run recomputed. For a `date` job it is NOT: the run time is
            # still inside the misfire grace window right after it fires, so
            # re-adding it runs it AGAIN. Any re-index does that — the first GET
            # of a just-written schedule re-syncs its record, which re-arms.
            return
        try:
            from flow_sdk.server.scheduler import _job_registration_lock

            scheduler = _get_scheduler()
            if scheduler:
                async with _job_registration_lock:
                    trigger = _parse_trigger(self.sched_trigger_type or "cron", self.expr, self.timezone)
                    job = scheduler.add_job(
                        _fire_schedule_job,
                        trigger=trigger,
                        id=self.id,
                        name=self.name,
                        args=[self.id],
                        replace_existing=True,
                    )
                    if not self.enabled:
                        job.pause()
                    if job.next_run_time:
                        self.next_run = job.next_run_time
                        await self.update()
        except Exception as e:
            logger.warning(f"Failed to schedule trigger job {self.id}: {e}")

    def _spent_one_shot(self) -> bool:
        """A `date` schedule that has already fired at (or after) its run time."""
        run_date = self._one_shot_date()
        if run_date is None or not self.last_run:
            return False
        last_run = self.last_run
        if run_date.tzinfo is None or last_run.tzinfo is None:
            run_date, last_run = run_date.replace(tzinfo=None), last_run.replace(tzinfo=None)
        return last_run >= run_date

    def _one_shot_date(self) -> Optional[datetime]:
        """A `date` schedule's run time as written (naive when the expr names no zone), else None."""
        if (self.sched_trigger_type or "cron") != "date" or not self.expr:
            return None
        try:
            return datetime.fromisoformat(self.expr)
        except ValueError:
            return None

    def _overdue_one_shot(self) -> bool:
        """A `date` schedule whose run time has passed and that never fired."""
        run_date = self._one_shot_date()
        if run_date is None or self.last_run:
            return False
        if run_date.tzinfo is None:
            if self.timezone:
                from zoneinfo import ZoneInfo  # noqa: PLC0415

                run_date = run_date.replace(tzinfo=ZoneInfo(self.timezone))
            else:
                run_date = run_date.astimezone()
        return run_date <= datetime.now(timezone.utc)

    # ── Calling back into a session ───────────────────────────────────────────

    def calls_back(self, process: Any = None) -> bool:
        """This rule acts on an existing session (``process``, when given): a callback or a reminder."""
        return any(
            a.action_type in SESSION_ACTIONS and (process is None or a.target_type_id == str(process.typeid))
            for a in self.actions
        )

    async def target_process(self) -> Any:
        """The session a ``prompt_process`` / ``remind_process`` action names, or None."""
        from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415

        target = self._session_target()
        if not str(target or "").startswith(f"{AgenticProcess.get_type()}-"):
            return None
        return await AgenticProcess.get_by_typeid(target)

    def _session_target(self) -> Optional[str]:
        return next((a.target_type_id for a in self.actions if a.action_type in SESSION_ACTIONS and a.target_type_id), None)

    async def save_for_session(self, replaces: Optional["Trigger"] = None) -> Optional[str]:
        """Check (``bind_callback``), save and link to its session as ONE step per session, cancelling
        ``replaces`` once the rule is valid. Answers why it can't be saved, or None. The cap is counted
        from the session's links, which only this step writes: two at once would both pass it, and
        each would save the links without the other's."""
        async with keyed_loop_lock(_SETTING_CALLBACK, self._session_target() or str(self.id)):
            problem = await self.bind_callback()
            if problem:
                return problem
            if replaces is not None:
                await replaces.cancel()
            await self.save()
            await self.link_process()
            return None

    def repeats_without_end(self) -> bool:
        """A repeating callback into a session with no number of runs and no end time. Asked on
        create AND on update: an edit must not leave what a create refuses."""
        one_shot = (self.sched_trigger_type or "cron") == "date"
        repeats = self.trigger_type == TriggerType.SCHEDULE and not one_shot
        return self.calls_back() and repeats and not (self.max_runs or self.expires_at)

    async def bind_callback(self) -> Optional[str]:
        """Before the first save of a callback: take the session's project, and answer why it can't
        be saved, in words — or None (also for a rule that is not a callback)."""
        if not self.calls_back():
            return None
        waits_for_reply = self.trigger_type == TriggerType.TAG and bool(self.awaits_reply)
        one_shot = self.trigger_type == TriggerType.SCHEDULE and (self.sched_trigger_type or "cron") == "date"
        repeats = self.trigger_type == TriggerType.SCHEDULE and not one_shot
        if self.repeats_without_end():
            return NEEDS_AN_END
        if not (waits_for_reply or one_shot or repeats):
            return (
                "A callback into a session runs at a set time, on a repeat with an end, or when a message is answered."
            )
        process = await self.target_process()
        if process is None:
            return "The session to call back does not exist."
        if len(await pending_callbacks(process)) >= MAX_PENDING_CALLBACKS:
            return f"This session already has {MAX_PENDING_CALLBACKS} callbacks waiting."
        self.project_id = self.project_id or process.project_id
        return None

    @classmethod
    async def call_back(
        cls,
        process: Any,
        prompt: str,
        *,
        at: Optional[datetime] = None,
        every: Optional[str] = None,
        times: Optional[int] = None,
        until: Optional[datetime] = None,
    ) -> "Trigger":
        """A callback into ``process``: once ``at`` a time, or ``every`` '30s' / '10m' / '2h' / '1d' until
        ``times`` runs or ``until``. Saved, linked to the session and armed. Asking again for a repeat
        that already runs answers that one. Raises ``ValueError`` with the words a caller shows."""
        prompt = (prompt or "").strip()
        if not prompt:
            raise ValueError("A callback needs the prompt the session gets.")
        if bool(at) == bool(every):
            raise ValueError("Give exactly one of at=<time> or every=<'10m'>.")
        if at and (times or until):
            raise ValueError("times / until go with every.")
        if every:
            every = every.strip().lower()
            stored = await type(process).get_by_id(process.id) or process  # its links, as saved
            same = [
                t
                for t in await pending_callbacks(stored)
                if t.sched_trigger_type == "interval" and t.expr == every and any(a.prompt == prompt for a in t.actions)
            ]
            if same:
                return same[0]
        rule = cls(
            name=" ".join(prompt.split())[:60],
            trigger_type=TriggerType.SCHEDULE,
            sched_trigger_type="interval" if every else "date",
            expr=every or at.astimezone().isoformat(timespec="seconds"),
            max_runs=times,
            expires_at=until,
            actions=[
                TriggerAction(action_type=ActionType.PROMPT_PROCESS, target_type_id=str(process.typeid), prompt=prompt)
            ],
            scope="user",
        )
        return await rule._arm_for_session()

    async def _arm_for_session(self, replaces: Optional["Trigger"] = None) -> "Trigger":
        """Check, save, link to its session and arm a callback rule (cancelling ``replaces`` once it is valid)."""
        problem = _schedule_problem(self.expr, self.sched_trigger_type, self.timezone) or await self.save_for_session(replaces)
        if problem:
            raise ValueError(problem)
        from flow_sdk.builtin.trigger_arming import arm_trigger  # noqa: PLC0415

        await arm_trigger(self, replace=True)
        return self

    @classmethod
    async def reminder_of(cls, process: Any) -> Optional["Trigger"]:
        """The person's reminder waiting on ``process`` (one at most), or None."""
        return next(
            (t for t in await pending_callbacks(process) if any(a.action_type == ActionType.REMIND_PROCESS for a in t.actions)),
            None,
        )

    @classmethod
    async def remind(cls, process: Any, at: datetime, prompt: str = "") -> "Trigger":
        """A person's reminder: at ``at`` the session is back on "Needs you", and ``prompt`` (optional) is sent
        into it first. One per session: a new one replaces the one waiting. Raises ``ValueError`` in words."""
        if at.tzinfo is None:
            at = at.astimezone()
        if at <= datetime.now(timezone.utc):
            raise ValueError("Pick a time in the future.")
        old = await cls.reminder_of(process)
        prompt = (prompt or "").strip()
        rule = cls(
            name=f"Remind me: {process.name or 'session'}"[:60],
            trigger_type=TriggerType.SCHEDULE,
            sched_trigger_type="date",
            expr=at.astimezone().isoformat(timespec="seconds"),
            actions=[TriggerAction(action_type=ActionType.REMIND_PROCESS, target_type_id=str(process.typeid), prompt=prompt or None)],
            scope="user",
        )
        return await rule._arm_for_session(replaces=old)

    async def save_run_state(self, *fields: str) -> None:
        """Persist only what a run moved: the row in one write statement, then the record's metadata
        (these fields are ``Persist.TRUE``: a spent one-shot stays spent after an index rebuild).

        A whole save holds the write lock across the asset file, the metadata and the search index,
        and the upkeep schedule runs every minute: one busy moment of the event loop there made every
        other write wait, and fail once it outlasted the busy timeout.
        """
        from flow_sdk.fs_store.fs_record import record_sync_guard  # noqa: PLC0415

        values = self.model_dump(mode="json", include=set(fields), context={"skip_api_serializer": True})
        async with record_sync_guard(self.get_type(), self.id):
            row = await self.save_fields(values)
            if row is None:
                return
            try:
                record = await row.get_record()
                if record is not None:
                    await asyncio.to_thread(record.save_metadata, values)
            except Exception as exc:  # noqa: BLE001 — the row counted the run: it goes on, as after a whole save
                from flow_sdk.fs_store.operations.record_error import from_exception  # noqa: PLC0415

                from_exception(row, exc, trigger="run_state").save()

    async def fire(self) -> None:
        """This schedule's time came: what the scheduler does on its tick — a rule that ended, is off or
        does not run on this machine is skipped, exactly as there."""
        await _fire_schedule_job(str(self.id))

    async def cancel(self, *, tell_session: bool = False, by: str = "") -> None:
        """End it now (status ``cancelled``); the row and its runs stay. ``tell_session`` is for a
        cancel the session did not make itself (a person, in Automations): the session is told —
        unless ``by`` names that very session, which knows."""
        from flow_sdk.automations.lifecycle import end, status  # noqa: PLC0415

        process = await self.target_process() if tell_session and status(self) == "active" else None
        await end(self, "cancelled")
        if process is not None and str(process.id) != by:
            await self.tell_session(
                "a person cancelled it. Nothing more will run; do not set it again by yourself.", process
            )

    async def tell_session(self, words: str, process: Any = None) -> None:
        """Say how this callback ended to the session it was to call back, at its next idle moment."""
        process = process or await self.target_process()
        if process is not None:
            from flow_sdk.builtin.agentic_process.prompt_queue import CALLBACK_SOURCE  # noqa: PLC0415

            await process.deliver_when_idle(f"This is trigger {self.id} ({self.name}): {words}", source=CALLBACK_SOURCE)

    async def delete(self):
        """Every delete leaves nothing behind: no link on the session it calls back, no live subscription."""
        from flow_sdk.builtin.trigger_arming import disarm_trigger  # noqa: PLC0415

        await self.leave_process()
        if self.id:
            await disarm_trigger(str(self.id))
        return await super().delete()

    async def link_process(self) -> None:
        """Put this rule and the session it calls back in each other's shared context. The rule's side
        is what its page shows as "Created through"."""
        from flow_sdk.core.entity.cross_link import cross_link_entities  # noqa: PLC0415

        process = await self.target_process()
        if process is not None and await cross_link_entities(self, process, shared=True):
            await process.notify_updated()

    async def leave_process(self) -> None:
        """A deleted rule leaves its session's context. An ended one stays there: the session's chip
        shows it as ended."""
        process = await self.target_process()
        if process is not None and process.remove_shared_context_entities(self.typeid):
            await process.save()
            await process.notify_updated()

    # ── Hook trigger logic ────────────────────────────────────────────────────

    def match(self, hook_data: HookEventData) -> bool:
        """Check if the hook data matches this trigger's mask."""
        if not self.enabled:
            return False

        hook_dict = hook_data.model_dump(exclude_none=False)

        for key, expected_value in self.mask.items():
            if key not in hook_dict:
                return False
            if hook_dict[key] != expected_value:
                return False

        return True

    async def invoke(self, hook_data: HookEventData) -> ExecutedAction | None:
        """Deliver a matching hook to the automation's wizard."""
        if not self.match(hook_data):
            return None
        return await self.execute_action(hook_data=hook_data)

    async def execute_action(self, *, hook_data: Optional[HookEventData] = None) -> ExecutedAction:
        """Keep the hook response contract while the wizard owns execution."""
        from flow_sdk.automations.execution import AutomationMode, run_automation

        execution = await run_automation(
            self,
            mode=AutomationMode.REAL,
            hook=True,
            inputs={"HOOK": hook_data.model_dump(mode="json")} if hook_data is not None else None,
            include_graph=True,
        )
        result = ExecutedAction(
            trigger_id=self.id,
            trigger_name=self.name,
            action_type=self.action.action_type,
            counter=self.counter,
        )
        result._execution = execution
        return result

    async def get_agent_hooks(self) -> list[TypeId]:
        """Get all agent hooks connected to this trigger."""
        relationships = await self.get_incoming_relationships(
            relationships_filter=QueryFilter(type=BuiltInRelationshipTypes.ConnectedTo)
        )
        return [rel.from_typeid for rel in relationships if rel.from_typeid]

    async def connect_to_agent_hook(self, agent_hook: Union[Entity, TypeId]) -> None:
        """Connect this trigger to an agent hook."""
        if isinstance(agent_hook, Entity):
            agent_hook = agent_hook.typeid

        await self.save_relationship(
            to_e=agent_hook,
            relationship_or_str=BuiltInRelationshipTypes.ConnectedTo,
            direction=RelationshipDirection.Incoming,
        )

    async def disconnect_from_agent_hook(self, agent_hook: Union[Entity, TypeId]) -> None:
        """Disconnect this trigger from an agent hook."""
        if isinstance(agent_hook, Entity):
            agent_hook = agent_hook.typeid

        await self.delete_relationship(to_e=agent_hook, relationship=BuiltInRelationshipTypes.ConnectedTo)

    # ── API Actions ───────────────────────────────────────────────────────────

    @core_action.post(action_name="create")
    async def create_action(cls, request: Request) -> ApiResponse:
        """
        POST /api/v1/graph/trigger — create a hook or schedule trigger.
        """
        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        if not body:
            return ApiFailResponse(message="Request body required", status_code=422)

        name = body.get("name", "")
        if not name:
            return ApiFailResponse(message="name is required", status_code=422)

        trigger_type = body.get("trigger_type", "hook")

        # Every field a person sets (the builder sends them; `check_spec` reads the
        # same list), so an automation created here is complete — not a schedule
        # whose actions, timezone or watch glob were silently dropped.
        from flow_sdk.automations.check import SPEC_FIELDS  # noqa: PLC0415
        from flow_sdk.automations.then import then_of  # noqa: PLC0415

        kwargs: dict[str, Any] = {k: body[k] for k in SPEC_FIELDS if k in body}
        kwargs.update(
            name=name, trigger_type=trigger_type, enabled=body.get("enabled", True), scope=body.get("scope", "user")
        )

        if trigger_type == "tag":
            from flow_sdk.builtin.tag_triggers import validate_tag_trigger

            problem = validate_tag_trigger(body.get("tag_pattern"))
            if problem:
                return ApiFailResponse(message=problem, status_code=422)
        if trigger_type == "schedule":
            kwargs.setdefault("expr", "* * * * *")
            kwargs.setdefault("sched_trigger_type", "cron")
            problem = _schedule_problem(kwargs["expr"], kwargs["sched_trigger_type"], kwargs.get("timezone"))
            if problem:
                return ApiFailResponse(message=problem, status_code=422)
        if trigger_type == "fsop":
            try:
                _validate_watch_path(kwargs.get("watch_path"))
            except ValueError as exc:
                return ApiFailResponse(message=str(exc), status_code=422)
        if "action" in body and "actions" not in body:
            action_data = body["action"]
            kwargs["action"] = TriggerAction(**action_data) if isinstance(action_data, dict) else action_data

        try:
            if body.get("deliver_to"):
                kwargs["deliver_to"] = delivery_address(body["deliver_to"])
            entity = cls(**kwargs)
            then_of(entity)  # steps nothing can read are refused here, not found out by the first run
        except ValueError as exc:  # pydantic ValidationError is a ValueError
            return ApiFailResponse(message=f"That automation can't be saved: {exc}", status_code=422)
        problem = await entity.save_for_session()
        if problem:
            return ApiFailResponse(message=problem, status_code=422)
        # The one arming seam: it also applies the "runs here" gates (another
        # install's copy, a schedule placed on another machine) the indexer path
        # gets — a rule made here must not be armed by a different rule.
        from flow_sdk.builtin.trigger_arming import arm_trigger  # noqa: PLC0415

        await arm_trigger(entity, replace=True)

        return ApiSuccessResponse(data=entity)

    @core_action.post(action_name="cancel")
    async def cancel_action(self, request: Request) -> ApiResponse:
        """POST /graph/trigger/<id>/cancel — end it now (status ``cancelled``); the row and its runs stay."""
        from flow_sdk.automations.lifecycle import status  # noqa: PLC0415

        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        await self.cancel(tell_session=True, by=str((body or {}).get("origin_process") or ""))
        return ApiSuccessResponse(data={"id": self.id, "status": status(self)})

    @core_action.all(action_name="update")
    async def update_action(self, request: Request) -> ApiResponse:
        """
        PUT/PATCH /api/v1/graph/trigger/{id} — update trigger fields.
        Reschedules APScheduler job when updating schedule triggers.
        """
        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        if not body:
            return ApiFailResponse(message="Request body required", status_code=422)

        from flow_sdk.automations.check import SPEC_FIELDS  # noqa: PLC0415
        from flow_sdk.automations.spec_file import SpecFileError, document_path, rewrite  # noqa: PLC0415
        from flow_sdk.automations.then import then_of  # noqa: PLC0415

        if self.is_builtin and set(body) - {"log_mode", *(("enabled",) if self.switchable else ())}:
            return ApiFailResponse(
                message="This automation is built into Flowpad and can't be changed here.", status_code=409
            )
        if "enabled" in body:
            # This machine's switch: the row alone, never the file (``set_trigger_on``).
            await set_trigger_on(self, bool(body["enabled"]))
            body = {k: v for k, v in body.items() if k != "enabled"}
            if not body:
                return ApiSuccessResponse(data=self)
        if "deliver_to" in body:
            # A person's address: the row alone too (``set_trigger_delivery``).
            try:
                await set_trigger_delivery(self, body["deliver_to"])
            except ValueError as exc:
                return ApiFailResponse(message=str(exc), status_code=422)
            body = {k: v for k, v in body.items() if k != "deliver_to"}
            if not body:
                return ApiSuccessResponse(data=self)
        if document_path(self) is not None:
            # Defined in a trigger.json: the FILE is the truth and the row its
            # index, so a row-only write would be reverted by the next re-index.
            try:
                fresh = await rewrite(self, {k: body[k] for k in SPEC_FIELDS if k in body})
            except SpecFileError as exc:
                return ApiFailResponse(message=str(exc), status_code=exc.status_code)
            return ApiSuccessResponse(data=fresh)

        for field in SPEC_FIELDS | {"scope", "log_mode"}:
            if field in body:
                value = body[field]
                if field == "actions":
                    value = [TriggerAction(**a) if isinstance(a, dict) else a for a in value or []]
                    # The validator that keeps legacy `action` = actions[0] runs only
                    # at construction; an in-place edit has to keep them agreeing.
                    self.action = value[0] if value else TriggerAction(action_type=ActionType.NOP)
                setattr(self, field, value)
        if "then" in body:
            try:
                then_of(self)
            except ValueError as exc:
                return ApiFailResponse(message=f"That automation can't be saved: {exc}", status_code=422)
        if "action" in body and "actions" not in body:
            action_data = body["action"]
            self.action = TriggerAction(**action_data) if isinstance(action_data, dict) else action_data
        if self.trigger_type == "schedule":
            problem = _schedule_problem(self.expr or "", self.sched_trigger_type, self.timezone)
            if problem or self.repeats_without_end():
                return ApiFailResponse(message=problem or NEEDS_AN_END, status_code=422)
        if self.trigger_type == "fsop" and "watch_path" in body:
            try:
                _validate_watch_path(self.watch_path)
            except ValueError as exc:
                return ApiFailResponse(message=str(exc), status_code=422)

        if self.trigger_type == "tag":
            # Mirror create: a bad pattern must FAIL the update, not silently
            # decline to arm on re-register.
            from flow_sdk.builtin.tag_triggers import validate_tag_trigger

            problem = validate_tag_trigger(self.tag_pattern)
            if problem:
                return ApiFailResponse(message=problem, status_code=422)

        await self.update()
        from flow_sdk.builtin.trigger_arming import arm_trigger  # noqa: PLC0415

        await arm_trigger(self, replace=True)  # re-arm: pattern / schedule / watch may have changed

        return ApiSuccessResponse(data=self)

    @core_action.delete(action_name="delete")
    async def delete_action(self, request: Request) -> ApiResponse:
        """DELETE /api/v1/graph/trigger/{id}

        A file-defined automation goes with its folder — disarm, folder, row, in
        that order, or the indexer resurrects a row whose folder is still on
        disk. Flowpad's own are refused."""
        from flow_sdk.automations.spec_file import document_path  # noqa: PLC0415

        if self.is_builtin:
            return ApiFailResponse(
                message="This automation is built into Flowpad and can't be deleted.", status_code=409
            )
        if self.id:
            from flow_sdk.builtin.trigger_arming import disarm_trigger

            await disarm_trigger(self.id)
        document = document_path(self)
        if document is not None:
            import asyncio  # noqa: PLC0415
            import shutil  # noqa: PLC0415

            await asyncio.to_thread(shutil.rmtree, document.parent)

        await self.delete()
        return ApiSuccessResponse(data={"deleted": True})

    @core_action.all(action_name="agent_hook")
    async def agent_hook_action(self, request: Request) -> ApiResponse:
        """
        Handle agent hook relationship management for this trigger.

        Routes:
        - GET  /api/v1/graph/trigger/{id}/agent_hook        -> list connected agent hooks
        - POST /api/v1/graph/trigger/{id}/agent_hook/add    -> add agent hook connection
        - POST /api/v1/graph/trigger/{id}/agent_hook/remove -> remove agent hook connection
        """
        from flow_sdk.builtin.agent_hook import AgentHook

        request_info = get_current_request_info()
        if not request_info:
            return ApiFailResponse(message=ErrorMessage.REQUEST_INFO_NOT_AVAILABLE, status_code=500)

        method = request.method.upper()
        sub_action = request_info.sub_path

        if method == HttpMethod.GET.value:
            agent_hook_typeids = await self.get_agent_hooks()
            agent_hooks = []
            for typeid in agent_hook_typeids:
                agent_hook = await AgentHook.get_by_typeid(typeid)
                if agent_hook:
                    agent_hooks.append(agent_hook.model_dump())
            return ApiSuccessResponse(data=agent_hooks)

        elif method == HttpMethod.POST.value:
            body = await request_info.get_post_data()
            if not body:
                return ApiFailResponse(message=ErrorMessage.REQUEST_BODY_REQUIRED, status_code=422)

            agent_hook_id = body.get("agent_hook_id")
            if not agent_hook_id:
                return ApiFailResponse(message=ErrorMessage.AGENT_HOOK_ID_REQUIRED, status_code=422)

            try:
                agent_hook_typeid = TypeId.model_validate(agent_hook_id)
            except Exception as e:
                return ApiFailResponse(message=f"{ErrorMessage.INVALID_AGENT_HOOK_ID_FORMAT}: {e}", status_code=422)

            if sub_action == RelationshipSubAction.ADD:
                await self.connect_to_agent_hook(agent_hook_typeid)
                return ApiSuccessResponse(message=SuccessMessage.AGENT_HOOK_CONNECTED)

            elif sub_action == RelationshipSubAction.REMOVE:
                await self.disconnect_from_agent_hook(agent_hook_typeid)
                return ApiSuccessResponse(message=SuccessMessage.AGENT_HOOK_DISCONNECTED)

            else:
                return ApiFailResponse(message=f"{ErrorMessage.UNKNOWN_SUB_ACTION}: {sub_action}", status_code=404)

        return ApiFailResponse(message=f"{ErrorMessage.METHOD_NOT_ALLOWED} agent_hook", status_code=405)

    @core_action.get(action_name="fires")
    async def fires_action(cls, request: Request) -> ApiResponse:
        """
        GET /api/v1/graph/trigger/fires — raw history rows across ALL rules,
        newest first. Scripts and tests read these; the Automations screen
        reads ``runs``, which folds the same rows into runs.

        Rows are the durable half of a fire; the matching ``trigger.*`` envelope
        is the live half, joined by ``event_id``. They are read separately
        because ``trigger.*`` is not forwarded to the app (see the pin test in
        ``tests/unit/test_trigger_tags.py``) and the bus keeps no history.
        """
        request_info = get_current_request_info()
        params = request_info.request_parameters if request_info else {}
        limit = int(params.get("limit", 200))
        from flow_sdk.fs_store.operations.trigger_log import discover as _discover_trigger_log

        return ApiSuccessResponse(data=_discover_trigger_log(None, limit=limit))

    # ── Automations (docs/automations.md) ─────────────────────────────────────
    # Thin doors over ``flow_sdk/automations``; every answer is an
    # ``automation.*`` DataSpec, dumped. The UI reaches these only through the
    # TS SDK's ``Trigger`` methods.

    # ── stream inbox automations: the builder and the gate's verbs ──────────────────

    @classmethod
    async def on_message(
        cls,
        *,
        catch: str,
        sources: Optional[list[Any]] = None,
        agent: Any,
        prompt: str,
        name: str = "",
        project_id: Optional[str] = None,
        enabled: bool = True,
        message_tags: Optional[list[str]] = None,
    ) -> "Trigger":
        """A rule on messages arriving: when one lands on ``sources`` (every channel when none),
        if ``catch`` is true of it (one yes/no question, 85% sure), have ``agent`` do ``prompt``
        with the message as its input. The screen's Save, the CLI and a ``trigger.json`` all
        produce this row; a rule in a project is written to its file by the caller."""
        from flow_sdk.builtin.trigger_arming import arm_trigger  # noqa: PLC0415
        from flow_sdk.stream_inbox.message_subject import MESSAGE_PROJECTED  # noqa: PLC0415
        from flow_sdk.tags.envelope import target_of  # noqa: PLC0415

        agent_id = f"agent-{agent.id}" if hasattr(agent, "id") else str(agent)
        agent_name = getattr(agent, "name", None) or agent_id
        scope = [target_of("data_source", str(getattr(s, "id", s))) for s in (sources or [])]
        row = cls(
            name=name or f"{catch.strip().rstrip('.')[:1].upper()}{catch.strip().rstrip('.')[1:]} → {agent_name}",
            trigger_type=TriggerType.TAG,
            tag_pattern=MESSAGE_PROJECTED,
            tag_scope=scope,
            gate={"sentence": catch} if catch.strip() else None,
            message_tags=message_tags or [],
            then={"run_agent": {"agent": agent_id, "prompt": prompt}},
            enabled=enabled,
            project_id=project_id,
            scope="user",
        )
        await row.save()
        await arm_trigger(row, replace=True)
        return row

    async def decide_on(self, *, text: Optional[str] = None, message_id: Optional[str] = None) -> Any:
        """Run the decision-only wizard, without recording or accepting a fire."""
        from flow_sdk.automations.execution import run_decision

        return await run_decision(self, text=text, message_id=message_id)

    async def decide_on_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        """The try list: this rule's gate asked of recent states on its sources. A state the rule already
        decided for real answers from the log (no call); the rest are asked now. Each row: ``state``,
        ``verdict``, ``decided_at`` (when it came from the log), ``agentic_process_id``."""
        from flow_sdk.automations.decision_subjects import for_trigger  # noqa: PLC0415
        from flow_sdk.automations.execution import run_decision  # noqa: PLC0415
        from flow_sdk.automations.runs import rows_for  # noqa: PLC0415
        from flow_sdk.fs_store.operations.trigger_log import discover  # noqa: PLC0415

        subject = for_trigger(self)
        op = self.gate_op
        if subject is None or (op is None and not self.message_tags):
            return []
        states = await subject.recent(self, limit)
        known: dict[str, dict[str, Any]] = {}
        # Current tags, not a historical gate answer, determine tag-rule previews.
        if not self.message_tags:
            for row in rows_for(str(self.id), self.name, discover(self.name, limit=limit * 4)):
                sid = row.get("subject_id")
                if sid and row.get("decision") and sid not in known:
                    known[sid] = row
        # The states the log has not decided are asked together: each is one independent call.
        fresh = [s for s in states if subject.subject_id(s) not in known]
        verdicts = dict(
            zip(
                (subject.subject_id(s) for s in fresh),
                await asyncio.gather(*(run_decision(self, state=s) for s in fresh)),
            )
        )
        out: list[dict[str, Any]] = []
        for state in states:
            sid = subject.subject_id(state)
            row = known.get(sid)
            if row is not None:
                # One verdict shape for both: a logged decision says `caught`, a verdict says `met`.
                decision = row["decision"]
                out.append(
                    {
                        "state": state.model_dump(mode="json"),
                        "verdict": {**decision, "met": bool(decision.get("caught"))},
                        "decided_at": row.get("ts"),
                        "agentic_process_id": row.get("agentic_process_id"),
                    }
                )
            else:
                out.append(
                    {
                        "state": state.model_dump(mode="json"),
                        "verdict": verdicts[sid].model_dump(mode="json"),
                        "decided_at": None,
                        "agentic_process_id": None,
                    }
                )
        if self.message_tags:
            # A tag rule is decided by the message's tags: the try list shows them, not a confidence.
            from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
            from flow_sdk.db.drivers.query import ExpressionNode, QueryOp  # noqa: PLC0415

            ids = [row["state"].get("message_id") for row in out if row["state"].get("message_id")]
            found = (
                await FlowMessage.get_all(
                    QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["id", ids])), hydrate=False
                )
                if ids
                else []
            )
            tags = {str(m.id): list(m.tags or []) for m in found}
            for row in out:
                row["tags"] = tags.get(row["state"].get("message_id") or "", [])
        return out

    @classmethod
    async def runs(
        cls,
        trigger_id: Optional[str] = None,
        *,
        include_declined: bool = False,
        include_tests: bool = True,
        include_builtin: bool = True,
        limit: int = 200,
    ) -> list[Any]:
        """Runs newest first — one rule's when ``trigger_id`` is given (its own log, by name), else every
        rule's. Each launched agent run is asked how it ended. ``include_builtin=False`` leaves out
        Flowpad's own (a transcript watcher fires on every step of an agent's work)."""
        from flow_sdk.automations.runs import DECLINED_CODES, fold, join_processes, rows_for  # noqa: PLC0415
        from flow_sdk.fs_store.operations.trigger_log import discover  # noqa: PLC0415

        if trigger_id:
            row = await cls.get_by_id(trigger_id)
            # The log is keyed by rule name: one file. A renamed rule's old rows sit under its old name.
            rows = rows_for(
                trigger_id,
                row.name if row else None,
                discover(row.name, limit=limit * 2) if row else discover(None, limit=10_000, per_rule=limit * 2),
            )
        elif not include_builtin:
            builtin = {str(t.id) for t in await cls.every() if t.is_builtin}
            rows = [r for r in discover(None, limit=10_000, per_rule=limit * 2) if r.get("trigger_id") not in builtin][
                : limit * 2
            ]
        else:
            rows = discover(None, limit=limit * 2)
        runs = fold(rows)
        if not include_tests:
            runs = [r for r in runs if not r.is_test]
        if not include_declined:
            runs = [r for r in runs if r.reason_code not in DECLINED_CODES]
        return await join_processes(runs[:limit])

    @classmethod
    async def started_last_hour(cls) -> int:
        """Real fires (not tests, not skips) younger than an hour over the person's own rules — the
        top-bar count. Tails the logs; no describing, no joining."""
        from flow_sdk.automations.runs import rows_for, started_since  # noqa: PLC0415
        from flow_sdk.fs_store.operations.trigger_log import discover  # noqa: PLC0415

        # Each own rule's log tail, read by name (Flowpad's own rules are never opened), counted on the
        # raw rows: nothing is folded, described or joined for a number.
        floor = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        return sum(
            started_since(rows_for(str(t.id), t.name, discover(t.name, limit=LAST_HOUR_ROWS)), floor)
            for t in await cls.every()
            if not t.is_builtin and t.name
        )

    @classmethod
    async def overview(cls, *, include_inactive: bool = False) -> list[Any]:
        """Every automation as a sentence with its health (``automation.summary``)."""
        from flow_sdk.automations.overview import overview  # noqa: PLC0415

        return await overview(include_inactive=include_inactive)

    @core_action.post(action_name="decide_spec")
    async def decide_spec_action(cls, request: Request) -> ApiResponse:
        """POST /api/v1/graph/trigger/decide_spec — the fast test for a rule not saved yet (or edited):
        ``{"spec": {<trigger fields>}, "text": …}`` or ``"message_id"``. Answers the verdict; records nothing."""
        from pydantic import ValidationError  # noqa: PLC0415

        from flow_sdk.automations.check import trigger_from_spec  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        try:
            draft = trigger_from_spec(body.get("spec") if isinstance(body.get("spec"), dict) else {})
        except (ValidationError, ValueError) as exc:
            return ApiFailResponse(message=f"That rule can't be read: {exc}", status_code=422)
        verdict = await draft.decide_on(text=body.get("text"), message_id=body.get("message_id"))
        return ApiSuccessResponse(data=verdict.model_dump(mode="json"))

    @core_action.post(action_name="decide_on")
    async def decide_on_action(self, request: Request) -> ApiResponse:
        """POST /api/v1/graph/trigger/{id}/decide_on — the fast test: ``{"text": …}`` or ``{"message_id": …}``.
        Answers the verdict (``compute.returned.decision``). Nothing is recorded, nothing runs."""
        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        verdict = await self.decide_on(text=body.get("text"), message_id=body.get("message_id"))
        return ApiSuccessResponse(data=verdict.model_dump(mode="json"))

    @core_action.get(action_name="decide_on_recent")
    async def decide_on_recent_action(self, request: Request) -> ApiResponse:
        """GET /api/v1/graph/trigger/{id}/decide_on_recent?limit=20 — the try list: the rule's gate
        asked of recent states on its sources. A state the rule already decided for real answers
        from the log (no call); the rest are asked now. Each row: the state, its verdict, ``decided_at``
        when it came from the log."""
        params = get_current_request_info().request_parameters or {}
        limit = max(1, min(50, int(params.get("limit", 20))))
        return ApiSuccessResponse(data=await self.decide_on_recent(limit))

    @core_action.get(action_name="started_last_hour")
    async def started_last_hour_action(cls, request: Request) -> ApiResponse:
        """GET /api/v1/graph/trigger/started_last_hour — real fires in the last hour over the person's
        own rules: the top-bar count, cheap enough to poll."""
        return ApiSuccessResponse(data=await cls.started_last_hour())

    @core_action.post(action_name="set-package-on")
    async def set_package_on_action(cls, request: Request) -> ApiResponse:
        """POST /api/v1/graph/trigger/set-package-on {parent_type_id, on} — turn every automation of one package
        (the agent or wizard whose folder holds them) on or off on THIS machine. Answers how many changed."""
        body = await get_current_request_info().get_post_data() or {}
        parent = str(body.get("parent_type_id") or "")
        if not parent:
            return ApiFailResponse(message="parent_type_id is required", status_code=422)
        changed = await set_package_on(parent, bool(body.get("on", True)))
        return ApiSuccessResponse(data={"changed": len(changed)})

    @core_action.get(action_name="overview")
    async def overview_action(cls, request: Request) -> ApiResponse:
        """GET /api/v1/graph/trigger/overview — every automation, this machine's and the Flowpad cloud's, as
        a sentence with its health and where it runs. When the cloud's cannot be listed, a ``warnings``
        entry (CLOUD_SIGNED_OUT / CLOUD_UNAVAILABLE) says why.

        ``?include_inactive=true`` also lists copies under other installs (never armed)."""
        from flow_sdk.automations.overview import overview_with_cloud  # noqa: PLC0415

        params = get_current_request_info().request_parameters or {}
        include_inactive = str(params.get("include_inactive", "false")).lower() == "true"
        rows, warning = await overview_with_cloud(include_inactive=include_inactive)
        warnings = [{"error_code": warning.code, "message": warning.message}] if warning else []
        return ApiSuccessResponse(data=[r.model_dump(mode="json") for r in rows], warnings=warnings)

    @core_action.get(action_name="next_runs")
    async def next_runs_action(cls, request: Request) -> ApiResponse:
        """GET /api/v1/graph/trigger/next_runs?expr=&sched_trigger_type=&timezone=&n=5

        When a schedule — saved or still being edited — fires next, plus how it
        reads. A bad expression is a 422 that says what is wrong."""
        from flow_sdk.automations.schedule import next_fire_times, read_schedule, schedule_text  # noqa: PLC0415

        params = get_current_request_info().request_parameters or {}
        expr = str(params.get("expr") or "").strip()
        kind = str(params.get("sched_trigger_type") or "cron")
        tz = str(params.get("timezone") or "") or None
        try:
            count = max(1, min(20, int(params.get("n", 5))))
            times = next_fire_times(expr, kind, tz, count)
        except (ValueError, KeyError, TypeError) as exc:
            return ApiFailResponse(message=f"That schedule can't be read: {exc}", status_code=422)
        schedule = read_schedule(expr, kind, tz)
        return ApiSuccessResponse(
            data={
                "times": [t.isoformat() for t in times],
                "schedule": schedule.model_dump(mode="json"),
                "text": schedule_text(schedule),
            }
        )

    @core_action.get(action_name="occurrences")
    async def occurrences_action(cls, request: Request) -> ApiResponse:
        """GET /api/v1/graph/trigger/occurrences?from=&to= — the person's schedules as calendar rows in
        that window (ISO times): what ran, and what will. One that fires several times a day is one
        all-day row per day."""
        from flow_sdk.automations.occurrences import occurrences  # noqa: PLC0415

        params = get_current_request_info().request_parameters or {}
        try:
            start = datetime.fromisoformat(str(params.get("from") or ""))
            end = datetime.fromisoformat(str(params.get("to") or ""))
        except ValueError:
            return ApiFailResponse(message="from and to are ISO times", status_code=422)
        if start.tzinfo is None or end.tzinfo is None or end <= start or end - start > timedelta(days=400):
            return ApiFailResponse(message="from and to are ISO times with a zone, at most 400 days apart", status_code=422)
        return ApiSuccessResponse(data=[o.model_dump(mode="json") for o in await occurrences(start, end)])

    @core_action.post(action_name="check")
    async def check_action(self, request: Request) -> ApiResponse:
        """POST /api/v1/graph/trigger/{id}/check — *Check*: would it run, and what would it do.

        No side effects. Optional body ``{"event": {tag, target?, scope?}}``
        checks an event automation against that event, field by field."""
        from flow_sdk.automations.check import check  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        event = body.get("event") if isinstance(body, dict) else None
        result = await check(self, event if isinstance(event, dict) else None)
        return ApiSuccessResponse(data=result.model_dump(mode="json"))

    @core_action.post(action_name="check_spec")
    async def check_spec_action(cls, request: Request) -> ApiResponse:
        """POST /api/v1/graph/trigger/check_spec — *Check* for an automation not saved yet.

        Body ``{"spec": {<trigger fields>}, "event"?: {...}}``. Fields the entity
        rejects are a 422 with the reason."""
        from pydantic import ValidationError  # noqa: PLC0415

        from flow_sdk.automations.check import check, trigger_from_spec  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        try:
            draft = trigger_from_spec(body.get("spec") or {})
        except (ValidationError, ValueError, TypeError) as exc:
            return ApiFailResponse(message=f"That automation can't be read: {exc}", status_code=422)
        event = body.get("event")
        result = await check(draft, event if isinstance(event, dict) else None)
        return ApiSuccessResponse(data=result.model_dump(mode="json"))

    @core_action.post(action_name="propose")
    async def propose_action(cls, request: Request) -> ApiResponse:
        """POST /api/v1/graph/trigger/propose — a change to the automation form beside a chat.

        Body ``{"process_id", "automation": <id, or null for a new one>, "form": {<AutomationForm fields>}}``: only
        the fields named change, on the page, unsaved. No automation is created, changed or turned on here."""
        from pydantic import ValidationError  # noqa: PLC0415

        from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
        from flow_sdk.schema.data_spec.automation_spec import AutomationForm  # noqa: PLC0415
        from flow_sdk.schema.data_spec.spec import validation_summary  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        try:
            fields = AutomationForm.model_validate(body.get("form") or {}).model_dump(mode="json", exclude_unset=True)
        except ValidationError as exc:
            return ApiFailResponse(message=f"That can't go in the form: {validation_summary(exc)}", status_code=422)
        process = await AgenticProcess.get_by_id(str(body.get("process_id") or ""))
        if process is None:
            return ApiFailResponse(message="That session does not exist.", status_code=404)
        return ApiSuccessResponse(data=await process.propose_form(fields, body.get("automation") or None))

    @core_action.post(action_name="link-chat")
    async def link_chat_action(self, request: Request) -> ApiResponse:
        """POST /api/v1/graph/trigger/{id}/link-chat ``{"process_id"}`` — this automation is the one that chat
        works on, and an automations page beside it becomes this one. Called after every save, the page's and the
        chat's own."""
        from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        process = await AgenticProcess.get_by_id(str(body.get("process_id") or ""))
        if process is None:
            return ApiFailResponse(message="That session does not exist.", status_code=404)
        shown = (process.context_data or {}).get("last_shown") or {}
        options, beside = shown.get("options") or {}, None
        if shown.get("view_type") == "automations" and options.get("trigger") != str(self.id):
            came_from = {k: options[k] for k in ("message", "conversation", "back") if k in options}
            beside = {**shown, "options": {"trigger": str(self.id), **came_from}}
        # The same key as the page's Vibe button (``MessageRulePage.tsx``).
        await process.settle_on(self.typeid, f"automation:{self.id}", beside)
        return ApiSuccessResponse(data={"id": self.id})

    @core_action.get(action_name="samples")
    async def samples_action(self, request: Request) -> ApiResponse:
        """GET /api/v1/graph/trigger/{id}/samples — recent real events to test this automation with."""
        from flow_sdk.automations.samples import samples_for  # noqa: PLC0415

        return ApiSuccessResponse(data=samples_for(self))

    @core_action.get(action_name="recent_events")
    async def recent_events_action(cls, request: Request) -> ApiResponse:
        """GET /api/v1/graph/trigger/recent_events?pattern=&target= — recent forwarded events a
        pattern would receive (for an automation not saved yet)."""
        from flow_sdk.automations.samples import forwarded_matching  # noqa: PLC0415

        params = get_current_request_info().request_parameters or {}
        pattern = str(params.get("pattern") or "")
        if not pattern:
            return ApiSuccessResponse(data=[])
        return ApiSuccessResponse(data=forwarded_matching(pattern, str(params.get("target") or "") or None))

    @core_action.get(action_name="bus_map")
    async def bus_map_action(cls, request: Request) -> ApiResponse:
        """GET /api/v1/graph/trigger/bus_map — every event type, how often it happened since the
        app started, which automations listen, and what they do."""
        from flow_sdk.automations.bus_map import bus_map  # noqa: PLC0415

        return ApiSuccessResponse(data=(await bus_map()).model_dump(mode="json"))

    @core_action.post(action_name="match_pattern")
    async def match_pattern_action(cls, request: Request) -> ApiResponse:
        """POST /api/v1/graph/trigger/match_pattern — the pattern sandbox.

        Body ``{"pattern", "target_filter"?, "event": {tag, target, scope?}}`` →
        ``{"matches": bool, "parts": {tag, target, scope}, "problem"}``. Nothing is saved."""
        from flow_sdk.tags.bus import explain_subscription_match  # noqa: PLC0415
        from flow_sdk.tags.grammar import tag_pattern_problem  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        pattern = str(body.get("pattern") or "")
        problem = tag_pattern_problem(pattern) if pattern != "*" else None
        event = body.get("event") or {}
        parts = explain_subscription_match(
            pattern,
            str(event.get("tag") or ""),
            str(event.get("target") or ""),
            target_filter=body.get("target_filter") or None,
            scope_filter=body.get("scope_filter") or None,
            scope=list(event.get("scope") or []),
        )
        return ApiSuccessResponse(
            data={"matches": problem is None and all(parts.values()), "parts": parts, "problem": problem}
        )

    @core_action.get(action_name="runs")
    async def runs_action(cls, request: Request) -> ApiResponse:
        """GET /api/v1/graph/trigger/runs?trigger_id=&status=&include_tests=true&include_builtin=true&limit=200

        Runs newest first — one automation's when ``trigger_id`` is given, else
        every automation's. ``include_builtin=false`` leaves out Flowpad's own (a
        transcript watcher fires on every step of an agent's work and would bury
        everything else). Each launched agent run is asked how it ended."""
        params = get_current_request_info().request_parameters or {}

        def flag(name: str, default: str) -> bool:
            return str(params.get(name, default)).lower() == "true"

        runs = await cls.runs(
            str(params.get("trigger_id") or "") or None,
            include_declined=flag("include_declined", "false"),
            include_tests=flag("include_tests", "true"),
            include_builtin=flag("include_builtin", "true"),
            limit=max(1, min(1000, int(params.get("limit", 200)))),
        )
        status = str(params.get("status") or "")
        if status:
            runs = [r for r in runs if r.status == status]
        return ApiSuccessResponse(data=[r.model_dump(mode="json") for r in runs])

    @classmethod
    async def run(cls, run_id: str) -> Optional["AutomationRun"]:
        """One run by its id (``RunOnceStarted.run_id``, or a row of ``runs``), with its agent run's
        outcome. A test run whose history row is not written yet answers ``status: "running"``; None
        when the id names nothing."""
        from datetime import datetime, timezone  # noqa: PLC0415

        from flow_sdk.automations.run_once import running  # noqa: PLC0415
        from flow_sdk.automations.runs import fold, join_processes  # noqa: PLC0415
        from flow_sdk.fs_store.operations.trigger_log import discover  # noqa: PLC0415
        from flow_sdk.schema.data_spec.automation_spec import AutomationRun  # noqa: PLC0415

        if not run_id:
            return None
        # A test run still in flight is answered from memory: the history is not read (a schedule's row
        # is not even written until the run ends), so following a run costs nothing while it works.
        trigger_id = running(run_id)
        if trigger_id is not None:
            return AutomationRun(
                id=run_id,
                trigger_id=trigger_id,
                ts=datetime.now(timezone.utc).isoformat(),
                status="running",
                is_test=True,
            )
        for found in fold(discover(None, limit=5000)):
            if found.id == run_id:
                (joined,) = await join_processes([found])
                return joined
        return None

    @core_action.get(action_name="run")
    async def run_action(cls, request: Request) -> ApiResponse:
        """GET /api/v1/graph/trigger/run?id=<run id> — one run, with its agent run's outcome."""

        params = get_current_request_info().request_parameters or {}
        run = await cls.run(str(params.get("id") or ""))
        if run is None:
            return ApiFailResponse(message="That run is no longer in the history.", status_code=404)
        return ApiSuccessResponse(data=run.model_dump(mode="json"))

    @core_action.get(action_name="discover")
    async def discover_action(cls, request: Request) -> ApiResponse:
        """
        GET /api/v1/graph/trigger/discover — scan filesystem rules, sync to DB.
        All discovered triggers are hook type.
        """
        from flow_sdk.rules.engine import RuleEngine

        engine = RuleEngine()
        rules = engine.all_rules()
        triggers = []
        for rule in rules:
            existing = await cls.get_one({"name": rule.name})
            if existing is None:
                existing = cls(name=rule.name)
            existing.trigger_type = "hook"
            existing.description = getattr(rule, "description", "") or existing.description
            existing.scope = str(getattr(rule, "scope", "system") or "system")
            existing.hook_events = list(getattr(rule, "hook_events", []) or [])
            existing.log_mode = getattr(rule, "log_mode", "activations") or "activations"
            existing.path = str(rule.record_dir) if rule.record_dir else None
            if existing.id:
                await existing.update()
            else:
                await existing.save()
            triggers.append(existing)
        return ApiSuccessResponse(data=triggers)

    @core_action.post(action_name="test")
    async def test_action(self, request: Request) -> ApiResponse:
        """
        POST /api/v1/graph/trigger/{id}/test — *Run once now*.

        One rule for every kind (``automations/run_once.py``): runs even when the
        automation is off, spends nothing a real fire spends, logs ``is_test``.
        Optional body ``{"event": {tag, target?, data?}}`` picks the envelope an
        event rule runs with. Answers ``automation.run_once`` at once; the work
        continues in the background and shows up in the automation's runs.
        """
        from flow_sdk.automations.run_once import RunOnceRefused, run_once  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        event = body.get("event") if isinstance(body, dict) else None
        try:
            started = await run_once(
                self,
                event if isinstance(event, dict) else None,
                message_id=body.get("message_id") if isinstance(body, dict) else None,
            )
        except RunOnceRefused as exc:
            return ApiFailResponse(message=str(exc), status_code=422)
        return ApiSuccessResponse(data=started.model_dump(mode="json"))

    @core_action.post(action_name="run-now")
    async def run_now_action(self, request: Request) -> ApiResponse:
        """
        POST /api/v1/graph/trigger/{id}/run-now — *Run now* on a *Missed trigger* card.

        A real run, forced: the session it calls back may hold a detached worker (one with no
        terminal attached), which made it miss; that worker is ended first, then the rule runs.
        """
        process = await self.target_process()
        ended = await process.end_detached() if process is not None else False
        await run_schedule_fire(self, None, is_test=False)
        return ApiSuccessResponse(data={"ended_detached": ended})

    @core_action.all(action_name="run-existing")
    async def run_existing_action(self, request: Request) -> ApiResponse:
        """
        A message rule on the messages that already carry its tag ("Run on existing").

        - GET  /api/v1/graph/trigger/{id}/run-existing -> ``{"count": n}``: the unread tagged messages it never ran on
        - POST /api/v1/graph/trigger/{id}/run-existing -> ``{"queued": n}``: queued once on each of them
        """
        from flow_sdk.stream_inbox.message_tags import existing_targets, run_on_existing  # noqa: PLC0415

        if request.method.upper() == "POST":
            return ApiSuccessResponse(data={"queued": await run_on_existing(str(self.id))})
        return ApiSuccessResponse(data={"count": len(await existing_targets(str(self.id)))})

    @core_action.all(action_name="trigger-content")
    async def trigger_content_action(self, request: Request) -> ApiResponse:
        """
        Read or write the trigger.py content for this trigger's rule.

        Routes:
        - GET /api/v1/graph/trigger/{id}/trigger-content -> read trigger.py
        - PUT /api/v1/graph/trigger/{id}/trigger-content -> write trigger.py
        """
        if not self.path:
            return ApiFailResponse(
                message="This automation has no rule code: only agent rules from a rule folder do.", status_code=404
            )
        from pathlib import Path

        from flow_sdk.assets.directory import AssetDir

        directory = AssetDir(Path(self.path))
        trigger_file = directory.os_path / "trigger.py"
        method = request.method.upper()
        if method == "GET":
            if not trigger_file.exists():
                return ApiFailResponse(message="trigger.py not found", status_code=404)
            content = directory.read_asset("trigger.py")
            return ApiSuccessResponse(data={"content": content})
        elif method == "PUT":
            request_info = get_current_request_info()
            body = await request_info.get_post_data() if request_info else {}
            content = (body or {}).get("content", "")
            directory.load_asset("trigger.py", content=content)
            return ApiSuccessResponse(data={"saved": True})
        return ApiFailResponse(message=f"{ErrorMessage.METHOD_NOT_ALLOWED} trigger-content", status_code=405)

    @core_action.get(action_name="log")
    async def log_action(self, request: Request) -> ApiResponse:
        """
        GET /api/v1/graph/trigger/{id}/log — fetch trigger evaluation log entries.
        Works for both hook and schedule triggers (uses trigger name as rule key).
        """
        request_info = get_current_request_info()
        params = request_info.request_parameters if request_info else {}
        limit = int(params.get("limit", 500))
        triggered_only = str(params.get("triggered_only", "false")).lower() == "true"
        from flow_sdk.fs_store.operations.trigger_log import discover as _discover_trigger_log

        entries = _discover_trigger_log(self.name, limit=limit)
        if triggered_only:
            entries = [e for e in entries if e.get("trigger")]
        return ApiSuccessResponse(data=entries)

    @core_action.all(action_name="meta")
    async def meta_action(self, request: Request) -> ApiResponse:
        """
        PATCH /api/v1/graph/trigger/{id}/meta — update log_mode.
        """
        if request.method.upper() != "PATCH":
            return ApiFailResponse(message=f"{ErrorMessage.METHOD_NOT_ALLOWED} meta", status_code=405)
        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        log_mode = (body or {}).get("log_mode")
        if log_mode not in ("all", "activations"):
            return ApiFailResponse(message="log_mode must be 'all' or 'activations'", status_code=422)
        self.log_mode = log_mode
        await self.update()
        if self.path:
            from pathlib import Path

            from flow_sdk.rules.activation_rule import ActivationRule

            record_file = Path(self.path) / "record.json"
            if record_file.exists():
                try:
                    rule = ActivationRule.load_record(record_file)
                    rule.save_log_mode(log_mode)
                except Exception:
                    pass
        return ApiSuccessResponse(data={"log_mode": log_mode})


async def set_trigger_on(trigger: Trigger, on: bool, *, notify: bool = True) -> Trigger:
    """Turn ``trigger`` on or off on THIS machine — the only writer of ``enabled``.

    The row alone is saved (``write_projection``): the trigger's file is never touched, so a person's
    choice is not a change to the project and no ``git pull`` can move it. Then it is re-armed, the way
    every edit ends: each kind honours off itself (a tag unsubscribes, a schedule's job pauses)."""
    from flow_sdk.builtin.trigger_arming import arm_trigger  # noqa: PLC0415
    from flow_sdk.core.entity.projected_fields import PROJECTION_SENTINEL  # noqa: PLC0415
    from flow_sdk.core.entity.setup_skip_mark import write_projection  # noqa: PLC0415

    trigger._set_projection("decided", True, PROJECTION_SENTINEL)
    await write_projection(trigger, "enabled", bool(on))
    await arm_trigger(trigger, replace=True)
    if notify:
        _project_setup_changed(trigger)
    return trigger


async def set_trigger_delivery(trigger: Trigger, address: object) -> Trigger:
    """Say who gets ``trigger``'s results on THIS machine (empty: nobody) — the only writer of ``deliver_to``.
    The row alone is saved, like ``set_trigger_on``. Raises ``ValueError`` for a value that is no address."""
    from flow_sdk.core.entity.setup_skip_mark import write_projection  # noqa: PLC0415

    await write_projection(trigger, "deliver_to", delivery_address(address) or None)
    return trigger


async def set_package_on(parent_type_id: str, on: bool, *, project_id: str = "") -> list[Trigger]:
    """A package is one switch: every automation of ``parent_type_id`` (in ``project_id`` when given) on or off
    here, together. Answers the rules it set."""
    match: dict[str, Any] = {"parent_type_id": parent_type_id}
    if project_id:
        match["project_id"] = project_id
    rules = [rule for rule in await Trigger.get_all({"match": match}) if not rule.is_builtin]
    for rule in rules:
        await set_trigger_on(rule, on, notify=False)
    for project in {str(rule.project_id) for rule in rules if rule.project_id}:  # one re-read per project
        from flow_sdk.core.project_status import SETUP, mark_stale  # noqa: PLC0415

        mark_stale(project, [SETUP])
    return rules


def _project_setup_changed(trigger: Trigger) -> None:
    """A project's rule was decided or arrived: its "Setup required" answer is re-read (``core/project_status``)."""
    if not trigger.project_id:
        return
    from flow_sdk.core.project_status import SETUP, mark_stale  # noqa: PLC0415

    mark_stale(str(trigger.project_id), [SETUP])


# A reply wait says when it ended unanswered: its on-end hook registers on import (automations/lifecycle.on_end).
import flow_sdk.builtin.reply_callbacks  # noqa: E402, F401
