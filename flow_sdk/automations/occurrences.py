"""Automation runs as calendar rows: what ran, and what will run, in a window of days.

A schedule that fires at most once a day is one row per fire, at its time. One that fires several
times on a day is ONE all-day row for that day — a calendar of every ten minutes is no calendar.
What is still to come is asked of the schedule itself (``next_fire_times``, the trigger the real job
is armed with); what happened is read from the run log. Days are this machine's local days: the
person reading the calendar sits at it.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional

from flow_sdk.automations import lifecycle
from flow_sdk.schema.data_spec.automation_spec import AutomationOccurrence, AutomationRun

#: Rows read from each rule's log: the past window of a rule that runs all day long.
ROWS_PER_RULE = 500
#: A failed run's reason on a calendar row — the list is polled, and the run itself keeps the whole text.
ERROR_MAX_CHARS = 300
#: The most single fires one rule gives a window (a daily rule over the whole window fits well inside).
MAX_FIRES = 200


def _local_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min).astimezone()


def _days(start: datetime, end: datetime) -> list[date]:
    first, last = start.astimezone().date(), end.astimezone().date()
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def _all_day(day: date) -> str:
    """An all-day row's start: the date at UTC midnight, as a calendar entry writes one."""
    return datetime.combine(day, time.min, tzinfo=timezone.utc).isoformat()


def _session_of(trigger: Any) -> Optional[str]:
    """The session a one-time callback calls back into (``flow process schedule``), if this is one."""
    from flow_sdk.schema.data_spec.trigger_action import ActionType  # noqa: PLC0415

    for action in getattr(trigger, "actions", None) or []:
        if action.action_type == ActionType.PROMPT_PROCESS and action.target_type_id:
            return str(action.target_type_id)
    return None


def _next(trigger: Any, count: int, after: datetime) -> list[datetime]:
    """The rule's next ``count`` fires after ``after``, within its own end; none for a schedule that cannot be read."""
    from flow_sdk.automations.schedule import next_fire_times  # noqa: PLC0415

    try:
        times = next_fire_times(trigger.expr or "", trigger.sched_trigger_type, trigger.timezone, count, after)
    except (ValueError, KeyError, TypeError):
        return []
    until = getattr(trigger, "expires_at", None)
    return [t for t in times if until is None or t <= until]


def _fires(trigger: Any, start: datetime, end: datetime) -> list[datetime]:
    """The times the rule's schedule fires in ``[start, end)``."""
    limit = lifecycle.runs_left(trigger)
    return [t for t in _next(trigger, MAX_FIRES if limit is None else min(limit, MAX_FIRES), start) if t < end]


def many_a_day(trigger: Any, now: datetime) -> bool:
    """Whether the schedule fires more than once on some day: its first fires come under a day apart."""
    first = _next(trigger, 2, now)
    # By the gap, not the dates: two fires either side of midnight are still a rule that runs all day long.
    return len(first) == 2 and first[1] - first[0] < timedelta(days=1)


def upcoming(trigger: Any, start: datetime, end: datetime, *, dense: bool) -> dict[str, datetime | date]:
    """What is still to run in the window: each fire by its time, or — ``dense`` — the days it fires on."""
    if not dense:
        return {t.isoformat(): t for t in _fires(trigger, start, end)}
    days: dict[str, datetime | date] = {}
    for day in _days(start, end):
        opens = max(_local_midnight(day), start)
        closes = min(_local_midnight(day + timedelta(days=1)), end)
        if opens < closes and _fires_between(trigger, opens, closes):
            days[day.isoformat()] = day
    return days


def _fires_between(trigger: Any, opens: datetime, closes: datetime) -> bool:
    nxt = _next(trigger, 1, opens)
    return bool(nxt) and nxt[0] < closes


def _day_status(held: Optional[AutomationOccurrence], otherwise: str) -> str:
    """A day's row: failed once any of its runs failed, else as its latest run (or what is to come) says."""
    return "failed" if held is not None and held.status == "failed" else otherwise


def _ran(run: AutomationRun) -> str:
    return "failed" if run.status == "failed" else "running" if run.status == "running" else "done"


