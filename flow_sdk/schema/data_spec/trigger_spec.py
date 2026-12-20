"""``TriggerSpec`` — what makes something run, as one shape.

A trigger is currently FIVE shapes: the ``Trigger`` entity (flat, ~30 fields,
four variants); ``WizardTriggerSpec`` (a three-field TAG subset a wizard
declares inline); ``TriggerAction`` (a bare ``BaseModel``); the
``list[dict[str, Any]]`` the two seed paths build; and the hand-written TS
mirror, which had no ``tag`` variant at all until someone went looking. Five
spellings of one concept, one of them untyped — which is how the TS mirror
could silently omit a whole variant.

This is that concept, once.

**Variants are "exactly one of", not a type tag plus thirty optionals.** The
entity encodes its four kinds as a ``trigger_type`` enum next to four disjoint
field blocks, so every field must be optional (it is absent for the other three
kinds) and nothing stops a schedule trigger from carrying ``tag_pattern``.
``WizardStepSpec`` already answered this for actions and the reasoning ports
unchanged: the authoring form has no union, and ``extra="forbid"`` makes a
discriminated dict hostile to the field-by-field projection a foreign document
requires. So the kind is a PRESENT BLOCK, and ``kind`` is derived from which
one it is rather than stored beside it — a stored tag is a second source of
truth that can disagree with the fields.

**Runtime state is deliberately absent.** ``counter``, ``last_run``,
``next_run``, ``last_triggered``, ``last_seen_mtime``/``last_seen_size`` belong
to the ROW, never to this document. The reason is not tidiness: ``fire_once``
reads ``counter >= 1`` as "already fired", so a counter that travelled in a
git-committed document would land on a fresh machine already spent, and the
wizard it guards would never run there — silently, once, and only on other
people's machines.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal, Optional, Union

from pydantic import ConfigDict, Field, model_validator

from flow_sdk.schema.data_spec._types import NonBlank
from flow_sdk.schema.data_spec.compute_op_spec import ComputeOpSpec, DecisionOp
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.schema.data_spec.wizard_spec import WizardStepSpec


class RunAgentActionSpec(DataSpec):
    """Run an Agent headlessly with one prompt.

    The agent's own launch bundle (worker, model, system prompt, MCP) applies —
    this names WHO and WHAT TO ASK, never how. ``agent`` empty means "my parent":
    the trigger nested at ``agent/<name>/agentic-assets/trigger/<t>/`` runs the
    agent it lives in, exactly as ``run_wizard: ""`` does for a wizard.
    """

    spec_kind: ClassVar[str] = "trigger.run_agent"
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: The agent to run, by TypeId (``agent-<uuid>``). Empty = the parent agent.
    agent: str = ""
    prompt: NonBlank


class TriggerActionSpec(DataSpec):
    """One thing to do when the trigger fires.

    Replaces the bare ``TriggerAction(BaseModel)``: an action travels — into a
    seed dict, onto a row, over the wire to the Automations screen — and every value
    that travels is a ``DataSpec``.

    **Launching a wizard is a NAMED action, not a callback with a magic string.**
    Today it is ``action_type=CALLBACK`` + ``callback_name="builtin_run_wizard"``,
    and — worse — *which* wizard is not on the action at all: it rides
    ``trigger.path``, a generic field a HOOK trigger uses for its ``record.json``
    and which is ``Sharing.PRIVATE``, so a shared trigger loses its target
    entirely. Three consequences, all of which this fixes: nothing can validate
    the target is a wizard, nothing can find the triggers that launch a given
    wizard without string-matching a Python function name, and the Automations screen
    cannot say what a trigger DOES beyond "callback".
    """

    spec_kind: ClassVar[str] = "trigger.action"
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: EXACTLY ONE. The field that is PRESENT is the action — presence, not
    #: truthiness, because an empty value is meaningful: `run_wizard: ""` in a
    #: trigger nested inside a wizard means "my parent", which is the case an
    #: author can actually write (they do not have the uuid yet). `None` is the
    #: only way to say "not this verb".
    #: The wizard to run, by TypeId (``wizard-<uuid>``) — an identity, not a
    #: path, so moving the folder does not orphan the trigger.
    run_wizard: Optional[str] = None
    #: A script on disk, or a filename inside the trigger record's data folder.
    run_script: Optional[str] = None
    #: A name registered with ``@trigger_callbacks.register`` — the escape
    #: hatch for the handful of BUILT-IN behaviours that are genuinely code
    #: (the transcript streamer, the heartbeat), never for things a document
    #: should be able to say directly.
    callback: Optional[str] = None
    #: A TypeId to notify.
    notify_entity: Optional[str] = None
    #: An agent to run with a prompt — the scheduled-agent-run verb.
    run_agent: Optional[RunAgentActionSpec] = None

    VERBS: ClassVar[tuple[str, ...]] = ("run_wizard", "run_script", "callback", "notify_entity", "run_agent")

    @model_validator(mode="after")
    def _exactly_one_verb(self) -> "TriggerActionSpec":
        chosen = [name for name in self.VERBS if getattr(self, name) is not None]
        if len(chosen) != 1:
            raise ValueError(
                "trigger action: exactly one of "
                + " / ".join(f"`{v}`" for v in self.VERBS)
                + " is required, got "
                + (", ".join(chosen) if chosen else "neither")
            )
        return self

    @property
    def verb(self) -> str:
        return next(name for name in self.VERBS if getattr(self, name) is not None)


class ThenSpec(DataSpec):
    """What a rule does: a WIZARD. Written one of four ways — EXACTLY ONE is present.

    * ``ref`` — a wizard by name.
    * ``steps`` (+ ``ops``) — the sequence inline, its own ops beside it, keyed by the name a
      step's ``ref`` uses.
    * ``run_agent`` — sugar: one agent step, handed the fire's state as its input.
    * ``run_script`` — sugar: one shell step.

    The sugars are what a person's screen writes; the other two are what an author who wants
    a sequence writes. All four run through the one wizard runner (``automations/then.py``).
    """

    spec_kind: ClassVar[str] = "trigger.then"

    ref: str = ""
    steps: list[WizardStepSpec] = []
    ops: dict[str, ComputeOpSpec] = {}
    run_agent: Optional[RunAgentActionSpec] = None
    run_script: Optional[str] = None

    @model_validator(mode="after")
    def _exactly_one_form(self) -> "ThenSpec":
        forms = [name for name, present in (
            ("ref", bool(self.ref)), ("steps", bool(self.steps)),
            ("run_agent", self.run_agent is not None), ("run_script", self.run_script is not None),
        ) if present]
        if len(forms) != 1:
            raise ValueError("then: exactly one of `ref` / `steps` / `run_agent` / `run_script`, got "
                             + (", ".join(forms) if forms else "none"))
        if self.ops and not self.steps:
            raise ValueError("then: `ops` go with `steps`")
        return self


class TagTriggerSpec(DataSpec):
    """A subscription to the event bus. The kind a wizard declares."""

    spec_kind: ClassVar[str] = "trigger.tag"
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: Segment-glob pattern, e.g. ``app.ready`` or ``graph_workflow.*``.
    #: Bare ``*`` is rejected by ``tag_pattern_problem`` at reconcile.
    on: NonBlank
    #: Only fire for events ABOUT this target, colon form (``usage_report:*``).
    target: str = ""
    #: Colon-form targets the event's ``ctx.scope`` must intersect.
    scope: list[str] = []
    #: NOTE what is NOT here: `fire_once`, the storm cap and `confirm` were all
    #: "(TAG only)" on the entity, and all three are read only in
    #: `tag_triggers.py` — but nothing about them is about the BUS. A watch on a
    #: noisy path wants a storm cap more than a tag does; a schedule can want to
    #: run once ever. They are firing POLICY and they live on `TriggerSpec`.
    #: What remains here is what is genuinely bus-shaped: a pattern, and the two
    #: filters over the event's own addressing.


class ScheduleTriggerSpec(DataSpec):
    """A clock. ``expr`` is read according to ``every``."""

    spec_kind: ClassVar[str] = "trigger.schedule"
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: cron / interval / date.
    every: NonBlank
    expr: NonBlank
    #: IANA zone the clock is read in (``Asia/Jerusalem``). Empty = the machine's
    #: local zone. Carried in the document because a schedule travels with its
    #: agent: "daily at 09:00" must mean the author's 09:00 on a UTC sandbox too.
    timezone: str = ""
    #: LEGACY home of ``TriggerSpec.runs_on`` (files written when only a schedule had one). Read as that.
    runs_on: str = ""
    #: LEGACY: prompt for a bare agentic process. Use a ``run_agent`` action instead.
    instruction: str = ""
    workdir: str = ""


class WatchTriggerSpec(DataSpec):
    """A path on disk. (``fsop`` on the row.)"""

    spec_kind: ClassVar[str] = "trigger.watch"
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: NonBlank
    recursive: bool = False
    glob: str = ""
    respect_gitignore: bool = False
    ignore_patterns: list[str] = []
    #: awatch tuning. Named in ms because that is what watchfiles takes.
    step_ms: int = 50
    debounce_ms: int = 1600


class HookTriggerSpec(DataSpec):
    """A harness hook event matched against a JSON mask."""

    spec_kind: ClassVar[str] = "trigger.hook"
    model_config = ConfigDict(extra="forbid", frozen=True)

    events: list[str] = []
    #: JSON mask matched against the hook payload. Expressible only because
    #: this class declares a ``spec_kind`` — the authoring form has no map type
    #: and short-circuits on a registered kind before it would fail.
    mask: dict[str, Any] = {}
    log_mode: str = "activations"


class ScriptTriggerSpec(DataSpec):
    """A background process that fires the rule itself. (A ``tag`` row with a process beside it.)

    Flowpad starts the command while the rule is on and stops it when the rule goes off. The
    process fires the rule with ``flow trigger fire --data '<json>'``: the data is the fire's event
    data. It can fire only its own rule.
    """

    spec_kind: ClassVar[str] = "trigger.script"
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: ``sys.platform`` -> shell one-liner, as a cli op's. Run in the trigger's own folder.
    commands: dict[str, str]
    #: ``on_exit``: started again when it ends, unless it ended within seconds of starting.
    restart: Literal["never", "on_exit"] = "on_exit"

    @model_validator(mode="after")
    def _has_a_command(self) -> "ScriptTriggerSpec":
        if not any(command.strip() for command in self.commands.values()):
            raise ValueError("a script trigger needs a command for at least one platform")
        return self


class TriggerSpec(DataSpec):
    """What makes something run — the whole declaration, and nothing else."""

    spec_kind: ClassVar[str] = "trigger"
    model_config = ConfigDict(populate_by_name=True)

    name: str = ""
    description: str = ""
    #: The project's ADVICE, never the switch: on/off is each machine's own (the row's ``enabled``,
    #: written by ``set_trigger_on``) and never read from or written to this file. A recommended rule
    #: that arrived with a project is offered in the project's setup; ``false`` lists it, off, under
    #: Automations only. A file written before this field said ``enabled`` — read as this.
    recommended: bool = True

    @model_validator(mode="before")
    @classmethod
    def _legacy_enabled(cls, data: Any) -> Any:
        if isinstance(data, dict) and "enabled" in data:
            data = dict(data)
            legacy = data.pop("enabled")
            data.setdefault("recommended", bool(legacy))
        return data

    # ── firing policy: general, not per-kind ────────────────────────────────
    #: Fire at most once per machine, EVER. The ROW's durable counter is the
    #: record, which is why this is a property of the trigger and not of the
    #: event: an ordinary lifecycle event fires on every boot, and a trigger
    #: that wants to answer it only the first time says so itself.
    fire_once: bool = False
    message_tags: list[str] = Field(default_factory=list)
    #: Storm guard — fires beyond this per-minute cap are dropped.
    max_fires_per_minute: int = 60
    #: Confirm-against-store gate: ``{type, filter}`` must match a real row or
    #: the fire is skipped, because an event is not proof.
    confirm: dict[str, Any] = {}
    #: The place (Deployment id) this rule runs on: only the machine that place runs on arms it, so a
    #: rule checked into a shared project fires once, not once per clone. Empty = every machine that
    #: indexes it. Any kind but ``hook`` (nothing arms a hook rule).
    runs_on: str = ""

    #: EXACTLY ONE of these five. Which one is present IS the kind.
    tag: Optional[TagTriggerSpec] = None
    schedule: Optional[ScheduleTriggerSpec] = None
    watch: Optional[WatchTriggerSpec] = None
    hook: Optional[HookTriggerSpec] = None
    script: Optional[ScriptTriggerSpec] = None

    #: The GATE, asked before the counter moves: a sentence (``"asks for a refund"`` — one
    #: yes/no question worded by the event's subject, 85% sure) or a decision op's own
    #: ``exe_data`` (several questions, what each must be). A fire the gate declines costs
    #: one decision and spends nothing else. ``if`` in the file, ``gate`` in code.
    gate: Optional[Union[str, DecisionOp]] = Field(default=None, alias="if")

    #: What it does: a wizard (see ``ThenSpec``). Preferred over ``actions``.
    then: Optional[ThenSpec] = None

    #: Where a real run's answer is posted: the conversation of the message that fired it, as a private
    #: message, or the rule's own conversation on the Automations channel. Unset: the former when there is one.
    report_to: Optional[Literal["conversation", "automations"]] = None

    #: Dispatched in order when it fires. Empty is legal and means "nothing
    #: yet" — a trigger a person is still authoring should not fail to load.
    #: A rule with a ``then`` runs that instead; ``actions`` stay for files written before it.
    actions: list[TriggerActionSpec] = []

    KINDS: ClassVar[tuple[str, ...]] = ("tag", "schedule", "watch", "hook", "script")

    @model_validator(mode="after")
    def _exactly_one_kind(self) -> "TriggerSpec":
        chosen = [name for name in self.KINDS if getattr(self, name) is not None]
        if len(chosen) != 1:
            raise ValueError(
                f"trigger {self.name or '<unnamed>'}: exactly one of "
                + " / ".join(f"`{k}`" for k in self.KINDS)
                + " is required, got "
                + (", ".join(chosen) if chosen else "neither")
            )
        return self

    @model_validator(mode="after")
    def _one_place(self) -> "TriggerSpec":
        legacy = self.schedule.runs_on if self.schedule is not None else ""
        if self.runs_on and legacy and legacy != self.runs_on:
            raise ValueError(f"trigger {self.name or '<unnamed>'}: `runs_on` is said twice, and differently")
        if self.runs_on and self.hook is not None:
            raise ValueError(f"trigger {self.name or '<unnamed>'}: a hook rule has no `runs_on`")
        return self

    @property
    def place(self) -> str:
        """The ``runs_on`` in force: the rule's own, else the one a schedule file still carries."""
        return self.runs_on or (self.schedule.runs_on if self.schedule is not None else "")

    @model_validator(mode="after")
    def _one_way_to_act(self) -> "TriggerSpec":
        if self.then is not None and self.actions:
            raise ValueError(f"trigger {self.name or '<unnamed>'}: `then` or `actions`, not both")
        return self

    @property
    def kind(self) -> str:
        """DERIVED, never stored: the block that is present is the kind."""
        return next(name for name in self.KINDS if getattr(self, name) is not None)
