"""The Automations screen's shapes (docs/automations.md).

Every value the Automations actions on ``Trigger`` return is one of these — the
screen, the CLI and an agent read the same fields. A ``Trigger`` row is the
entity; these are its person-facing readings.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal, Optional

from pydantic import ConfigDict, Field, field_validator

from flow_sdk.schema.data_spec.compute_op_spec import OpSubkind
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.schema.data_spec.trigger_spec import ThenSpec

#: The shipped blocks a rule's ready-made steps name.
MARK_READ_OP = "mark-message-read"
ARCHIVE_OP = "archive-conversation"
#: The shipped block behind the Daily usage summary.
USAGE_SUMMARY_OP = "usage-summary"
FIND_PULL_REQUESTS_OP = "find-pull-requests"
#: Every ready-made step: the block it names → its kind and its words (`READY_STEPS` in `trigger.ts`).
READY_STEPS = {MARK_READ_OP: ("mark_read", "Mark as read"), ARCHIVE_OP: ("archive", "Archive"),
               FIND_PULL_REQUESTS_OP: ("find_pull_requests", "Find the pull request")}
#: A ready-made step that answers a text → the name the prompts after it use it by, as ``{{NAME}}``. A run it
#: finds nothing for ends there.
READY_ANSWERS = {FIND_PULL_REQUESTS_OP: "PULL_REQUESTS"}

#: Plain-word kinds — what the screen says instead of hook / fsop / tag.
AutomationKind = Literal["schedule", "event", "file", "agent_hook"]
#: Where a rule sits in the list: this project, mine (everywhere), or Flowpad's own.
AutomationGroup = Literal["project", "mine", "builtin"]
#: Where a rule runs: this computer, a cloud machine (its own clock), or the Flowpad cloud (the hub's clock).
PlaceKind = Literal["local", "cloud_machine", "hub"]
#: Which store holds the row: this instance, or the hub (act on it through the hub).
AutomationSource = Literal["local", "hub"]
#: One run's state. ``launched`` = an agent was started and its end is not known yet.
RunStatus = Literal["running", "launched", "succeeded", "failed", "skipped"]


class AutomationRef(DataSpec):
    """The automation a ``then`` runs for -- the run's input, so a step can answer for its rule
    (``input_from: "$input"``) without knowing the rule's name."""

    spec_kind: ClassVar[str] = "automation.ref"

    trigger_id: str
    name: str = ""
    #: The run it is asked for, when there is one: a message about it leads there.
    run_id: Optional[str] = None


#: Where the run a message reports stands — the Status chip of the message's card.
AutomationResultStatus = Literal["done", "expired", "cancelled", "needs_review", "failed", "missed"]
AutomationActionKind = Literal["wait_reply", "continue_session", "run_agent", "run_script", "start_workflow",
                               "tag_messages", "report_usage", "run_setup", "notify", "mark_read", "archive",
                               "find_pull_requests", "builtin_step"]
#: What an automation does, in the two words its messages start with, for a notice that is only text. A screen
#: says them in the person's language (``useActionWords``, ``automation-words.ts``).
ACTION_WORDS: dict[AutomationActionKind, str] = {
    "wait_reply": "Wait for reply",
    "continue_session": "Continue session",
    "run_agent": "Run agent",
    "run_script": "Run script",
    "start_workflow": "Start workflow",
    "tag_messages": "Tag messages",
    "report_usage": "Report usage",
    "run_setup": "Run setup",
    "notify": "Notify",
    "mark_read": "Mark as read",
    "archive": "Archive",
    "find_pull_requests": "Find pull request",
    "builtin_step": "Built-in step",
}


class AutomationMark(DataSpec):
    """What a message an automation wrote says before it is opened (``FlowMessage.automation``): which automation,
    what it does, how it ended and why the person got it. Every surface starts such a message with it."""

    spec_kind: ClassVar[str] = "automation.mark"

    trigger_id: str
    name: str = ""
    #: None when the automation is gone, or does nothing yet.
    action: Optional[AutomationActionKind] = None
    status: Optional[AutomationResultStatus] = None
    #: One sentence: "This automation runs every day at 9:00 AM."
    why: str = ""
    run_id: Optional[str] = None

    @property
    def line(self) -> str:
        """The same, where only text fits: "Automations · Wait for reply: Dana Levi · Leftovers study"."""
        does = f"Automations · {ACTION_WORDS[self.action]}" if self.action else "Automations"
        return f"{does}: {self.name}" if self.name else does


class AutomationResultDetail(DataSpec):
    """One row under Details: a short label and its text."""

    spec_kind: ClassVar[str] = "automation.result.detail"

    label: str
    value: str


