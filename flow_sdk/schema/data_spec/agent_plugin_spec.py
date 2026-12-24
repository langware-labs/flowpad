"""An agent plugin a project makes: ``plugin.json`` and everything Flowpad says about it.

``plugin.json`` is the Agent Plugins manifest (agent-plugins.org), at the project's root or in
``plugins/<name>/``. What only Flowpad needs (the id, the parts and where they are in the project, the
agents it is made for, the places a release goes) is in its ``extensions["ai.flowpad"]`` block, which a
release leaves out. The verbs are ``flow_sdk/plugins/``.

The words a person reads are the UI's: a value here names a reason or a check by its code and carries
the facts to say it with.
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import ClassVar

from pydantic import ConfigDict, Field
from pydantic.alias_generators import to_camel

from flow_sdk.schema.data_spec.frontmatter import AssetDocumentSpec
from flow_sdk.schema.data_spec.spec import DataSpec

PLUGIN_JSON = "plugin.json"
#: Flowpad's block in a manifest's ``extensions``.
FLOWPAD_EXTENSION = "ai.flowpad"
#: 1.0.0 and not 1.1.0: Codex refuses a manifest that names the newer one.
PLUGIN_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
MCP_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"


class PartKind(StrEnum):
    SKILL = "skill"
    MCP = "mcp"
    SUBAGENT = "subagent"
    COMMAND = "command"
    HOOK = "hook"


class PluginTarget(StrEnum):
    """An agent a plugin can be made for. ``OTHERS`` is every agent that loads the shared standard."""

    CLAUDE = "claude"
    CODEX = "codex"
    COPILOT = "copilot"
    OPENCODE = "opencode"
    OTHERS = "others"


class Carry(StrEnum):
    """How one part reaches one agent."""

    AS_IS = "as_is"
    AS_SKILL = "as_skill"
    LEFT_OUT = "left_out"


class CarryReason(StrEnum):
    """Why a part does not go in as it is."""

    NO_COMMANDS = "no_commands"
    NO_SUBAGENTS = "no_subagents"
    SERVERS_IN_SETTINGS = "servers_in_settings"
    NO_KEYS = "no_keys"
    DIRECTORY_REFUSES_HOOKS = "directory_refuses_hooks"
    HOOKS_ARE_CODE = "hooks_are_code"
    HOOK_NAMES_A_TOOL = "hook_names_a_tool"


class PlaceId(StrEnum):
    """Where a release goes."""

    GITHUB = "github"
    FLOWPAD = "flowpad"
    CLAUDE = "claude"
    CODEX = "codex"


class PlaceState(StrEnum):
    WAITING = "waiting"
    RUNNING = "running"
    LIVE = "live"
    #: Sent; the directory has not said yes yet. A person says when it did.
    SCANNING = "scanning"
    #: The person has something to do there.
    NEEDS_YOU = "needs_you"
    NOT_ACCEPTED = "not_accepted"
    FAILED = "failed"
    #: This version never reached the place, so people there still have an older one.
    SKIPPED = "skipped"


# ── what is written in plugin.json ──────────────────────────────────────────


class PluginPartRef(AssetDocumentSpec):
    """One part of a plugin and where it is in the project. ``name`` picks one entry of a file that holds
    several (a server of ``.mcp.json``, a hook of ``settings.json``)."""

    kind: PartKind
    path: str
    name: str = ""


class PluginPlacesSpec(AssetDocumentSpec):
    """Where a release goes besides GitHub, which the others install from."""

    flowpad: bool = True
    claude: bool = False
    codex: bool = False


class FlowpadBlockSpec(AssetDocumentSpec):
    """``extensions["ai.flowpad"]``; the plugin's id is in it too, as its carrier (``PLUGIN_IDENTITY``). ``parts``
    is None on a manifest made elsewhere: its parts are what the standard folders beside it hold."""

    model_config = ConfigDict(extra="ignore", alias_generator=to_camel, populate_by_name=True)

    parts: list[PluginPartRef] | None = None
    made_for: list[PluginTarget] = Field(default_factory=lambda: list(PluginTarget))
    places: PluginPlacesSpec = Field(default_factory=PluginPlacesSpec)


class PluginAuthorSpec(AssetDocumentSpec):
    name: str = ""


class PluginManifestSpec(AssetDocumentSpec):
    """``plugin.json``, as far as Flowpad reads it. Writes patch the file and keep every other key."""

    main_file: ClassVar[str | None] = PLUGIN_JSON

    name: str = Field(min_length=1)
    version: str = ""
    description: str = ""
    author: PluginAuthorSpec = Field(default_factory=PluginAuthorSpec)
    license: str = ""
    flowpad: FlowpadBlockSpec = Field(default_factory=FlowpadBlockSpec)


# ── what a page shows ───────────────────────────────────────────────────────


class PartChange(StrEnum):
    """A part against the last release."""

    NONE = ""
    NEW = "new"
    CHANGED = "changed"
    GONE = "gone"


class PluginCellSpec(DataSpec):
    target: PluginTarget
    carry: Carry
    reason: CarryReason | None = None


class PluginPartSpec(DataSpec):
    kind: PartKind
    name: str
    path: str = ""
    description: str = ""
    change: PartChange = PartChange.NONE
    cells: list[PluginCellSpec] = []
    #: A hook: when it runs, and the tool it names.
    event: str = ""
    tool: str = ""


class PluginState(StrEnum):
    NOT_RELEASED = "not_released"
    LIVE = "live"
    RELEASING = "releasing"
    NEEDS_ATTENTION = "needs_attention"


class PluginSummarySpec(DataSpec):
    """One plugin of a project, as its row shows it."""

    spec_kind: ClassVar[str] = "plugin.summary"

    id: str
    name: str
    description: str = ""
    #: The version people get now; empty before the first release.
    version: str = ""
    state: PluginState = PluginState.NOT_RELEASED
    #: Parts that differ from the last release.
    changes: int = 0
    to_fix: int = 0
    counts: dict[PartKind, int] = {}
    created_at: datetime | None = None


class PluginCandidateSpec(DataSpec):
    """Something the project has that a plugin could carry."""

    kind: str
    name: str
    path: str
    #: False: a plugin cannot carry it (a Flowpad agent).
    fits: bool = True


class PluginViewSpec(PluginSummarySpec):
    """A plugin's page: its summary, its parts and what never leaves the project."""

    spec_kind: ClassVar[str] = "plugin.view"

    parts: list[PluginPartSpec] = []
    #: Names of what stays in the project (its agents, docs, tests).
    stays: list[str] = []
    made_for: list[PluginTarget] = []
    places: PluginPlacesSpec = Field(default_factory=PluginPlacesSpec)
    #: ``owner/repo``; empty when the project has no GitHub remote.
    repo: str = ""
    #: The version going out now.
    releasing: str = ""


