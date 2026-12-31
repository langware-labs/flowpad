"""TAG triggers — Trigger entities as unified-bus subscriptions
(docs/flow-events.md phase 4).

A ``TriggerType.TAG`` trigger declares ``{tag_pattern, tag_target?,
tag_scope?}`` and fires through the SAME machinery as every other trigger
kind: counter/last_run update → ``trigger.fired`` emission → flow activation
(``on_trigger_fired``) → action dispatch via the handler registry →
trigger-log entry.

The log row carries the causing envelope as three lean scalars
(``cause_event_id`` / ``cause_tag`` / ``cause_target``) plus its OWN
``event_id``, not a full ``model_dump``. An earlier version of this module
passed ``event=event.model_dump()`` and claimed the row "embeds the full
envelope"; ``append_entry`` copies a fixed key set and silently dropped it, so
that was never true — see the note in ``fs_store/operations/trigger_log.py``.

Safety, because the bus has no budgets:

* **Self-loop brake** — the STRUCTURAL cycle guard, mirroring flow
  subscriptions (``graph_workflow_manager/manager.py``). A fire whose causing
  envelope already carries this trigger's own target in ``ctx.scope`` is
  dropped, which stops A→A and A→B→A. Cross-trigger chaining stays legal.
* **Storm guard** — a per-trigger fixed window (``max_fires_per_minute``,
  default 30). Exceeding it drops fires and records ONE suppression per window
  — never silent. Containment for volume; the brake above is what handles
  cycles.
* **Confirm-against-store (law 5)** — optional ``confirm: {type, filter}``;
  when set, the entity query must match or the fire is skipped (event says
  *check now*; the store says *it's true*).

Registration mirrors the schedule/fsop lifecycle: armed on create/update
(replacing any prior subscription — the APScheduler ``replace_existing``
idiom), torn down on delete/disable, and swept at boot next to
``fsop_watcher.start()``.
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import TYPE_CHECKING, Any, Callable, Optional

from flow_sdk.tags import FixedWindowStormGuard, validate_bus_pattern

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.builtin.trigger import Trigger
    from flow_sdk.tags.envelope import FlowEvent

logger = logging.getLogger(__name__)

# trigger id → bus unsubscriber (one live subscription per TAG trigger).
_subscriptions: dict[str, Callable[[], None]] = {}
# trigger id → fire lock: fires for ONE trigger process sequentially, so the
# counter's read-modify-write can't lose updates under concurrent events and
# the storm window counts deterministically. Different triggers stay parallel.
_locks: dict[str, "asyncio.Lock"] = {}
# Per-trigger fire cap — the shared tags-owned guard shape.
_storm_guard = FixedWindowStormGuard()
#: How many recent matching envelopes each armed rule remembers.
RECENT_MATCHES_PER_TRIGGER = 5
# trigger id → its last matching envelopes (newest last). What *Run once now*
# offers to test with: a real event, not a sample. In memory only — the bus keeps
# no history, and this is a convenience, never a record. The envelope itself is
# kept and serialized only when read: the fire path does no extra work.
_recent_matches: dict[str, "deque[FlowEvent]"] = {}


def validate_tag_trigger(pattern: Optional[str]) -> Optional[str]:
    """The pointed pre-save check — delegates to the tags-owned grammar gate."""
    return validate_bus_pattern(pattern)


def register_tag_trigger(trigger: "Trigger") -> None:
    """Arm (or re-arm, replacing) the bus subscription for one TAG trigger."""
    from flow_sdk.builtin.trigger_arming import trigger_runs_here
    from flow_sdk.tags import event_bus

    _unsubscribe(trigger.id)  # the minute's fire count stays: an edit is not a fresh budget
    if trigger.message_tags or trigger.is_message_classifier:
        # Message tag admission is durable and message-ordered, not bus fan-out. The classifier is
        # the first entry of that same queue.
        return
    if not trigger.enabled or not trigger_runs_here(trigger):
        return
    problem = validate_tag_trigger(trigger.tag_pattern)
    if problem:
        logger.warning("TAG trigger %s not armed: %s", trigger.name, problem)
        return
    trigger_id = trigger.id

    async def _handler(event: "FlowEvent") -> None:
        _recent_matches.setdefault(trigger_id, deque(maxlen=RECENT_MATCHES_PER_TRIGGER)).append(event)
        await _fire_tag_trigger(trigger_id, event)

    _subscriptions[trigger_id] = event_bus.on(
        trigger.tag_pattern,
        _handler,
        target=trigger.tag_target or None,
        scope=list(trigger.tag_scope) or None,
    )
    logger.info("TAG trigger %s armed: %s target=%s",
                trigger.name, trigger.tag_pattern, trigger.tag_target or "*")


def recent_matches(trigger_id: str) -> list[dict[str, Any]]:
    """The last envelopes that matched this ARMED rule, newest first, trimmed like the ws ring."""
    from flow_sdk.tags.ws_forward import _retainable

    return [_retainable(e) for e in reversed(_recent_matches.get(trigger_id, ()))]


def _unsubscribe(trigger_id: Optional[str]) -> None:
    unsub = _subscriptions.pop(trigger_id or "", None)
    if unsub:
        unsub()


def unregister_tag_trigger(trigger_id: Optional[str]) -> None:
    _unsubscribe(trigger_id)
    _storm_guard.clear(trigger_id or "")
    _locks.pop(trigger_id or "", None)


async def start_tag_triggers() -> None:
    """Boot sweep: arm every enabled TAG trigger (fsop_watcher.start pattern)."""
    from flow_sdk.builtin.trigger import Trigger
    from flow_sdk.builtin.trigger_arming import arm_trigger  # noqa: PLC0415
    from flow_sdk.schema.data_spec.trigger_types import TriggerType

    for trigger in await Trigger.list_by_type(TriggerType.TAG):
        await arm_trigger(trigger)   # the one gate: its place (`runs_on`), then the subscription


def _suppressed(trigger: "Trigger", reason_code: str, reason: str,
                cause: Optional["FlowEvent"] = None, *, run_id: Optional[str] = None, wizard=None) -> None:
    """Record a declined fire on BOTH halves — the bus and the JSONL log.

    Every branch here was silent before: only the storm guard wrote a row, and
    a ``confirm`` rejection wrote nothing at all, which is why "I made a trigger
    and nothing happened" had no answer anywhere in the product.
    """
    from flow_sdk.builtin.trigger_on_tag import emit_trigger_suppressed

    trigger_id = trigger.id or ""
    name = trigger.name or trigger_id
    # A self-loop notice must not go back on the bus. `trigger.suppressed`
    # carries `trigger:<id>` innermost in its scope and is itself a `trigger.*`
    # event, so for a rule subscribed to `trigger.*` the notice re-enters, trips
    # the brake again, and emits another notice — forever. The brake stops the
    # FIRE (counter stays 1) while the cascade runs unbounded underneath it,
    # which is how this hid: a fixed-sleep test settle simply stopped looking.
    # Every other reason code terminates, because the notice it emits is caught
    # by the brake on re-entry.
    event_id = None
    if reason_code != "self_loop":
        event_id = emit_trigger_suppressed(
            trigger_id, str(trigger.trigger_type), name,
            reason_code=reason_code, detail=reason,
            project_id=trigger.project_id, cause=cause,
        )
    _append_log(name, {
        **({"id": run_id} if run_id else {}),
        "wizard": wizard,
        "hook_event": "storm_suppressed" if reason_code == "storm" else "tag_suppressed",
        "trigger": False,
        "reason": reason,
        "reason_code": reason_code,
        "rule_name": name,
        "trigger_id": trigger_id,
        "trigger_type": str(trigger.trigger_type),
        "event_id": event_id,
        **_cause_keys(cause),
    })


def _cause_keys(cause: Optional["FlowEvent"]) -> dict[str, Any]:
    """The three lean scalars describing a causing envelope.

    Deliberately NOT ``cause.model_dump()``: a ``graph_workflow.*`` cause carries
    stdout/stderr tails (the reason ws_forward has MAX_RETAINED_DATA_CHARS), and
    1000 rows per rule would pin that to disk forever. ``cause_event_id`` is the
    pointer; look the envelope up if the full thing is ever wanted."""
    if cause is None:
        return {}
    return {
        "cause_event_id": cause.id,
        "cause_tag": cause.tag,
        "cause_target": cause.target,
        "actor": cause.ctx.actor,
    }


def _storm_allows(trigger: "Trigger", cap: int, cause: "FlowEvent") -> bool:
    """Fixed-window fire cap; records ONE suppression per window."""
    trigger_name = trigger.name or trigger.id or ""

    def _on_suppress() -> None:
        _suppressed(
            trigger, "storm",
            f"fires exceeded max_fires_per_minute={cap}; suppressing until the window resets",
            cause,
        )
        logger.warning("TAG trigger %s: storm guard tripped (cap %d/min)", trigger_name, cap)

    return _storm_guard.allows(trigger.id or "", cap, _on_suppress)


async def _confirmed(trigger: "Trigger") -> bool:
    """Law 5: when a confirm query is declared, the STORE decides.

    Conscious exception to the no-unscoped-get_all rule: this is a SYSTEM-level
    existence gate (fires run as the system, not a user request) and returns no
    row data to anyone — it only decides fire/skip. Scope-walking arrives with
    ctx.scope delivery authorization (phase 9)."""
    confirm = trigger.confirm or {}
    ctype = str(confirm.get("type") or "")
    if not ctype:
        return True
    from flow_sdk.fs_store.schema_registry import SchemaRegistry

    info = SchemaRegistry.get(ctype)
    entity_cls = getattr(info, "entity_cls", None) if info else None
    if entity_cls is None:
        logger.warning("TAG trigger %s: confirm type %r unknown — skipping fire",
                       trigger.name, ctype)
        return False
    rows = await entity_cls.get_all(dict(confirm.get("filter") or {}))
    return bool(rows)


async def _fire_tag_trigger(trigger_id: str, event: "FlowEvent") -> None:
    lock = _locks.setdefault(trigger_id, asyncio.Lock())
    async with lock:
        await _fire_tag_trigger_locked(trigger_id, event)


async def _fire_tag_trigger_locked(trigger_id: str, event: "FlowEvent") -> None:
    from flow_sdk.builtin.trigger import Trigger
    from flow_sdk.tags.envelope import target_of

    trigger = await Trigger.get_by_id(trigger_id)
    if trigger is None:
        return  # deleted between arm and fire — nothing to attribute a row to
    if not trigger.enabled:
        _suppressed(trigger, "disabled",
                    "rule was disabled between arming and this event", event)
        return

    # FIRE-ONCE — the durable "already happened here" record, kept on the row
    # rather than in a file beside whoever emits the event. Checked before the
    # storm guard because a spent trigger should not consume a fire budget, and
    # recorded rather than silently dropped: "the rule is armed, the event
    # matched, and nothing happened" is the single most confusing non-fire in
    # the design, which is exactly what Automations › Runs exists to explain.
    from flow_sdk.automations.lifecycle import may_run  # noqa: PLC0415

    if not await may_run(trigger):
        return  # ended (or just ended): its life is over, not a declined fire
    if trigger.awaits_reply:
        # A session waiting for a reply: every other message in the conversation passes silently.
        from flow_sdk.builtin import reply_callbacks  # noqa: PLC0415

        if not await reply_callbacks.is_reply(trigger, reply_callbacks.reply_of(event)):
            return

    if trigger.fire_once and trigger.counter >= 1:
        _suppressed(trigger, "already_fired",
                    f"rule is fire-once and already fired at {trigger.last_run}", event)
        return

    # SELF-LOOP BRAKE — mirrors the flow-subscription brake at
    # graph_workflow_manager/manager.py:372. Every `trigger.*` emission puts
    # `trigger:<id>` innermost in ctx.scope, and a tag fire PROPAGATES the
    # causing scope forward, so this kills A→A and A→B→A alike while leaving
    # cross-trigger chaining (A→B, no cycle) legal.
    #
    # Not optional once trigger.fired exists: `trigger.*` is a pattern a user
    # can save today, and without this the storm guard is the only thing
    # standing between them and a permanent 30-fires-per-minute loop — which is
    # containment, not correctness.
    if target_of("trigger", trigger_id) in event.ctx.scope:
        # Recorded, not merely logged: a self-loop drop is the most confusing
        # silent non-fire in the design — the rule looks armed, the event
        # matched, and nothing happened. That is exactly what Automations › Runs
        # exists to explain, so it gets a row like every other declined fire.
        _suppressed(trigger, "self_loop",
                    f"{event.tag} already carries this rule in its scope chain "
                    f"— firing again would be a cycle", event)
        return

    if not _storm_allows(trigger, trigger.max_fires_per_minute, event):
        return
    await _run_tag_fire(trigger, event, None, is_test=False)


class GateOutcome:
    """What asking a rule's gate about one event came to: the verdict, the state it was asked
    about, and the subject that built it. ``caught`` is the fire's go/no-go."""

    __slots__ = ("verdict", "state", "subject", "declined")

    def __init__(self, verdict: Any, state: Any, subject: Any, declined: str = "") -> None:
        self.verdict = verdict
        self.state = state
        self.subject = subject
        #: The subject refused before any question (an own message): the reason, else "".
        self.declined = declined

    @property
    def caught(self) -> bool:
        return self.verdict is not None and self.verdict.met

    @property
    def reason_code(self) -> str:
        return "decision_unavailable" if self.verdict is not None and self.verdict.unavailable else "decision_no"

    @property
    def caught_state(self) -> Optional[tuple[Any, Any]]:
        """The subject and the state it built, when the gate was asked about one; else None."""
        return (self.subject, self.state) if self.subject is not None and self.state is not None else None

    def row(self) -> dict[str, Any]:
        """The log keys a fire's rows carry: the decision (never the state) and the subject's id."""
        verdict = self.verdict
        if verdict is None:  # refused before any question
            decision = {"caught": False, "confidence": 0.0, "reason": self.declined, "answers": {}}
        else:
            decision = {
                "caught": verdict.met,
                "confidence": verdict.confidence,
                "reason": verdict.reason or verdict.detail,
                "answers": verdict.answers,
                "unavailable": verdict.unavailable,
                "endpoint": verdict.endpoint or None,
                "latency_ms": verdict.latency_ms,
            }
        caught = self.caught_state
        return {"decision": decision, "subject_id": caught[0].subject_id(caught[1]) if caught else None}


