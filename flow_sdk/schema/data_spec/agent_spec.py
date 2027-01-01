"""Filesystem contracts independent of application entities."""

from enum import StrEnum
from typing import Any, ClassVar, Optional

from pydantic import Field

from flow_sdk.flowpad_types.enums.lm_provider_enums import LMApiProvider
from flow_sdk.schema.data_spec import AssetDocumentSpec, DataSpec
from flow_sdk.schema.data_spec._form import ShapeForm
from flow_sdk.schema.data_spec.auto_open_spec import AutoOpenEntry
from flow_sdk.schema.data_spec.dependency_spec import Dependencies
from flow_sdk.schema.data_spec.io.native import Text

#: The launch settings a deployment may override for its main agent (``Deployment.main_agent_overrides``).
PLACE_OVERRIDABLE_FIELDS: tuple[str, ...] = (
    "worker_type",
    "model",
    "provider",
    "permission_mode",
    "effort",
    "mcp_servers",
)


class HarnessField(StrEnum):
    """The harness settings an agent either recommends or enforces (``AgentSpec.enforced``)."""

    WORKER_TYPE = "worker_type"
    MODEL = "model"
    PROVIDER = "provider"


class AgentReplyMode(StrEnum):
    """Whether the text an agent's turn ends with is sent back to the person it is answering.

    ``NEVER`` never sends it. ``AUTO`` and ``ALWAYS`` send it while the agent is the one handling the conversation,
    i.e. no person attends it (a help desk ticket nobody picked up). They differ on a channel that answers once (a
    help desk): ``AUTO`` speaks on the first turn only, ``ALWAYS`` carries the conversation on.
    """

    NEVER = "never"
    AUTO = "auto"
    ALWAYS = "always"


class SessionStartSpec(DataSpec):
    """What a session opened AS an agent starts with, beyond the agent itself (``Agent.use``): the task a button gave it."""

    spec_kind: ClassVar[str] = "agent.session_start"

    #: The session's name; the agent's when absent.
    name: Optional[str] = None
    #: Its standing instructions, after the agent's own.
    instructions: Optional[str] = None
    #: The same key finds the same session again.
    context_key: Optional[str] = None
    shared_context_entities: list[str] = Field(default_factory=list)
    shared_context_entity_data: dict[str, dict[str, Any]] = Field(default_factory=dict)
    context_data: dict[str, Any] = Field(default_factory=dict)

    def options(self) -> dict[str, Any]:
        """The keywords ``Deployment.use`` takes."""
        said = self.model_dump(exclude_defaults=True)
        if instructions := said.pop("instructions", None):
            said["context_data"] = {**said.get("context_data", {}), "instructions": instructions}
        return said


class AgentSpec(AssetDocumentSpec):
    """``agent.json`` — the agent's ENTITY DOCUMENT: every field here is a key of ``agent.json``, and
    ``system_prompt`` (the ``Body``) is the file ``system_prompt.md`` beside it. ``name`` is not a spec
    field: it comes from the folder (``TypeInfo.name_from_path``), so a rename can never desync the two.

    ``input`` / ``output`` are the agent's I/O contract — shapes authored
    in YAML. They are declaration only and never enter ``to_agent_options``:
    that bundle is md5'd into ``last_started_hash``, and a new key there would
    flip ``restart_required`` on every running process.
    """

    main_file: ClassVar[str | None] = "agent.json"
    manifest_layout: ClassVar[str | None] = "entity"

    title: Optional[str] = None
    description: Optional[str] = None
    avatar: Optional[str] = None
    #: The icon pack ``avatar`` comes from, as ``OwnIconSpec.icon_pack``.
    icon_pack: Optional[str] = None
    #: The avatar circle's background — a palette hex. Unset = derived from the name.
    color: Optional[str] = None
    worker_type: Optional[str] = None
    model: Optional[str] = None
    #: Whose models the agent runs on; unset, whatever funds the run.
    provider: Optional[LMApiProvider] = None
    #: The harness settings nobody running the agent may change. A setting with a value that is not listed here is a
    #: recommendation: where a run starts, theirs to change.
    enforced: Optional[list[HarnessField]] = None
    permission_mode: Optional[str] = None
    effort: Optional[str] = None
    machine_size: Optional[str] = None
    max_turns: Optional[int] = None
    tools: Optional[list[str]] = None
    disallowed_tools: Optional[list[str]] = None
    allowed_tools: Optional[list[str]] = None
    skills: Optional[list[str]] = None
    mcp_servers: Optional[list[str]] = None
    subagents: Optional[list[str]] = None
    additional_dirs: Optional[list[str]] = None
    load_flowpad_assistant: Optional[bool] = None
    #: Run without the machine owner's own instruction files (their user ``CLAUDE.md`` and rules).
    ignore_user_instructions: Optional[bool] = None
    #: Which of the assistant's skills to load, by folder name. Unset = all of them.
    assistant_skills: Optional[list[str]] = None
    chief_of_staff: Optional[bool] = None
    #: Whether a turn's closing text goes back to the person. Unset: the channel's driver declares its own default
    #: (a help desk says ``auto``), else ``always``.
    reply_mode: Optional[AgentReplyMode] = None
    poll_interval_seconds: Optional[int] = None
    cli_options: Optional[dict] = None
    enabled: Optional[bool] = None
    intro: Optional[str] = None
    #: ``intro`` in other languages, keyed by locale code (``he``, ``ar``, ``en-US``).
    intro_translations: Optional[dict[str, str]] = None
    auto_launch: Optional[bool] = None
    auto_launch_prompt: Optional[str] = None
    #: Sessions as this agent stay in Vibe: no tab strip, no switch to Chat or Terminal.
    vibe_only: Optional[bool] = None
    #: The Vibe display's starter chips for sessions as this agent; each chip's text is the prompt it sends.
    starter_prompts: Optional[list[str]] = None
    #: What every new session as this agent opens with: a place, a ``navigate`` op that can repair
    #: it (``{"op": name}``) or a wizard (``{"wizard": name}``); the first place is the active one.
    auto_open: Optional[list[AutoOpenEntry]] = None
    #: An agent that comes with Flowpad and stands among a project's own agents (the home, the Apps menu). The others work
    #: behind the scenes and are not listed.
    listed: Optional[bool] = None
    #: What this asset needs, in the one dependency shape (``dependency_spec``).
    dependencies: Dependencies = Field(default_factory=dict)
    input: Optional[ShapeForm] = None
    output: Optional[ShapeForm] = None
    system_prompt: Text = ""