# ── checks ──────────────────────────────────────────────────────────────────


class CheckLevel(StrEnum):
    #: Nothing is released while this is so.
    BLOCKS = "blocks"
    #: One of the places the plugin goes to refuses it.
    PLACE_REFUSES = "place_refuses"
    #: Worth knowing; it stops nothing.
    NOTE = "note"
    PASSED = "passed"


class PluginCheckSpec(DataSpec):
    """One thing looked at. ``facts`` fill the sentence the UI has for ``code``; never a key's value."""

    spec_kind: ClassVar[str] = "plugin.check"

    code: str
    level: CheckLevel
    facts: dict[str, str] = {}
    place: PlaceId | None = None
    #: Flowpad can put it right by itself.
    fixable: bool = False

    @property
    def to_fix(self) -> bool:
        return self.level in (CheckLevel.BLOCKS, CheckLevel.PLACE_REFUSES)


class PluginFixSpec(DataSpec):
    """A fix Flowpad made, and what Undo needs. It never holds a key: that is in the project's secrets."""

    spec_kind: ClassVar[str] = "plugin.fix"

    code: str
    facts: dict[str, str] = {}
    #: The file, from the project's root, and its digest right after the fix: Undo refuses another one.
    path: str
    after: str
    #: The text before, for a file that held no key. None: the file did not exist.
    before: str | None = None


class PluginChecksSpec(DataSpec):
    spec_kind: ClassVar[str] = "plugin.checks"

    checks: list[PluginCheckSpec] = []
    fixed: list[PluginFixSpec] = []


# ── tests ───────────────────────────────────────────────────────────────────


class PluginCaseSpec(DataSpec):
    """One test case: what a person asks, the skill that should answer, and what a good answer has."""

    spec_kind: ClassVar[str] = "plugin.case"

    name: str = ""
    prompt: str
    skill: str = ""
    expect: str = ""


class PluginCasesSpec(DataSpec):
    spec_kind: ClassVar[str] = "plugin.cases"

    cases: list[PluginCaseSpec]


class CaseVerdictSpec(DataSpec):
    spec_kind: ClassVar[str] = "plugin.case_verdict"

    name: str
    fits: bool
    why: str = ""


class CaseVerdictsSpec(DataSpec):
    spec_kind: ClassVar[str] = "plugin.case_verdicts"

    verdicts: list[CaseVerdictSpec]


class PluginMissSpec(DataSpec):
    """A case the plugin did not pass: its skill was not picked, or the answer was not a good one (``why``)."""

    spec_kind: ClassVar[str] = "plugin.miss"

    prompt: str
    skill: str = ""
    picked: bool = True
    why: str = ""