async def ask_gate(trigger: "Trigger", event: "FlowEvent") -> Optional[GateOutcome]:
    """Compatibility adapter: ask the same compiled decision prefix as a real fire."""
    if not getattr(trigger, "gate", None):
        return None
    from flow_sdk.automations.execution import AutomationMode, run_automation
    execution = await run_automation(trigger, mode=AutomationMode.PREVIEW, event=event)
    return execution.gate


def _declined(trigger: "Trigger", event: "FlowEvent", gate: GateOutcome, *,
              is_test: bool = False, run_id: Optional[str] = None, wizard=None) -> None:
    """A fire the gate said no to: one row, its reason code, the decision — never the state."""
    from flow_sdk.automations.fingerprint import spec_hash  # noqa: PLC0415

    trigger_id = trigger.id or ""
    name = trigger.name or trigger_id
    row = gate.row()
    _append_log(name, {
        **({"id": run_id} if run_id else {}),
        "is_test": is_test, "wizard": wizard,
        "hook_event": "tag_declined",
        "trigger": False,
        "reason": row["decision"]["reason"],
        "reason_code": gate.reason_code,
        "rule_name": name,
        "trigger_id": trigger_id,
        "trigger_type": str(trigger.trigger_type),
        "spec_hash": spec_hash(trigger),
        **_cause_keys(event),
        **row,
    })