def _why_failed(run: AutomationRun) -> Optional[str]:
    """A failed run's own reason, cut to what a calendar row carries (the run itself keeps all of it)."""
    if run.status != "failed" or not run.error:
        return None
    return run.error if len(run.error) <= ERROR_MAX_CHARS else run.error[:ERROR_MAX_CHARS] + "…"


async def occurrences(start: datetime, end: datetime, *, now: Optional[datetime] = None) -> list[AutomationOccurrence]:
    """Every run of the person's schedules in ``[start, end)``, in time order: their own, and the ones built into
    Flowpad that they can switch."""
    from flow_sdk.automations.describe import _Names, kind_of  # noqa: PLC0415
    from flow_sdk.automations.runs import RowIndex, fold  # noqa: PLC0415
    from flow_sdk.automations.schedule import read_schedule  # noqa: PLC0415
    from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415
    from flow_sdk.builtin.trigger_arming import is_foreign_copy  # noqa: PLC0415
    from flow_sdk.fs_store.operations.trigger_log import discover  # noqa: PLC0415
    from flow_sdk.utils.serialization import iso_to_utc  # noqa: PLC0415

    now = now or datetime.now(timezone.utc)
    rules = [t for t in await Trigger.every()
             if kind_of(t) == "schedule" and t.switchable and not is_foreign_copy(t.asset_ref)]
    rows = RowIndex(discover(None, limit=ROWS_PER_RULE * max(1, len(rules)), per_rule=ROWS_PER_RULE)) if rules else None
    names = _Names()
    out: list[AutomationOccurrence] = []
    for rule in rules:
        session = _session_of(rule)
        dense = many_a_day(rule, now)
        common = dict(
            trigger_id=str(rule.id), name=rule.name or "", all_day=dense,
            when=read_schedule(rule.expr or "", rule.sched_trigger_type, rule.timezone),
            session_type_id=session, session_name=await names.name(session) if session else None,
            reminds=rule.reminds,
        )
        found: dict[str, AutomationOccurrence] = {}
        # What happened: the log, a run a row — or, for a rule that runs all day long, a day a row.
        runs = [r for r in fold(rows.rows_for(str(rule.id), rule.name)) if not r.is_test and r.status != "skipped"]
        for run in reversed(runs):  # oldest first, so a day's row ends as its latest run left it
            at = iso_to_utc(run.ts)
            if at is None or not start <= at < min(end, now):
                continue
            if dense:
                day = at.astimezone().date()
                held = found.get(day.isoformat())
                # A day that failed stands for its latest FAILED run: the reason and the run it opens are one.
                shown = held if held is not None and held.status == "failed" and run.status != "failed" else None
                found[day.isoformat()] = AutomationOccurrence(
                    id=f"{rule.id}_{day.isoformat()}", start=_all_day(day),
                    status=_day_status(held, _ran(run)), runs=(held.runs if held else 0) + 1,
                    run_id=shown.run_id if shown else run.id,
                    agentic_process_id=shown.agentic_process_id if shown else run.agentic_process_id,
                    error=shown.error if shown else _why_failed(run), **common,
                )
            else:
                found[run.ts] = AutomationOccurrence(
                    id=f"{rule.id}_{int(at.timestamp())}", start=at.isoformat(), status=_ran(run), run_id=run.id,
                    runs=1, agentic_process_id=run.agentic_process_id, error=_why_failed(run), **common,
                )
        # What is still to come — or, for a rule switched off, when it would run. A day that already has runs
        # stays one row: still open while the rule is on, as its runs left it once it is off.
        state = lifecycle.status(rule)
        if state in ("active", "off") and now < end:
            to_come = "upcoming" if state == "active" else "off"
            for key, at in upcoming(rule, max(start, now), end, dense=dense).items():
                if isinstance(at, datetime):
                    found[key] = AutomationOccurrence(
                        id=f"{rule.id}_{int(at.timestamp())}", start=at.isoformat(), status=to_come, **common)
                elif (held := found.get(key)) is None:
                    found[key] = AutomationOccurrence(id=f"{rule.id}_{key}", start=_all_day(at), status=to_come, **common)
                elif state == "active":
                    found[key] = held.model_copy(update={"status": _day_status(held, "upcoming")})
        out.extend(found.values())
    out.sort(key=lambda o: (o.start, o.name.casefold(), o.id))
    return out