class AutomationResultAction(DataSpec):
    """A button on the card: its label and the backend route it POSTs (a path, never a URL)."""

    spec_kind: ClassVar[str] = "automation.result.action"

    label: str
    path: str


class AutomationResult(DataSpec):
    """What an automation's message says, as a card: Status, a one-line Summary, Details folded
    (the message's ``card.value.json``, drawn by the ``automation.result`` viewer; its text is the summary)."""

    spec_kind: ClassVar[str] = "automation.result"

    status: AutomationResultStatus
    summary: str
    details: list[AutomationResultDetail] = Field(default_factory=list)
    #: The session it called back (``agentic_process-<id>``): one click away from the card.
    session: Optional[str] = None
    #: What the person can do from the card (Run now on a missed run).
    actions: list[AutomationResultAction] = Field(default_factory=list)

    @classmethod
    def of(cls, status: AutomationResultStatus, summary: str, details: Optional[dict[str, Any]] = None,
           session: Optional[str] = None) -> "AutomationResult":
        """From ``{label: text}``; a row with no text is left out."""
        rows = [AutomationResultDetail(label=k, value=str(v)) for k, v in (details or {}).items() if v not in (None, "")]
        return cls(status=status, summary=summary, details=rows, session=session)


class RunOnceStarted(DataSpec):
    """What *Run once now* answers: the run began (or finished, for a quick rule).

    ``run_id`` is the run's handle: ``Trigger.run(run_id)`` answers it while it is still running and
    after. ``event_id`` is the ``trigger.fired`` envelope the run's history row carries."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.run_once"

    trigger_id: str
    #: None for a rule that ran to its end inside the call (a hook rule): ``detail`` is its answer.
    run_id: Optional[str] = None
    event_id: Optional[str] = None
    #: True when the work continues in the background (most rules).
    background: bool = True
    error: Optional[str] = None
    detail: dict[str, Any] = Field(default_factory=dict)


# ── The sentence ──────────────────────────────────────────────────────────────
#
# Structured, so each surface renders it in its own language; ``text`` is the
# English rendering for the CLI and agents. The UI never parses ``text``.


class ScheduleWhen(DataSpec):
    """A schedule read back the way a person chose it."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.when.schedule"

    #: daily | weekdays | weekly | monthly | every | once | cron
    preset: str
    expr: str
    sched_type: str = "cron"
    #: ``HH:MM`` for the time-of-day presets.
    time: Optional[str] = None
    #: 0=Sunday … 6=Saturday, for ``weekly``.
    weekday: Optional[int] = None
    month_day: Optional[int] = None
    #: Seconds, for ``every``.
    interval_seconds: Optional[int] = None
    timezone: Optional[str] = None


class EventWhen(DataSpec):
    """A bus subscription, named the way the event catalog names it."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.when.event"

    pattern: str
    #: The catalog title ("App ready") when the pattern names one event; else empty.
    title: str = ""
    description: str = ""
    target: Optional[str] = None
    #: A message rule's tags: it runs when a message is given any of them (or a tag under one).
    message_tags: list[str] = []
    #: A message rule's condition, as the person typed it; "" = none.
    condition: str = ""
    #: The channels it listens on, ``data_source:<id>`` each; empty = any.
    channels: list[str] = []


class FileWhen(DataSpec):
    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.when.file"

    path: str
    glob: Optional[str] = None
    recursive: bool = False
    #: The path is a folder (browse it) rather than one file (open it).
    is_folder: bool = False


class HookWhen(DataSpec):
    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.when.hook"

    events: list[str] = Field(default_factory=list)


class WhenPart(DataSpec):
    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.when"

    kind: AutomationKind
    text: str
    schedule: Optional[ScheduleWhen] = None
    event: Optional[EventWhen] = None
    file: Optional[FileWhen] = None
    hook: Optional[HookWhen] = None


#: What a step does, in plain words.
ThenKind = Literal["run_agent", "run_process", "run_script", "open_wizard", "builtin_step", "notify", "workflow",
                   "mark_read", "archive", "find_pull_requests", "nothing"]


class ThenPart(DataSpec):
    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.then"

    kind: ThenKind
    text: str
    #: The thing acted on, as a TypeId (``wizard-<uuid>``) when there is one.
    target: Optional[str] = None
    #: Its name, resolved for display ("LLM setup", "Chief of Staff").
    target_name: Optional[str] = None
    prompt: Optional[str] = None
    #: The form's "Run a skill": the skill the shipped prompt worker is told to use. ``prompt`` is then only
    #: what the person told it.
    skill: Optional[str] = None
    #: What a built-in step does, in words (the callback's registered meaning).
    detail: Optional[str] = None
    #: Step that cannot run as configured (a callback nobody registered, a missing script).
    problem: Optional[str] = None


# ── Runs ──────────────────────────────────────────────────────────────────────


class AutomationRun(DataSpec):
    """One fire of one automation — a history row (or a start+done pair) read as a run."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.run"

    #: The log row id (the start row's, for an event fire).
    id: str
    trigger_id: Optional[str] = None
    automation_name: str = ""
    kind: Optional[AutomationKind] = None
    ts: str
    status: RunStatus
    is_test: bool = False
    #: Why it ran, in words: "Scheduled", "A file changed: docs/a.md", "App ready".
    why: str = ""
    #: For a skip: storm | confirm_failed | disabled | self_loop | already_fired |
    #: decision_no | decision_unavailable.
    reason_code: Optional[str] = None
    error: Optional[str] = None
    #: The data source driver that failed it, when the error is a data source's own.
    data_driver: Optional[str] = None
    duration_ms: Optional[int] = None
    agentic_process_id: Optional[str] = None
    #: What the agent run says about itself, when there is one.
    process_status: Optional[str] = None
    event_id: Optional[str] = None
    cause_event_id: Optional[str] = None
    cause_tag: Optional[str] = None
    cause_target: Optional[str] = None
    cause_data: Any = None
    changed_path: Optional[str] = None
    changes_total: Optional[int] = None
    actions: list[str] = Field(default_factory=list)
    spec_hash: Optional[str] = None
    #: What the rule's ``if`` decided: met, confidence, reason, answers, endpoint, latency.
    decision: Optional[dict[str, Any]] = None
    #: The id of what it decided about — the state is rebuilt from it, never stored.
    subject_id: Optional[str] = None
    #: How the ``then`` wizard went (``WizardResult.outline``): its verdict and, per step, the exit
    #: code, a short detail and the session it started. Never a step's output.
    wizard: Optional[dict[str, Any]] = None