def record_tag_start(trigger: "Trigger", event: "FlowEvent", prepared, *, is_test: bool) -> None:
    """Project the wizard's acceptance into the existing live run row."""
    from flow_sdk.automations.decision_subjects import for_target
    from flow_sdk.automations.fingerprint import spec_hash
    from flow_sdk.fs_store.operations.trigger_log import cap_cause_data

    gate = None
    if prepared.state is not None:
        subject = for_target(prepared.subject_target)
        gate = GateOutcome(prepared.verdict, prepared.state, subject)
    from flow_sdk.stream_inbox.message_tags import automation_assignment

    claim = automation_assignment.get()  # set while a message's queue runs this rule: what tag queued it
    message_tag = claim[3] if claim else ""
    _append_log(trigger.name or trigger.id or "", {
        "id": prepared.run_id, "hook_event": "tag_fire", "trigger": True,
        "reason": f"Message tagged {message_tag}" if message_tag else f"Tag {event.tag} on {event.target}",
        "message_tag": message_tag or None,
        "cause_data": cap_cause_data(event.data or None),
        "actions": [{"action_type": "then"}] if getattr(trigger, "then", None)
        else [{"action_type": str(a.action_type)} for a in trigger.actions],
        "rule_name": trigger.name, "trigger_id": trigger.id or "",
        "trigger_type": str(trigger.trigger_type), "event_id": prepared.event_id,
        "is_test": is_test, "spec_hash": spec_hash(trigger),
        **_cause_keys(event), **(gate.row() if gate else {}),
    })
    if gate is not None and gate.caught_state is not None:
        subject, state = gate.caught_state
        try:
            subject.on_fired(state, event)
        except Exception:
            logger.exception("Automation subject announcement failed")