class PluginTestSpec(DataSpec):
    """What one agent made of the cases, with the plugin and without it. No ``ran_at``: not run yet."""

    spec_kind: ClassVar[str] = "plugin.test"

    target: PluginTarget
    ran_at: datetime | None = None
    cases: int = 0
    passed: int = 0
    without: int = 0
    missed: list[PluginMissSpec] = []
    error: str = ""


class PluginTestsSpec(DataSpec):
    spec_kind: ClassVar[str] = "plugin.tests"

    cases: int = 0
    #: One for each agent the plugin is made for and Flowpad can run.
    results: list[PluginTestSpec] = []
    #: The run going on now, as a call of its own.
    call_id: str = ""
    running: bool = False
    #: ``no_cases``, ``no_agent``, ``stopped``, or what the run said.
    error: str = ""


# ── releases ────────────────────────────────────────────────────────────────


class ReleaseStepId(StrEnum):
    CHECKED = "checked"
    WRITTEN = "written"
    GITHUB = "github"
    FLOWPAD = "flowpad"
    CLAUDE = "claude"
    CODEX = "codex"


class ReleasePlaceSpec(DataSpec):
    """One place of one release."""

    id: PlaceId
    state: PlaceState = PlaceState.WAITING
    #: What to say beside the state, as a code the UI has the words for, and what fills it.
    code: str = ""
    facts: dict[str, str] = {}
    #: What the place itself said, or what went wrong. Plain text.
    detail: str = ""
    #: Where to look at it.
    url: str = ""


class PluginReleaseSpec(DataSpec):
    """One version: what git's tag says, and on this machine how its places are doing."""

    spec_kind: ClassVar[str] = "plugin.release"

    version: str
    notes: str = ""
    author: str = ""
    released_at: datetime | None = None
    #: On a version made to withdraw another: the one it withdraws, why, and the one whose files it has.
    withdraws: str = ""
    why: str = ""
    same_as: str = ""
    #: Set once a later version withdrew this one: why.
    withdrawn: str = ""
    #: The project's commit the release was made from.
    source: str = ""
    #: Done, in order.
    steps: list[ReleaseStepId] = []
    #: What the release left in the project.
    left_out: list[str] = []
    places: list[ReleasePlaceSpec] = []
    #: The call running it (``durable``). ``error``: the step it stopped on said this; ``error_code`` when the
    #: UI has the words.
    call_id: str = ""
    error_code: str = ""
    error: str = ""
    running: bool = False


class VersionBump(StrEnum):
    FIX = "fix"
    NEW = "new"
    GONE = "gone"
    FIRST = "first"


class ReleasePlanSpec(DataSpec):
    """What the release dialog opens with."""

    spec_kind: ClassVar[str] = "plugin.release_plan"

    versions: dict[VersionBump, str]
    suggested: VersionBump
    notes: str = ""
    #: Parts the last release has and this one would not.
    gone: list[PluginPartSpec] = []
    places: list[PlaceId] = []
    repo: str = ""


class PluginAskSpec(DataSpec):
    """A variable the plugin's servers take from the person, and the project's credential that holds it."""

    name: str
    credential: str = ""
    entered: bool = False


class PluginPackageSpec(DataSpec):
    """A plugin a project uses: the release that is here, and the one after it."""

    spec_kind: ClassVar[str] = "plugin.package"

    typeid: str = ""
    name: str
    version: str
    counts: dict[PartKind, int] = {}
    asks: list[PluginAskSpec] = []
    #: What starts by itself in a session: its hooks and the servers it runs on this machine. Off until the
    #: person who uses it turns them on here: a project that names the plugin cannot.
    runs: list[str] = []
    runs_on: bool = False
    newer: str = ""
    newer_notes: str = ""


class PublishedPartSpec(DataSpec):
    """One thing a person gets, as the page they install from says it."""

    kind: PartKind
    name: str
    description: str = ""
    #: A server: where it is.
    host: str = ""
    #: A hook: when it runs, the tool it names, and the agents it runs in.
    event: str = ""
    tool: str = ""
    agents: list[PluginTarget] = []


class PublishedPluginSpec(DataSpec):
    """A release as Flowpad's directory shows it, and what a project needs to use it. Read from the release's
    own files, so it never says more than people get."""

    spec_kind: ClassVar[str] = "plugin.published"

    typeid: str
    name: str
    version: str
    description: str = ""
    author: str = ""
    repo: str = ""
    #: The branch the releases are on; a project that uses the plugin follows it.
    branch: str = ""
    released_at: datetime | None = None
    notes: str = ""
    parts: list[PublishedPartSpec] = []
    #: The variables a person is asked for.
    asks: list[str] = []
    #: What to type in each agent.
    commands: dict[PluginTarget, list[str]] = {}