class RunMark(DataSpec):
    """One execution mark on the list row: enough to draw it and open its session."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.run_mark"

    id: str
    ts: str
    status: RunStatus
    agentic_process_id: Optional[str] = None


# ── The list ──────────────────────────────────────────────────────────────────


class AutomationPlace(DataSpec):
    """Where an automation runs, in words the screen shows next to it."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.place"

    kind: PlaceKind
    #: "This computer", "Cloud · <machine>" or "Flowpad cloud".
    label: str
    #: The Deployment it is pinned to (``runs_on``), when it is, and that machine's name.
    deployment_id: Optional[str] = None
    deployment_name: Optional[str] = None
    #: Pinned to no machine: every machine that has the rule arms it.
    every_machine: bool = False


LOCAL_PLACE = AutomationPlace(kind="local", label="This computer")


class AutomationSummary(DataSpec):
    """One row of the Automations list: what it is, what it does, how it is doing."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.summary"

    id: str
    name: str
    description: str = ""
    kind: AutomationKind
    group: AutomationGroup
    project_id: Optional[str] = None
    enabled: bool = True
    when: WhenPart
    then: list[ThenPart] = Field(default_factory=list)
    #: The newest run, or None when it never ran.
    last_run: Optional[AutomationRun] = None
    #: Failures among the last five real runs.
    recent_failures: int = 0
    recent_runs: int = 0
    #: The last five real runs, newest first — the row's execution marks.
    last_runs: list[RunMark] = Field(default_factory=list)
    #: While its last run is a failed one: when it last ended well, among the rows read.
    last_ok: Optional[str] = None
    #: Fires the gate declined (``decision_no``), among the rows read.
    passed_over: int = 0
    next_run: Optional[str] = None
    fires: int = 0
    #: A test run or a successful real run exercised the rule as it is now.
    tested: bool = False
    #: Read-only here: Flowpad's own, or defined in a file another tool owns.
    read_only: bool = False
    #: A person may turn it on or off here -- read-only rules too, when Flowpad ships them off.
    switchable: bool = True
    #: The message classifier: the automation that gives each arriving message its tag.
    classifier: bool = False
    #: The rule is a file asset; edits write its trigger.json.
    asset_ref: Optional[str] = None
    place: AutomationPlace = LOCAL_PLACE
    #: The agent it runs: the ``run_agent`` target, else the agent the rule belongs to.
    agent_type_id: Optional[str] = None
    #: What the rule belongs to (an agent's own schedule: that agent), when anything.
    parent_type_id: Optional[str] = None
    #: That parent's name — the header the list groups its rules under.
    parent_name: Optional[str] = None
    source: AutomationSource = "local"
    #: Where it stands in its own life (automations/lifecycle.py): active · off · done · expired · cancelled.
    status: str = "active"
    #: Its run limit and what is left of it; None = no limit.
    max_runs: Optional[int] = None
    runs_left: Optional[int] = None
    #: When it ends by itself, and when / why it ended.
    until: Optional[str] = None
    ended_at: Optional[str] = None
    ended_reason: Optional[str] = None


# ── A run on the calendar ─────────────────────────────────────────────────────

#: ``off``: when a rule that is switched off would run.
OccurrenceStatus = Literal["upcoming", "running", "done", "failed", "off"]


class AutomationOccurrence(DataSpec):
    """One run of a schedule as a calendar row: a fire at its time, or — for a schedule that fires several
    times a day — the whole day as one row (``all_day``, ``runs`` of them so far)."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.occurrence"

    #: ``<trigger id>_<epoch seconds>``, or ``<trigger id>_<YYYY-MM-DD>`` for a day's row: the row's address.
    id: str
    trigger_id: str
    name: str = ""
    #: ISO-8601. An all-day row: that date at UTC midnight, read in UTC (as a calendar entry's is).
    start: str
    all_day: bool = False
    when: Optional[ScheduleWhen] = None
    status: OccurrenceStatus = "upcoming"
    #: How many times it ran: 1 for a past fire, the day's count for an all-day row.
    runs: int = 0
    #: The run this row stands for (an all-day row: the day's latest, or its latest failed one), and its session.
    run_id: Optional[str] = None
    agentic_process_id: Optional[str] = None
    #: What went wrong, for a row that failed: that run's own words, cut short.
    error: Optional[str] = None
    #: A one-time callback a session set for itself: that session, and its name.
    session_type_id: Optional[str] = None
    session_name: Optional[str] = None
    #: A person's reminder, not an automation: what it reminds of (a TypeId).
    reminds: Optional[str] = None