async def _run_tag_fire(trigger: "Trigger", event: "FlowEvent", event_id: Optional[str],
                        *, is_test: bool, run_id: Optional[str] = None) -> dict[str, Any]:
    """Invoke the wizard and project its outcome onto the unchanged run history."""
    from flow_sdk.automations.execution import AutomationMode, run_automation
    from flow_sdk.automations.fingerprint import spec_hash
    execution = await run_automation(trigger, mode=AutomationMode.TEST if is_test else AutomationMode.REAL,
                                      event=event, event_id=event_id, run_id=run_id)
    gate = execution.gate
    error = execution.error
    reason_code = execution.reason_code
    if not execution.accepted:
        gate_declined = any(getattr(answer, "reason_code", "") in {"decision_no", "decision_unavailable"}
                            for answer in execution.result.steps.values())
        if gate is not None and gate_declined:
            _declined(trigger, event, gate, is_test=is_test, run_id=execution.run_id,
                      wizard=execution.wizard)
        elif reason_code == "confirm_failed":
            _suppressed(trigger, "confirm_failed", execution.result.detail, event,
                        run_id=execution.run_id, wizard=execution.wizard)
        elif error or reason_code:
            # No accepted start exists: keep one terminal row for this attempted invocation.
            _append_log(trigger.name or trigger.id or "", {
                "id": execution.run_id, "hook_event": "tag_failed", "trigger": False,
                "rule_name": trigger.name, "trigger_id": trigger.id or "",
                "trigger_type": str(trigger.trigger_type), "event_id": execution.event_id,
                "is_test": is_test, "spec_hash": spec_hash(trigger),
                "error": error, "reason": execution.result.detail,
                "reason_code": reason_code,
                "duration_ms": execution.duration_ms, "wizard": execution.wizard, **_cause_keys(event),
            })
    else:
        _append_log(trigger.name or trigger.id or "", {
            "hook_event": "tag_fire_done", "trigger": True,
            "reason": "Failed" if error else "Done",
            "rule_name": trigger.name, "trigger_id": trigger.id or "",
            "trigger_type": str(trigger.trigger_type), "event_id": execution.event_id,
            "is_test": is_test, "spec_hash": spec_hash(trigger),
            "agentic_process_id": execution.process_id, "error": error,
            "duration_ms": execution.duration_ms, "wizard": execution.wizard,
            **_cause_keys(event), **(gate.row() if gate else {}),
        })
        if not is_test and not error:
            from flow_sdk.app.automation_message import report_run
            try:
                await report_run(trigger, execution)
            except Exception:  # a message never undoes the run's own answer
                logger.exception("could not post what %s answered", trigger.id)
    return {"event_id": execution.event_id, "agentic_process_id": execution.process_id,
            "error": error, "duration_ms": execution.duration_ms,
            "accepted": execution.accepted, "reason_code": reason_code}


async def run_tag_test(trigger: "Trigger", event: "FlowEvent", event_id: Optional[str], *,
                       run_id: Optional[str] = None) -> None:
    """*Run once now* for a TAG rule: the real fire path with every guard off.

    A test runs even when the rule is switched off and never spends what a real
    fire spends — no counter bump (so ``fire_once`` stays unspent), no storm
    budget, no confirm query. It takes the same per-trigger lock, so it cannot
    interleave with a real fire's counter write. The caller emits the
    ``trigger.fired`` envelope and passes its id; ``automations.run_once`` runs
    this as a background task.
    """
    async with _locks.setdefault(trigger.id or "", asyncio.Lock()):
        await _run_tag_fire(trigger, event, event_id, is_test=True, run_id=run_id)


def _append_log(trigger_name: str, entry: dict[str, Any]) -> None:
    try:
        from flow_sdk.fs_store.operations.trigger_log import append_entry

        append_entry(trigger_name, entry)
    except Exception:
        logger.debug("TAG trigger log append failed", exc_info=True)