# ── Check (a dry run) ─────────────────────────────────────────────────────────


class CheckFinding(DataSpec):
    """One thing Check found: what it looked at, whether it is fine, in words."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.check.finding"

    #: when | event | if | decider | then | state
    area: str
    ok: bool
    message: str


class AutomationCheck(DataSpec):
    """What *Check* answers — "would this run, and what would it do" — with no side effects."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.check"

    #: Every finding is fine (an event given matched, nothing blocks, every step can run).
    ok: bool
    #: For an event automation checked against an event: would that event start it.
    would_fire: Optional[bool] = None
    findings: list[CheckFinding] = Field(default_factory=list)
    when: Optional[WhenPart] = None
    then: list[ThenPart] = Field(default_factory=list)
    #: ISO times, for a schedule.
    next_runs: list[str] = Field(default_factory=list)


class AutomationForm(DataSpec):
    """The message automation page's form, or the part of it a chat proposes: a field not given is not touched.
    On/off is not a field of the form."""

    spec_kind: ClassVar[str] = "automation.form"

    name: Optional[str] = None
    message_tags: Optional[list[str]] = None
    #: The sentence of the ``if``; "" takes the condition away.
    condition: Optional[str] = None
    #: ``data_source:<id>`` each; empty = any channel.
    channels: Optional[list[str]] = None
    then: Optional[ThenSpec] = None
    report_to: Optional[Literal["conversation", "automations"]] = None

    @field_validator("then")
    @classmethod
    def _steps_the_form_shows(cls, then: Optional[ThenSpec]) -> Optional[ThenSpec]:
        if then is None:
            return then
        if then.ref:
            raise ValueError("the form has no step for a wizard by name")
        for step in then.steps:
            op = then.ops.get(step.ref)
            if step.ref not in READY_STEPS and (op is None or op.subkind not in (OpSubkind.AGENT, OpSubkind.CLI)):
                raise ValueError(f"the form has no step for {step.ref!r}")
        return then


# ── The event bus, for experts ────────────────────────────────────────────────


class BusListener(DataSpec):
    """An automation listening for an event type, and what it does."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.bus.listener"

    id: str
    name: str
    pattern: str
    enabled: bool
    group: AutomationGroup
    #: False for a copy from another install — listed, never armed.
    active: bool = True
    then: list[ThenPart] = Field(default_factory=list)


class BusEventType(DataSpec):
    """One event type: what it is called, how often it happened, who listens."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.bus.event_type"

    name: str
    title: str = ""
    description: str = ""
    #: A family root ("task") rather than an event ("task.assigned").
    family: bool = False
    #: A listener's pattern no event has matched yet ("drill.*").
    pattern_only: bool = False
    #: Times seen since the app started, and when last.
    count: int = 0
    last_ts: Optional[str] = None
    last_target: Optional[str] = None
    #: Reaches the app's live stream (the forwarded families).
    forwarded: bool = False
    listeners: list[BusListener] = Field(default_factory=list)


class BusMap(DataSpec):
    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "automation.bus.map"

    event_types: list[BusEventType] = Field(default_factory=list)
    #: The tag patterns forwarded to the app (what the live stream can show).
    forwarded_patterns: list[str] = Field(default_factory=list)
