"""Agent — the launchable agent: identity + launch bundle.

An Agent answers *who*; a ``Deployment`` answers *where and how*; an
``AgenticProcess`` records *what happened on one run*::

    Agent.deploy()       -> Deployment        (kind ``runtime.agent``)
    Deployment.launch()  -> PromptResult      (executor: the AgenticProcess)

Folder layout (``AssetClass.REPO``, like Spec/Task/Deck)::

    <scope>/agentic-assets/agent/<name>/agent.json

The entity OWNS that file (``owns_main_ref``): ``system_prompt`` is the
authoring surface and the body is re-rendered on every save, so disk stays the
source of truth (``docs/CLAUDE.md`` §1) while the hub copy still carries the
prompt as a real field.

NOT the same thing as a ``SubAgent``: that is the provider-owned
``.claude/agents/<name>.md`` prompt asset Claude Code reads directly. An Agent
may *reference* SubAgents through ``subagents`` — they render to that path
verbatim and are never absorbed here.
"""

import functools
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Optional

from pydantic import PrivateAttr, ValidationError, computed_field

from flow_sdk.api.api_types.api_field import APIField, Sharing
from flow_sdk.auth import LoginRequired
from flow_sdk.builtin.agent_auto_open import (
    AutoOpenPlan,
    AutoOpenTab,
    open_auto_tabs,
    plan_auto_open,
    project_ids,
    rebase_auto_open,
    start_auto_open,
)
from flow_sdk.builtin.agent_cloud_deploy import _UNSET
from flow_sdk.builtin.agent_mailbox import AgentMailbox
from flow_sdk.builtin.agent_mailbox_driver import AgentMailboxError
from flow_sdk.builtin.deployment import Deployment
from flow_sdk.core import Entity, action
from flow_sdk.flowpad_types.enums.lm_provider_enums import LMApiProvider
from flow_sdk.flowpad_types.vendors import Vendor, default_vendor, vendor_for
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.request_context.navigation_cause import caused_by
from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec._form import ShapeForm
from flow_sdk.schema.data_spec.agent_spec import AgentReplyMode, AgentSpec, HarnessField, SessionStartSpec
from flow_sdk.schema.data_spec.auto_open_spec import AutoOpenEntry
from flow_sdk.schema.data_spec.dependency_spec import DependencySpec
from flow_sdk.schema.data_spec.requirement_spec import RequirementSpec
from flow_sdk.schema.data_spec.spec import validation_summary
from flow_sdk.schema.types import EntityType
from flow_sdk.stream_inbox._locks import keyed_loop_lock, new_registry

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.assets.scanning import AssetCandidate
    from flow_sdk.blocks import MessageBlock
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import AgentOptions
    from flow_sdk.builtin.data_source import DataSource
    from flow_sdk.builtin.mcp import Mcp
    from flow_sdk.schema.data_spec.mcp_spec import McpSpec
    from flow_sdk.schema.data_spec.returned_value_spec import PromptResult
    from flow_sdk.schema.data_spec.webhook_spec import DeploymentWebhookSpec

logger = logging.getLogger(__name__)

#: The two vocabularies for "which CLI": an agent.json declares the DRIVER
#: short-id (``VENDORS[...].key``), ``AgenticProcess.worker_type`` carries the
#: persisted value (``.worker_type``). Both directions read the one table; a
#: blank ``worker_type:`` means "unset" and follows ``get_driver``'s default.


def _vendor(worker: str | None) -> Vendor:
    return vendor_for(worker) if (worker or "").strip() else default_vendor()


def driver_key(worker: str | None) -> str:
    """The ``cli_drivers.factory`` key for either vocabulary."""
    return _vendor(worker).key


def worker_type_value(worker: str | None) -> str:
    """The ``AgenticProcess.worker_type`` enum value for either vocabulary."""
    return _vendor(worker).worker_type


#: One lock per project so concurrent auto-launch calls (two tabs, a reload
#: storm) select-and-mark exactly once. Weak-valued (``stream_inbox/_locks``):
#: it lives only while an auto-launch holds or awaits it.
_AUTO_LAUNCH_LOCKS = new_registry()


def _launches_on_open(candidate: "AssetCandidate") -> bool:
    """Whether an agent folder on disk sets ``auto_launch`` — read through ``AgentSpec``,
    as the index reads it, so this picks exactly what ``auto_launch_for`` will match."""
    from flow_sdk.assets.entity_document import read_entity_document  # noqa: PLC0415

    try:
        fields = read_entity_document(candidate.layout.body).fields
        spec = AgentSpec.model_validate({k: v for k, v in fields.items() if k in AgentSpec.model_fields})
    except (OSError, ValueError):
        return False
    return spec.auto_launch is True


#: Key in the project's device state (``flow_sdk.project_device_state``) holding
#: the agent ids whose auto-launch already fired, or was cancelled, here.
_AUTO_LAUNCHED_KEY = "agent_auto_launched"


@dataclass
class AutoLaunchOutcome:
    """What ``Agent.auto_launch_for`` did: the session it opened, and who lost."""

    agent: "Agent"
    process: "AgenticProcess"
    cancelled: list["Agent"]
    prompt_queued: bool

    def to_payload(self) -> dict:
        return {
            "agent_id": self.agent.id,
            "agent_title": self.agent.display_name,
            "process_id": self.process.id,
            "process_typeid": str(self.process.typeid),
            "prompt_queued": self.prompt_queued,
            "cancelled": [{"agent_id": agent.id, "title": agent.display_name} for agent in self.cancelled],
        }

    @staticmethod
    def none_payload() -> dict:
        """The same shape when nothing launched — one definition for both routes and tests."""
        return {"agent_id": None, "process_id": None, "process_typeid": None, "prompt_queued": False, "cancelled": []}


def _mailbox_failures(verb: str):
    """Translate a mailbox failure into the action envelope, once.

    Five actions were each carrying the identical three-arm ladder, so a change
    to the 503 fallback or the 401 message had five edit sites and a sixth action
    would have copied it again. ``functools.wraps`` preserves the ``(self)``-only
    signature the routability test pins.
    """

    def decorate(fn):
        @functools.wraps(fn)
        async def wrapper(self):
            try:
                return await fn(self)
            except LoginRequired as exc:
                return ApiFailResponse(message=str(exc), status_code=401)
            except AgentMailboxError as exc:
                return ApiFailResponse(message=exc.reason, status_code=exc.status_code or 503)
            except Exception as exc:  # noqa: BLE001 — the UI gets a stable action failure
                return ApiFailResponse(message=f"could not {verb}: {exc}")

        return wrapper

    return decorate


class Agent(Entity):
    """``agentic-assets/agent/<name>/`` — the ROW. Its shape on disk is
    ``AgentSpec`` (``TypeInfo.asset_spec``); that ``agent.json`` is the main file
    and the folder names the agent is ``TypeInfo``'s (the serializer's)."""

    # A remote agent's hub row owns its deployments, machines, mailbox and stored secrets.
    owns_hub_delete: ClassVar[bool] = True

    type: str = APIField(default=EntityType.AGENT.value)
    _mailbox: AgentMailbox | None = PrivateAttr(default=None)
    # A removed field passed by a caller was silently dropped (email_allowed_senders).
    _strict_init: ClassVar[bool] = True

    # ── identity / presentation ───────────────────────────────────────────
    # `name` / `title` / `uname` come from Entity. `name` is the addressable
    # slug: get_agent_local_deployment("asset-cleanup") resolves on it.
    description: str = APIField(default="", description="One-line purpose, shown on the agent card.")
    avatar: Optional[str] = APIField(default=None, description="Emoji or image ref — presentation only.")
    icon_pack: Optional[str] = APIField(default=None, description="The icon pack `avatar` comes from.")
    color: Optional[str] = APIField(
        default=None, description="Avatar background hex — presentation only. Unset = derived from the name."
    )
    system_prompt: str = APIField(
        default="",
        description="Who this agent is. Delivered through context_data.instructions — the INSTRUCTIONS "
        "system-prompt layer (system_prompt.compose_layers) — so it reaches every vendor and never "
        "enters cli_config, leaving the restart hash untouched.",
    )

    # ── launch bundle (projected into AgentOptions at launch) ─────────────
    worker_type: Optional[str] = APIField(default=None, description="claude | codex | copilot.")
    model: Optional[str] = APIField(default=None, description="Tier (sm/md/lg) or a concrete model id.")
    provider: Optional[LMApiProvider] = APIField(default=None, description="Whose models it runs on; unset = any.")
    enforced: Optional[list[HarnessField]] = APIField(
        default=None,
        description="The harness settings (worker_type, model, provider) nobody running this agent may change. One "
        "that has a value and is not listed is a recommendation: where a run starts.",
    )
    permission_mode: Optional[str] = APIField(default=None)
    effort: Optional[str] = APIField(default=None)
    # Read by the HUB's deploy path, not by a launch: publish mirrors it onto the
    # hub Agent's `machine_size`, which sizes the box `deploy` creates. A local
    # launch has no box to size, so it is never projected into AgentOptions.
    machine_size: Optional[str] = APIField(default=None, description="Cloud box size: sm | md | lg.")
    # ── DECLARED ONLY, not yet enforced ───────────────────────────────────
    # These round-trip through agent.json and are visible on the agent's card,
    # but `to_agent_options` cannot project them: no AgentOptions subclass has
    # a field to carry them, so nothing reaches the worker. Do not present them
    # in a UI as if they gated anything until that lands.
    max_turns: Optional[int] = APIField(default=None)
    tools: Optional[list[str]] = APIField(default=None)
    skills: list[TypeId] = APIField(default_factory=list)
    # ENFORCED on Claude: tool patterns the worker can never run (``--disallowedTools``), even
    # with permissions bypassed. Vendors without a deny list ignore it.
    disallowed_tools: Optional[list[str]] = APIField(default=None)
    # ENFORCED on Claude: with ``permission_mode`` ``dontAsk``, the only tool patterns the worker may use
    # (``--allowedTools``); everything else is refused without asking. A turn also grants reading its message's files.
    allowed_tools: Optional[list[str]] = APIField(default=None)
    # DECLARATION, not the attachment. An agent's servers are ASSETS in its own
    # folder (``agentic-assets/mcp/<name>/``), reached via ``mcp_assets()`` —
    # that structural 1:1 is still what a launch reads, and it is what makes a
    # RECEIVED agent carry its servers instead of dangling TypeIds. This list is
    # the AUTHORED intent that produces it: ids the editor writes into agent.json,
    # materialized into the folder by ``attach_declared_mcp_servers`` at process
    # creation. Two layers on purpose — the list can name an asset that lives
    # anywhere (the project's own ``agentic-assets/mcp/``), while the folder
    # holds the self-contained copy that travels.
    mcp_servers: list[TypeId] = APIField(
        default_factory=list,
        description="Mcp assets this agent declares, as TypeIds. Attached to the agent's own "
        "folder at process creation; mcp_assets() remains what a launch resolves.",
    )
    subagents: list[str] = APIField(
        default_factory=list,
        description="SubAgent NAMES this agent may delegate to. Names, not TypeIds, because a "
        "shipped agent.json is authored before the SubAgent it references has ever been indexed. "
        "With chief_of_staff on these are its STAFF: registered natively (--agents) on a harness "
        "that spawns subagents, and offered as task owners (subagent:<name>) on every harness.",
    )
    additional_dirs: list[str] = APIField(default_factory=list)
    load_flowpad_assistant: bool = APIField(default=False)
    ignore_user_instructions: bool = APIField(
        default=False,
        description="Run without the machine owner's own instruction files (their user CLAUDE.md and rules): for an "
        "agent that speaks to others, whose words must not carry its owner's private instructions. Honoured by "
        "Claude; ignored by other vendors.",
    )
    assistant_skills: Optional[list[str]] = APIField(
        default=None,
        description="Which of the Flowpad Assistant's skills a launch carries when "
        "``load_flowpad_assistant`` is on, by folder name. None = all of them.",
    )
    chief_of_staff: bool = APIField(
        default=False,
        description="Chief of Staff mode: answer fast, run quick jobs on native subagents, delegate long "
        "ones as tasks to its staff (subagents) and follow up. Everything the mode does hangs off this "
        "one flag — off, the agent is exactly as it was (flow_sdk/tasks/cos.py).",
    )
    poll_interval_seconds: Optional[int] = APIField(
        default=None,
        ge=1,
        description="How often, in seconds, the channels this agent answers are re-read while one of its deployments "
        "serves them (the fast lane a waiting agent arms). Unset: each channel's own pace.",
    )
    reply_mode: Optional[AgentReplyMode] = APIField(
        default=None,
        description="Whether the text a turn ends with goes back to the person: never, always, or auto (only while "
        "no person attends the conversation). Unset: the channel's driver declares its default (a help desk says "
        "auto), else always.",
    )
    cli_options: dict = APIField(
        default_factory=dict,
        description="Vendor-specific launch keys the schema does not enumerate (e.g. Claude's "
        "`chrome: true`). Merged into the options bundle under the named fields, so a "
        "capability an agent needs stays visible on its card instead of living at a call site.",
    )

    # ── I/O contract ──────────────────────────────────────────────────────
    # What this agent consumes and produces — `input + template → output`.
    # Authored as shapes in agent.json (the authoring FORM, held as data). DECLARATION ONLY: they
    # never enter `to_agent_options`, whose to_json() is md5'd into
    # `last_started_hash` — a new key there flips `restart_required` on every
    # running process (the same reason `system_prompt` stays out).
    input: Optional[ShapeForm] = APIField(default=None, description="The shape this agent consumes.")
    output: Optional[ShapeForm] = APIField(default=None, description="The shape this agent produces.")

    # ── email ─────────────────────────────────────────────────────────────
    #
    # An Agent HOLDS a mailbox; it is not one. Everything about the mailbox —
    # its policy, its lifecycle, the source that polls it, and the local cache
    # the gate reads — lives on ``AgentMailbox`` (``flow_sdk/builtin/agent_mailbox.py``)
    # and the ``cloud_email`` ``DataSource`` it owns. Nothing about mail is a
    # field here: an Agent holds a mailbox, it is not one.
    #
    # ── lifecycle ─────────────────────────────────────────────────────────
    enabled: bool = APIField(default=True, description="Kill switch — a disabled agent refuses to launch.")
    asset_ref: str = APIField(default="", sharing=Sharing.PRIVATE)

    # ── presentation + project auto-launch ────────────────────────────────
    # DECLARATION ONLY, like `input`/`output`: none of these enter
    # `to_agent_options`, so setting them never flips `restart_required`.
    intro: str = APIField(
        default="",
        description="Welcome text shown as the agent's first message in Vibe/Standard chat so a new "
        "session is not empty. Presentation only: it never enters the transcript or the model.",
    )
    intro_translations: dict = APIField(
        default_factory=dict,
        description="``intro`` in other languages, keyed by locale code (``he``, ``ar``, ``en-US``). "
        "The chat shows the entry for the active locale, else ``intro``.",
    )
    auto_launch: bool = APIField(
        default=False,
        description="Launch this agent once, the first time the project it lives in is opened. "
        "Once per project, ever — a failed attempt is not retried. When several agents in a "
        "project set this, the oldest (first indexed, then alphabetical by folder) launches and "
        "the others are cancelled with a warning.",
    )
    auto_launch_prompt: str = APIField(
        default="",
        description="The agent's auto prompt: the first turn of every new session opened as it "
        "(Use, home page, auto-launch), delivered through the process prompt queue. Independent "
        "of ``auto_launch``. Empty = open sessions with no first turn.",
    )
    vibe_only: bool = APIField(
        default=False,
        description="Sessions as this agent stay in Vibe: no tab strip, and no switch to Chat or "
        "Terminal. New and Recent open sessions in place. Presentation only.",
    )
    starter_prompts: list[str] = APIField(
        default_factory=list,
        description="The starter chips an empty Vibe display shows for sessions as this agent; a chip's "
        "text is the prompt it sends. Empty = the generic starters. Presentation only.",
    )
    auto_open: Optional[list[AutoOpenEntry]] = APIField(
        default=None,
        description="What every new session as this agent opens with (Use, home page, auto-launch): "
        "a place (``Tab.pointer`` JSON; a file named inside the agent's project as "
        "``vfs/project-<id>/<path>``), a ``navigate`` op in the agent's project that repairs it when it "
        'cannot be used yet (``{"op": name}``), or a wizard (``{"wizard": name}``). The first place '
        "is the session's active display, the rest open beside it.",
    )
    listed: bool = APIField(
        default=False,
        description="An agent that comes with Flowpad and stands among a project's own agents (the home, the Apps "
        "menu). Presentation only.",
    )

    # ── requirements ──────────────────────────────────────────────────────
    # What the agent needs wherever it runs (``builtin/readiness.py``): a snapshot written when the
    # agent is published, so it travels with it; readiness always derives it afresh. Authored entries
    # are kept. Names only, never a value.
    requirements: Optional[list[RequirementSpec]] = APIField(
        default=None,
        description="What this agent needs to run anywhere: credentials, permissions, variables. Names only.",
    )
    #: What it needs, in the one dependency shape (``schema/data_spec/dependency_spec.py``).
    dependencies: dict[str, DependencySpec] = APIField(default_factory=dict)

    _api_visible: ClassVar[bool] = True

    # ── MCP servers ───────────────────────────────────────────────────────

    async def mcp_assets(self) -> list["Mcp"]:
        """The MCP assets owned by this agent — its folder IS the list.

        Nested repo assets are parented by the indexer (``repo_assets_fn``
        descends into a folder asset and stamps ``parent_type_id``), so this is
        a scoped lookup rather than a walk.
        """
        from flow_sdk.builtin.mcp import Mcp  # noqa: PLC0415
        from flow_sdk.fs_store.path_utils import canonical_posix_path, is_path_under  # noqa: PLC0415

        rows = await Mcp.get_all({"match": {"parent_type_id": str(self.typeid)}})
        if not self.asset_ref:
            return rows
        # The agent's id rides in git, so another clone's rows (one deleted since) name it as
        # parent too; only the ones inside THIS folder are its — re-saving another clone's row
        # would write it back at that clone's path and recreate its folder.
        home = canonical_posix_path(self.asset_ref)
        return [m for m in rows if not m.asset_ref or is_path_under(canonical_posix_path(m.asset_ref), home)]

    async def resolved_mcp_specs(self) -> list["McpSpec"]:
        """This agent's servers as launch payloads, deduped by name."""
        from flow_sdk.builtin.agentic_process.cli_drivers.mcp_projection import (  # noqa: PLC0415
            dedupe_by_name,
        )

        return dedupe_by_name(asset.to_spec() for asset in await self.mcp_assets())

    def enforced_harness(self) -> dict[HarnessField, str]:
        """The harness settings nobody running this agent may change: listed in ``enforced``, and set."""
        return {field: value for field in self.enforced or [] if (value := getattr(self, field))}

    def _refuse_unsupported_provider(self) -> None:
        """A worker that cannot call the chosen provider could never run: refused where it is chosen."""
        from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import driver_api_auth_spec  # noqa: PLC0415

        spec = driver_api_auth_spec(driver_key(self.worker_type)) if self.worker_type and self.provider else None
        if spec is not None and self.provider not in spec.supported_providers:
            raise ValueError(f"{driver_key(self.worker_type)} cannot run on {self.provider} models")

    async def save(self, owner=None, notify: bool = True):
        from flow_sdk.core.entity.entity_model import in_remote_reflection, store_suppressed

        if not store_suppressed() and not in_remote_reflection():
            self._refuse_unsupported_provider()
        if not self.auto_launch or store_suppressed() or in_remote_reflection():
            return await super().save(owner=owner, notify=notify)
        from pathlib import Path

        from flow_sdk.assets.document import DocumentPatch
        from flow_sdk.builtin.agent_authoring import agent_document_edit
        from flow_sdk.fs_store.schema_registry import SchemaRegistry

        # Resolve a new asset's placement before taking the project guard. The
        # guard precedes super().save's entity lock, including peer reindexing.
        await self._prepare_for_storage()
        info = SchemaRegistry.get(self.get_type())
        document = str(Path(self.asset_ref) / info.shape.main)
        async with agent_document_edit(
            document, DocumentPatch(set_fields={"auto_launch": True}), project_id=self.project_id
        ):
            return await super().save(owner=owner, notify=notify)

    async def add_mcp(self, spec: "McpSpec") -> bool:
        """Attach an MCP server to this agent; return whether it changed.

        Writes an ASSET, not a list entry — that is what makes the server
        indexed, visible in the asset list with a scope, and carried along when
        the agent is shared. Saving the row is the whole mechanism: placement
        materializes ``agentic-assets/mcp/<name>/mcp.json`` NESTED under this
        agent's folder (because ``parent_type_id`` names it) and mints the v4
        into the folder's identity capsule. Hand-writing the file instead would
        need a root-scoped reindex to get parented — ``reindex_paths`` is
        resolution-only and would leave the asset orphaned.
        """
        from flow_sdk.builtin.agentic_process.cli_drivers import get_driver  # noqa: PLC0415
        from flow_sdk.builtin.mcp import Mcp  # noqa: PLC0415

        # Rendering is the validation: refuse a spec this agent's harness cannot
        # express (a dotted name under codex) at author time, not at spawn.
        get_driver(driver_key(self.worker_type)).prepare_process_mcp([spec])

        existing = {asset.name: asset for asset in await self.mcp_assets()}
        current = existing.get(spec.name)
        patch = spec.model_dump()
        # Compare the AUTHORED fields, not ``to_spec()``: that is the LAUNCH
        # payload, and for a bundled server it carries a resolved absolute path
        # in ``args`` that no incoming spec has — so the round-trip could never
        # be equal and every add re-saved.
        if current is not None and all(getattr(current, key, None) == value for key, value in patch.items()):
            return False

        # Mechanical: ``Mcp``'s field names ARE ``McpSpec``'s (enforced at
        # registration by ``SchemaRegistry.check_asset_spec``), so a field added
        # to the spec cannot silently stop being persisted here.
        row = current or Mcp(parent_type_id=str(self.typeid))
        for field, value in patch.items():
            setattr(row, field, value)
        await row.save(notify=False)
        return True

    async def remove_mcp(self, name: str) -> bool:
        """Detach one MCP server by name; return whether it changed."""
        for asset in await self.mcp_assets():
            if asset.name == name:
                await asset.delete()
                return True
        return False

    async def attach_declared_mcp_servers(self) -> int:
        """Materialize the declared ``mcp_servers`` ids as attached assets.

        The bridge between the two layers: ``mcp_servers`` is the AUTHORED
        intent (ids the editor writes into ``agent.json``, pointing at Mcp assets
        that typically live in the project, not under this agent), while
        ``mcp_assets()`` is the structural attachment a launch actually reads.
        This walks the first and produces the second. Returns how many
        attachments changed.

        Called from ``Deployment.create_process`` so the copy onto the process
        sees them. Idempotent — ``add_mcp`` answers False when the row already
        matches, so re-launching an unchanged agent writes nothing.

        A declared id that no longer resolves is SKIPPED with a warning rather
        than raised: a dangling reference must not make an agent unlaunchable,
        and the list is authored by a UI that can outlive the asset it named.

        ``entrypoint`` is deliberately CLEARED on the way through. ``to_spec()``
        has already resolved a bundled server's entrypoint into an absolute path
        in ``args``, so the attached copy is a plain command that runs the
        ORIGINAL asset's code. Carrying the entrypoint across instead would
        break it twice over: the nested row would append its own folder's path a
        second time, and ``save`` would scaffold a fresh hello-world
        ``server.py`` beside it — so the agent would launch a template, not the
        server the user wrote.
        """
        from flow_sdk.builtin.mcp import Mcp  # noqa: PLC0415

        # A shipped agent's folder is product source (a checkout, or site-packages):
        # a launch never writes there. Its servers ship nested in the folder already.
        if self.shipped:
            return 0

        changed = 0
        for declared in self.mcp_servers or []:
            # Coerced here, not trusted: the field validates on CONSTRUCTION
            # (a row read back from disk holds TypeIds), but ``Agent`` does not
            # set ``validate_assignment``, so an in-memory ``agent.mcp_servers =
            # [...]`` leaves plain strings behind. Both shapes reach this loop.
            try:
                ref = declared if isinstance(declared, TypeId) else TypeId(str(declared))
            except ValueError:
                logger.warning("agent %s declares an unparseable MCP id %r — skipped", self.name, declared)
                continue
            row = await Mcp.get_by_id(ref.id) if ref.id else None
            if row is None:
                logger.warning("agent %s declares MCP %s, which does not resolve — skipped", self.name, ref)
                continue
            spec = row.to_spec().model_copy(update={"entrypoint": ""})
            if await self.add_mcp(spec):
                changed += 1
        return changed

    # ── running this agent ────────────────────────────────────────────────
    # The Python surface. ``run_action`` / ``use_action`` are thin HTTP wrappers
    # over these; before, the only Python path from an agent to a process was
    # ``await (await agent.local_deployment()).create_process(...)``.
    #
    # ``deployment`` defaults to the LOCAL placement. It is a parameter rather
    # than always-resolved so a caller that already holds the deployment (the
    # HTTP actions, which put its id in their response) resolves it once.

    async def create_process(
        self, prompt: str = "", *, deployment: "Deployment | None" = None, **options
    ) -> "AgenticProcess":
        """This agent as a process. NOT saved, NOT started.

        The primitive — every field the agent declares (worker, model,
        permissions, system prompt, dirs, MCP servers) comes from the Agent;
        only per-run concerns are passed through.
        """
        target = deployment or await self.local_deployment()
        return await target.create_process(prompt, **options)

    async def launch(
        self,
        prompt: str,
        *,
        deployment: "Deployment | None" = None,
        wait: bool = False,
        input: Any = None,
        output_spec: Any = None,
        **options,
    ) -> "PromptResult":
        """``create_process`` + save + run the first turn — a ``PromptResult``
        whose ``executor`` names the process. Never raises for an outcome.

        ``input`` / ``output_spec``: typed folder I/O, as ``AgenticProcess.run`` — a DataSpec saved for
        the run to read, and the DataSpec it must write back (``value``, with ``wait=True``). Omitted,
        the agent's declared ``input`` / ``output`` apply.

        Goes through ``dispatch_agent_run`` rather than ``Deployment.launch``
        directly: that function owns the run lifecycle events and the refusal to
        silently run a remotely-placed agent here. Routing them through this verb
        means a Python caller gets both, not just the HTTP one.
        """
        from flow_sdk.builtin.agent_run import dispatch_agent_run  # noqa: PLC0415

        target = deployment or await self.local_deployment()
        return await dispatch_agent_run(target, prompt, wait=wait, input=input, output_spec=output_spec, **options)

    async def fresh(self) -> "Agent":
        """This agent as its folder defines it NOW — re-parsed when the files changed since the
        last index, else ``self``.

        The folder IS the definition and people edit it by hand (or through agent-builder), while
        a row is only re-read on an HTTP GET. The paths that load an agent from its ROW in order to
        launch it — the ``use`` / ``run`` actions and auto-launch — call this first; otherwise a
        new chat started the old worker and the old prompt. A caller holding its own Agent object
        launches that object as given: the primitives never swap it for the disk.
        """
        if await self.check_and_refresh_record():
            return await Agent.get_by_id(self.id) or self
        return self

    async def use(
        self,
        project_id: str | None = None,
        *,
        deployment: "Deployment | None" = None,
        owner=None,
        auto_prompt: bool = False,
        launch_surface: str | None = None,
        start: SessionStartSpec | None = None,
        worker_type: str | None = None,
        workdir: str | None = None,
    ) -> "AgenticProcess":
        """Open a session AS this agent — saved, visible, no turn started.

        ``start`` is the task a button gave the session (``SessionStartSpec``), on a local deployment.

        ``owner`` is the human opening it, recorded on the process row; a
        remote ``deployment`` opens through the hub (``Deployment.use``).

        ``auto_prompt=True`` queues (never sends) the agent's auto prompt as the
        first turn, on a local deployment only; the caller starts it once the
        session is set up (the UI's ``prepareAgentSession``, or ``process.submit()``).

        ``launch_surface`` is the opener's surface (``"app"`` from the Flowpad app),
        recorded in ``context_data`` for the ``COMMON_UI`` system-prompt layer.

        ``worker_type`` is the person's own choice of worker for this session, on a local
        deployment; an agent that enforces its worker keeps it.

        ``workdir`` is the folder it runs in when that is not its project's, on a local deployment.
        """
        target = deployment or await self.local_deployment()
        options = start.options() if start else {}
        if workdir:
            options["workdir"] = workdir
        process = await target.use(
            project_id=project_id, owner=owner, launch_surface=launch_surface, worker_type=worker_type, **options
        )
        prompt = self.auto_prompt_text
        if auto_prompt and prompt and target.is_local:
            # Straight into the queue: the ``enqueue`` action would also start a
            # drain, running turn 1 before the caller embeds its layers.
            process.queue.enqueue(prompt, source="auto_prompt")
        if target.is_local:
            try:
                plan = await self._open_auto_tabs(process)
                # Behind the landing: an op that repairs a dead server takes minutes.
                start_auto_open(process, plan)
            except Exception:  # noqa: BLE001 -- a tab that cannot open never fails the session
                logger.warning("auto_open for agent %s failed", self.id, exc_info=True)
        return process

    async def resume(self, process: "AgenticProcess") -> None:
        """Opening the agent again lands on its last chat: it goes on with the agent as defined now, and
        ``auto_open`` is re-applied there, opening only what is not open yet and never moving what the
        session shows. Runs nothing (ops and wizards ran when the session started)."""
        await self._bring_up_to_date(process)
        try:
            await self._open_auto_tabs(process)
        except Exception:  # noqa: BLE001 -- a tab that cannot open never fails the resume
            logger.warning("auto_open on resume for agent %s failed", self.id, exc_info=True)

    async def _bring_up_to_date(self, process: "AgenticProcess") -> None:
        """Bring a chat with this agent on this computer to its definition now (``TurnEngine.follow_definition``).
        A turn that is running keeps the one it started with: its end writes the row it holds."""
        from flow_sdk.builtin.agent_run import keep_choices  # noqa: PLC0415
        from flow_sdk.builtin.agent_serve import TurnEngine  # noqa: PLC0415
        from flow_sdk.builtin.agentic_process.status_predicates import is_turn_busy  # noqa: PLC0415

        placed = await Deployment.get_by_id(process.deployment_id) if process.deployment_id else None
        placed = placed or await self.local_deployment()
        if not placed.is_local or is_turn_busy(process):
            return
        before = process.model_copy()
        if await TurnEngine(self, placed).follow_definition(process):
            # The person's own chat: a folder they added to it stays, and so does what they switched in it.
            process.additional_dirs = list(
                dict.fromkeys([*(process.additional_dirs or []), *(before.additional_dirs or [])])
            )
            keep_choices(process, before)
            await process.save()

    async def _open_auto_tabs(self, process: "AgenticProcess") -> AutoOpenPlan:
        """Opens the pages this agent starts with, beside ``process``: nobody clicked them."""
        plan = await self.auto_open_plan()
        with caused_by(actor="system", trigger="auto_open", source=str(self.typeid)):
            await open_auto_tabs(process, await self.auto_open_tabs(plan.places))
        return plan

    async def auto_open_plan(self) -> AutoOpenPlan:
        """``auto_open`` resolved: an op or a wizard is looked up in this agent's own
        project and its direct context folders — never another project's."""
        if not self.auto_open:
            return AutoOpenPlan()
        from flow_sdk.builtin.project import Project  # noqa: PLC0415

        project = await Project.get_by_id(self.project_id) if getattr(self, "project_id", None) else None
        roots = project.direct_context_roots() if project is not None else []
        return await plan_auto_open(self.auto_open, roots=roots, project=project)

    async def auto_open_tabs(self, places: "list | None" = None) -> "list[AutoOpenTab]":
        """The places to show, rebased onto this machine (``auto_open``'s own when not
        given). A declared file counts only in a project this agent lives in
        (``assets_under_roots``, the auto-launch scoping)."""
        if places is None:
            places = (await self.auto_open_plan()).places
        if not places:
            return []
        from flow_sdk.builtin.project import Project, assets_under_roots  # noqa: PLC0415

        roots: dict[str, str] = {}
        for project_id in project_ids(places):
            project = await Project.get_by_id(project_id)
            if project and project.fs_storage_mount_path and assets_under_roots([self], project.direct_context_roots()):
                roots[project_id] = project.fs_storage_mount_path
        return rebase_auto_open(places, roots=roots)

    @staticmethod
    async def reset_auto_launch(project_id: str, agent_id: str) -> None:
        """Clear ``agent_id``'s once-only mark in ``project_id``, so the next open
        auto-launches it again. Other agents' marks are kept."""
        from flow_sdk.project_device_state import update_project_device_state  # noqa: PLC0415

        async with keyed_loop_lock(_AUTO_LAUNCH_LOCKS, str(project_id)):
            remaining = [i for i in Agent.auto_launched_ids(project_id) if i != str(agent_id)]
            update_project_device_state(project_id, **{_AUTO_LAUNCHED_KEY: remaining})

    @staticmethod
    async def hold_auto_launch(project_id: str, folder: Any) -> None:
        """The agents in ``folder`` came with something nobody pressed Install on: marked as already launched,
        so none opens by itself with the project. Turning ``auto_launch`` on here clears the mark."""
        from flow_sdk.builtin.project import Project, assets_under_roots  # noqa: PLC0415
        from flow_sdk.project_device_state import update_project_device_state  # noqa: PLC0415

        project = await Project.get_by_id(project_id)
        if project is None:
            return
        await project.index_missing_assets("hold_auto_launch", {"agent"}, _launches_on_open, once=False)
        came = assets_under_roots(await Agent.get_all({"match": {"auto_launch": True}}), [str(folder)])
        if not came:
            return
        async with keyed_loop_lock(_AUTO_LAUNCH_LOCKS, str(project_id)):
            marks = {*Agent.auto_launched_ids(project_id), *(agent.id for agent in came)}
            update_project_device_state(project_id, **{_AUTO_LAUNCHED_KEY: sorted(marks)})

    @staticmethod
    def auto_launched_ids(project_id: str) -> list[str]:
        """The project's once-only marks, sorted — what a later open will skip."""
        from flow_sdk.project_device_state import read_project_device_state  # noqa: PLC0415

        return sorted(str(item) for item in read_project_device_state(project_id).get(_AUTO_LAUNCHED_KEY) or [])

    @staticmethod
    async def auto_launch_for(project_id: str, *, launch_surface: str | None = None) -> "AutoLaunchOutcome | None":
        """The one agent to auto-launch when ``project_id`` is opened, launched — or None.

        Candidates: agents rooted in the project or one of its direct context
        folders (``assets_under_roots``, the same scoping journeys use), enabled,
        ``auto_launch`` on, and not yet marked. Every candidate — winner and
        cancelled — is marked ONCE per project (see the ``auto_launch`` field),
        under a per-project lock. The winner is opened with ``use(auto_prompt=True)``,
        so its auto prompt is queued exactly as on any other session; the caller
        starts it (``prepareAgentSession`` drains after the vibe embed).

        The mark is written only once the session actually opened, and the lock
        is held across that open. Marking first was cheaper but wrote off the
        one chance the project had: a ``use()`` that raised — no worker binary,
        no LLM funding, a transient failure — burned the mark anyway, and the
        agent then never auto-launched again on that machine, with no way back
        but ``reset_auto_launch``. Holding the lock keeps the double-open this
        ordering would otherwise allow when two windows open the project at once.
        """
        from flow_sdk.builtin.project import Project, assets_under_roots  # noqa: PLC0415
        from flow_sdk.project_device_state import update_project_device_state  # noqa: PLC0415

        project = await Project.get_by_id(project_id)
        if project is None:
            return None
        roots = project.direct_context_roots()
        await project.index_missing_assets("auto_launch", {"agent"}, _launches_on_open)

        def age_key(agent: "Agent") -> tuple[str, str, str]:
            created = agent.created_date.isoformat() if agent.created_date else ""
            return (created, agent.asset_ref or "", agent.id)

        async with keyed_loop_lock(_AUTO_LAUNCH_LOCKS, str(project_id)):
            done = set(Agent.auto_launched_ids(project_id))
            flagged = await Agent.get_all({"match": {"auto_launch": True, "enabled": True}})
            candidates = assets_under_roots([agent for agent in flagged if agent.id not in done], roots)
            if not candidates:
                return None
            candidates.sort(key=age_key)
            winner, cancelled = candidates[0], candidates[1:]

            launched = await winner.fresh()
            process = await launched.use(project_id=project_id, auto_prompt=True, launch_surface=launch_surface)
            update_project_device_state(
                project_id, **{_AUTO_LAUNCHED_KEY: sorted(done | {agent.id for agent in candidates})}
            )

        # The queueing itself is done by ``use`` above.
        prompt_queued = bool(launched.auto_prompt_text)
        return AutoLaunchOutcome(agent=winner, process=process, cancelled=cancelled, prompt_queued=prompt_queued)

    def process_messages(self):
        """Scope message processing so each thread reuses one AgenticProcess."""
        from flow_sdk.blocks import _process_messages  # noqa: PLC0415

        return _process_messages(self)

    async def process_message(self, message) -> "PromptResult":
        """Answer one inbound message through this Agent's launch bundle.

        Inside :meth:`process_messages`, repeated thread keys reuse their
        process. Outside a scope this is a self-closing one-shot turn.
        """
        from flow_sdk.blocks import _process_message  # noqa: PLC0415

        return await _process_message(self, message)

    def respond_to(self, source: "MessageBlock"):
        """Answer every request from ``source`` until the context exits."""
        from flow_sdk.blocks import _respond_to  # noqa: PLC0415

        return _respond_to(self, source)

    @classmethod
    async def by_name(cls, name: str) -> "Agent":
        """The agent called *name* — the registry's lookup (this machine's rows, then the
        shipped agents) — or ``LookupError``: a script that names an agent means that one."""
        from flow_sdk.builtin.agent_registry import get_agent  # noqa: PLC0415

        agent = await get_agent(str(name or "").strip())
        if agent is None:
            raise LookupError(
                f"no agent named {name!r} on this machine — check the spelling, or create it: "
                f"`await Agent(name={name!r}, system_prompt=...).save()` or the Agents screen"
            )
        return agent

    # ── deployment ────────────────────────────────────────────────────────

    async def deploy(self, provider: str = "local") -> Deployment:
        """Shortcut: this agent's project deployed on *provider* with this agent as its main agent. Only
        ``local`` is answered here (the project's one local deployment); a cloud deploy is the project's."""
        if provider != "local":
            raise ValueError("a cloud deployment is the project's: Project.deploy(main_agent=agent)")
        project = await self._owning_project()
        # A project-less agent runs on this computer's own deployment, as its main agent.
        deployment = await project.local_deployment(self) if project is not None else await Deployment.this_computer()
        if deployment.assign_main_agent(str(self.typeid)):
            await deployment.save()
        return deployment.with_agent(self)

    async def _owning_project(self):
        from flow_sdk.builtin.project import Project  # noqa: PLC0415

        return await Project.get_by_id(str(self.project_id)) if self.project_id else None

    async def home(self) -> str | None:
        """The folder this agent's own files are relative to — the project whose folder
        holds its definition (``handbook`` for its legal agent), else the repository
        it sits in. ``None`` for an agent with no files (a row-only agent).

        Paths in a system prompt (``docs/legal/guide.md``) mean this folder. When the
        agent runs in ANOTHER project's checkout (``use(project_id=…)``) its working
        directory is that project, so the launch mounts this folder and names it.
        """
        if not self.asset_ref:
            return None
        from flow_sdk.builtin.project import Project  # noqa: PLC0415
        from flow_sdk.fs_store.indexer.roots import deepest_project_id_for_path, load_project_mounts  # noqa: PLC0415
        from flow_sdk.fs_store.path_utils import canonical_posix_path  # noqa: PLC0415
        from flow_sdk.utils.git import find_project_root  # noqa: PLC0415

        try:
            ref = canonical_posix_path(self.asset_ref)
        except OSError:
            return None
        owner = deepest_project_id_for_path(ref, await load_project_mounts())
        project = await Project.get_by_id(owner) if owner else None
        if project is not None and project.fs_storage_mount_path:
            return canonical_posix_path(project.fs_storage_mount_path)
        repo = find_project_root(ref)
        return canonical_posix_path(repo) if repo else None

    async def local_deployment(self) -> Deployment:
        """The deployment a launch of this agent on THIS machine goes through: its project's one local
        deployment (this computer's for a project-less agent), launching this agent."""
        project = await self._owning_project()
        if project is None:
            return (await Deployment.this_computer()).with_agent(self)
        return (await project.local_deployment()).with_agent(self)

    @classmethod
    async def runnable_here(cls) -> list["Agent"]:
        """The agents a rule on this machine may run: enabled, by name. What a picker offers."""
        rows = await cls.get_all({"match": {"enabled": True}})
        return sorted(rows, key=lambda a: (str(a.name or "").casefold(), str(a.id)))

    async def run_locally(self, *, snippet: Optional[str] = None) -> Deployment:
        """Run this agent on this computer: its one local deployment, as a process running its loop.

        Idempotent — the agent has one local deployment; running it again (after a pause) starts the
        same one. The app's supervisor starts the process (``builtin/deployment_process``) and keeps
        it running while the deployment is ``serving``. *snippet* runs that Python file instead of the
        stock loop (``builtin/agent_loop``). Its ``chat`` endpoint — an HTTP message channel — is made
        here.
        """
        from flow_sdk.builtin.agent_serve import answered_sources, ensure_chat_channel, hold_positions  # noqa: PLC0415

        deployment = await self.deploy("local")
        # Everything it runs over exists BEFORE it is marked serving — the supervisor (in the app,
        # another process) acts on `serving`, and must find a deployment that is ready to run.
        await ensure_chat_channel(self, deployment)
        # Its position on each channel it answers is taken NOW: what lands from here on is its to
        # answer, even before its process has made its first pass.
        await hold_positions(deployment, await answered_sources(self, deployment))
        deployment.serving, deployment.snippet = True, snippet
        await deployment.save()
        return deployment

    async def deployments(self) -> list[Deployment]:
        """The deployments this agent is the main agent of."""
        rows = await Deployment.get_all({"match": {"main_agent_id": str(self.typeid)}})
        return [row.with_agent(self) for row in rows]

    # ── publish ───────────────────────────────────────────────────────────

    async def ensure_on_hub(self, actor: TypeId, *, force: bool = False) -> bool:
        """Publish this agent into its project's hub-hosted repository.

        An Agent is not a loose deployment payload. It is an asset inside its
        owning Project, so publication pushes that asset path into the project's
        hub repo and registers it there (``publish_git_asset``); the hub can then
        clone the repository into the sandbox.

        ``remote=True`` without a hub-repo origin is legacy state (the old
        field-only share path, or a GitHub origin). Treat it as unpublished so
        the next deploy repairs the row rather than preserving a deployment that
        cannot load its files (notably ``avatar.png``).
        """
        from flow_sdk.builtin.agent_places import hub_origin  # noqa: PLC0415

        # Published means "in its project's hub repo"; any other origin is
        # republished into the hub repo on the next deploy.
        if self.remote and hub_origin(self) is not None and not force:
            return False

        from flow_sdk.builtin.asset_publishing import (
            owning_project,  # noqa: PLC0415
            publish_git_asset,  # noqa: PLC0415
        )
        from flow_sdk.builtin.readiness import refresh_requirements  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        await refresh_requirements(self)
        project = await owning_project(self)
        if project is not None:
            await project.ensure_on_hub()
        await publish_git_asset(self, actor)
        # Its file does not carry them, and the hub places values on its machines by these names.
        needs = [r.model_dump(mode="json") for r in self.requirements or []]
        await HubProxy.call("PUT", "agent", self.id, payload={"requirements": needs})
        return True

    @action.post(action_name="publish")
    async def publish_action(self):
        """`POST /agent/<id>/publish` — commit, push, and register this agent."""
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        request_info = get_current_request_info()
        actor = request_info.someone_typeid if request_info else None
        if not actor:
            return ApiFailResponse(message="publish requires an authenticated user", status_code=401)
        body = await self._body()
        try:
            # ``force``: publish the current definition even when already on the
            # hub — the header's "Publish N changes". Without it this stays the
            # idempotent first-publish deploy relies on.
            published = await self.ensure_on_hub(actor, force=bool(body.get("force")))
        except Exception as exc:
            return ApiFailResponse(message=f"publish failed: {exc}")
        return ApiSuccessResponse(data={"agent_id": self.id, "published": published, "already_on_hub": not published})

    @action.post(action_name="publish_for_sharing")
    async def publish_for_sharing_action(self):
        """`POST /agent/<id>/publish_for_sharing {commit_changes}` — before this agent's project is shared for it:
        publish the project as it is here now, this agent in it, and let its members clone that copy."""
        from flow_sdk.app.actions.share_action import (  # noqa: PLC0415
            LOCAL_MODE_SHARE_MESSAGE,
            _local_mode_share_blocked,
        )
        from flow_sdk.assets.git_publish import AssetPublishError  # noqa: PLC0415
        from flow_sdk.builtin.asset_publishing import owning_project  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        if _local_mode_share_blocked():  # before anything is committed or pushed
            return ApiFailResponse(message=LOCAL_MODE_SHARE_MESSAGE, status_code=403)
        request_info = get_current_request_info()
        actor = request_info.someone_typeid if request_info else None
        project = await owning_project(self)
        if project is None or project.system:
            return ApiFailResponse(message="This agent is in no project that can be shared", status_code=409)
        body = await self._body()
        try:
            await project.publish_current(actor, agent=self, commit_changes=bool(body.get("commit_changes")))
            await project.serve_files_from_hub()
        except AssetPublishError as exc:
            data = {"code": str(exc.code), **exc.data}
            return ApiFailResponse(message=exc.actionable, status_code=exc.status_code, data=data)
        except HubError as exc:
            return exc.fail_response("Could not publish the project")
        return ApiSuccessResponse(data={"project_id": str(project.id)})

    # ── its project ───────────────────────────────────────────────────────

    async def _resolve_scope_project(self):
        """The project whose ``agentic-assets/agent/`` holds a new agent: the project a request names, else the
        row's own -- code outside a project request (a block, another action) still creates it where a deploy
        can publish it. A system project is the SDK's read-only tree: never written into."""
        scoped = await super()._resolve_scope_project()
        if scoped is not None or self.exist_in_db or not self.project_id:
            return scoped
        from flow_sdk.builtin.project import Project  # noqa: PLC0415

        project = await Project.get_by_id(str(self.project_id))
        return None if project is None or project.system else project

    async def move_to_project(self, project_id: str) -> None:
        """Move this project-less agent into a project, its channels with it: a deploy publishes the agent's
        project, so an agent in the user scope has nowhere to go, and a channel left there would not reach
        the machine. Rows keep their ids (each document carries its own). Refused, with nothing moved, when
        the agent has a project or the target already holds one of the names."""
        import asyncio  # noqa: PLC0415
        import shutil  # noqa: PLC0415
        from pathlib import Path  # noqa: PLC0415

        from flow_sdk.assets.placement import AGENTIC_ASSETS_DIR  # noqa: PLC0415
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
        from flow_sdk.builtin.project import Project  # noqa: PLC0415
        from flow_sdk.fs_store import FSRecord  # noqa: PLC0415

        if self.project_id:
            raise ValueError(f"{self.name!r} already belongs to a project")
        project = await Project.get_by_id(project_id)
        if project is None or project.system or not project.fs_storage_mount_path:
            raise ValueError("that project cannot hold an agent")
        if not Path(self.asset_ref or "").is_dir():
            raise ValueError(f"{self.name!r} has no folder on this computer")
        channels = [s for s in await DataSource.find_owned(self.typeid) if s.asset_ref and not s.project_id]
        moves = []
        for asset in (self, *channels):
            source = Path(asset.asset_ref)
            target = Path(project.fs_storage_mount_path) / AGENTIC_ASSETS_DIR / asset.type / source.name
            if target.exists():
                raise ValueError(f"{project.name!r} already has a {asset.type} named {source.name!r}")
            moves.append((asset, source, target))
        for asset, source, target in moves:
            target.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(shutil.move, str(source), str(target))
            # A save writes where the shadow says the asset is: left as it was, it would rebuild the old folder.
            FSRecord.load(asset.type, asset.id).save_metadata({"asset_ref": str(target)})
            asset.asset_ref, asset.project_id = str(target), str(project.id)
            await asset.save()

    @action.get(action_name="deploy_defaults")
    async def deploy_defaults_action(self):
        """`GET /agent/<id>/deploy_defaults` — the environment a deploy dialog starts on, and the ones to offer."""
        from flow_sdk.builtin.cloud_deploy import DEFAULT_CLOUD_ENVIRONMENT, default_cloud_environment  # noqa: PLC0415
        from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

        placed = await self.deployments()
        used = [row.environment for row in placed if row.environment and not row.is_local]
        return ApiSuccessResponse(
            data={
                "environment": default_cloud_environment(),
                "environments": sorted({DEFAULT_CLOUD_ENVIRONMENT, "staging", *used}),
            }
        )

    @action.post(action_name="move_to_project")
    async def move_to_project_action(self):
        """`POST /agent/<id>/move_to_project {project_id}` — what the deploy dialog offers a project-less agent."""
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        try:
            await self.move_to_project(str((await self._body()).get("project_id") or ""))
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"project_id": self.project_id})

    # ── requirements and readiness ────────────────────────────────────────

    @action.get(action_name="requirements")
    async def requirements_action(self):
        """`GET /agent/<id>/requirements` — what this agent needs to run anywhere. Names only."""
        from flow_sdk.builtin.readiness import requirements  # noqa: PLC0415
        from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

        return ApiSuccessResponse(data=[r.model_dump(mode="json") for r in await requirements(self)])

    @action.get(action_name="readiness")
    async def readiness_action(self):
        """`GET /agent/<id>/readiness?deployment_id=` — does that deployment (default: this computer)
        satisfy each requirement? Names only."""
        from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415
        from flow_sdk.builtin.readiness import readiness  # noqa: PLC0415
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        request_info = get_current_request_info()
        try:
            deployment = await Deployment.resolve(
                (request_info.get_param("deployment_id") if request_info else None) or ""
            )
        except LookupError as e:
            return ApiFailResponse(message=str(e), status_code=404)
        return ApiSuccessResponse(data=(await readiness(self, deployment)).model_dump(mode="json"))

    async def delete(self):
        """Delete the agent with its mailbox: nobody is left to answer the address, so it is
        released on the Hub, and the local source that polled it goes too — otherwise the
        project keeps listing a channel of an agent that no longer exists."""
        from flow_sdk.builtin.agent_mailbox import email_source_for_agent  # noqa: PLC0415
        from flow_sdk.core.entity.entity_model import _MIRROR_DELETE  # noqa: PLC0415

        if not _MIRROR_DELETE.get():  # a mirror of the Hub's own delete: the Hub already let go
            mailbox = await AgentMailbox.for_agent(self)
            if mailbox is not None:
                await mailbox.release()  # before the row goes: a Hub refusal keeps the agent whole
        source = await email_source_for_agent(self.id)
        result = await super().delete()
        if source is not None:
            await source.delete()
        return result

    @computed_field
    @property
    def shipped(self) -> bool:
        """Ships inside an SDK system project — one of Flowpad's own agents, not the person's.

        Systemness is a property of the LOCATION (``config.is_system_project_path``), so
        walk up from the bundle — same rule as ``Wizard.shipped``. Not the base entity's
        ``system`` flag, which a shipped agent's row may not carry.
        """
        from pathlib import Path  # noqa: PLC0415

        from flow_sdk.config import is_system_project_path  # noqa: PLC0415

        if not self.asset_ref:
            return False
        return any(is_system_project_path(p) for p in Path(self.asset_ref).parents)

    # ── the mailbox ───────────────────────────────────────────────────────

    @property
    def mailbox(self) -> AgentMailbox | None:
        """The mailbox projection resolved for this Agent in this SDK process.

        A plain accessor. It is ``None`` until something resolves one —
        :meth:`allocate_mailbox`, or ``AgentMailbox.for_agent(self)`` — because an
        Agent that was never given a mailbox does not have one, and a property
        that silently reached the Hub would make every attribute read a network
        call.
        """
        return self._mailbox

    async def allocate_mailbox(self, **options) -> AgentMailbox:
        """Give this Agent a mailbox, or hand back the one it already has.

        The Agent's whole mail surface, beside :attr:`mailbox`. See
        :meth:`AgentMailbox.allocate` for the contract; everything afterwards is
        the mailbox's own.
        """
        return await AgentMailbox.allocate(self, **options)

    async def channels(self) -> "list[DataSource]":
        """Every message channel this agent owns — a source on a channel whose driver can send."""
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
        from flow_sdk.stream_inbox.agent_scope import is_message_source  # noqa: PLC0415

        return [s for s in await DataSource.find_owned(self.typeid) if is_message_source(s)]

    async def channel(self, kind: str) -> "DataSource":
        """This agent's one channel of *kind* (``"whatsapp"``, ``"telegram"``, ``"email"``, …).

        Raises rather than picking: none means the agent is not on that channel, and
        two (say, two WhatsApp numbers) is a choice the caller makes over
        :meth:`channels`, never one made here by row order.
        """
        kind = str(kind or "").strip()
        found = [s for s in await self.channels() if (s.channel or "").strip() == kind]
        if len(found) != 1:
            raise LookupError(f"{self.name or self.id} has {len(found)} {kind!r} channels; expected one")
        return found[0]

    @action.get(action_name="mailbox_state")
    @_mailbox_failures("load the mailbox")
    async def mailbox_state_action(self):
        """Browser projection of the mailbox and its local DataSource.

        The one action that reconciles: it is the only one that may find no
        mailbox at all, so it goes through ``state_for_agent`` rather than
        rendering a mailbox it already holds.
        """
        return ApiSuccessResponse(data=await AgentMailbox.state_for_agent(self))

    @action.get(action_name="channels_block")
    async def channels_block_action(self):
        """`GET /agent/<id>/channels_block` — ``{"text"}``: what this agent is told about its built-in email,
        exactly as its launches add it (read-only; Flowpad writes it). ``""`` without one."""
        from flow_sdk.builtin.agent_mailbox import channels_block  # noqa: PLC0415

        return ApiSuccessResponse(data={"text": await channels_block(str(self.id))})

    @action.get(action_name="channels")
    async def channels_action(self):
        """`GET /agent/<id>/channels` — what this agent is wired to on the hub: ``{deployments, people, webhooks,
        connections}``. The hub answers for a published agent (``remote``); one only this desktop holds is wired to
        nothing there, so every list is empty. A published agent reaches here only when the hub can't be asked.
        """
        if self.remote:
            return ApiFailResponse(message="Sign in to the hub to see this agent's channels", status_code=409)
        return ApiSuccessResponse(data={"deployments": [], "people": [], "webhooks": [], "connections": []})

    @action.post(action_name="allocate_mailbox")
    @_mailbox_failures("allocate a mailbox")
    async def allocate_mailbox_action(self):
        """`POST /agent/<id>/allocate_mailbox` — allocate (or adopt) the mailbox.

        Declares NO parameters: the body goes straight to ``allocate_mailbox`` as keyword arguments.
        (An annotated parameter is bound by its annotation, which needs this module to stay without
        ``from __future__ import annotations`` — see ``deploy_action``.)
        """
        request_info = get_current_request_info()
        if not request_info or not request_info.someone_typeid:
            return ApiFailResponse(message="Authentication required", status_code=401)
        body = await request_info.get_post_data() or {}
        mailbox = await self.allocate_mailbox(**body)
        return ApiSuccessResponse(data=await mailbox.state())

    @action.post(action_name="disable_mailbox")
    @_mailbox_failures("disable the mailbox")
    async def disable_mailbox_action(self):
        """Pause the mailbox and its local source without releasing the address."""
        request_info = get_current_request_info()
        if await request_info.get_post_data() if request_info else False:
            return ApiFailResponse(message="disable_mailbox does not accept settings", status_code=400)
        mailbox = await AgentMailbox.for_agent(self)
        if mailbox is None:
            return ApiFailResponse(message="this agent has no mailbox", status_code=404)
        await mailbox.disable()
        return ApiSuccessResponse(data=await mailbox.state())

    @action.post(action_name="configure_mailbox")
    @_mailbox_failures("configure the mailbox")
    async def configure_mailbox_action(self):
        """Update the mailbox's policy and the paired DataSource cadence.

        Only the LOCAL half is validated here. ``allowed_senders`` and
        ``filters`` belong to the Hub, which validates and normalizes them and
        answers with a usable reason — restating its rules here would give two
        places to keep in step and one of them would drift.
        """
        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else {}) or {}
        from flow_sdk.builtin.agent_mailbox import POLICY_LISTS, POLICY_SWITCHES  # noqa: PLC0415

        unknown = sorted(set(body) - {*POLICY_LISTS, *POLICY_SWITCHES, "filters", "poll_interval_seconds"})
        if unknown:  # said here, before any Hub round trip
            return ApiFailResponse(message=f"unknown mailbox setting(s): {', '.join(unknown)}", status_code=400)
        interval = body.get("poll_interval_seconds")
        if interval is not None:
            if isinstance(interval, bool):
                return ApiFailResponse(message="poll_interval_seconds must be an integer")
            try:
                interval = int(interval)
            except (TypeError, ValueError):
                return ApiFailResponse(message="poll_interval_seconds must be an integer")
        mailbox = await AgentMailbox.for_agent(self)
        if mailbox is None:
            return ApiFailResponse(message="this agent has no mailbox", status_code=404)
        return ApiSuccessResponse(
            data=await mailbox.configure(
                filters=body.get("filters"),
                poll_interval_seconds=interval,
                **{name: body.get(name) for name in (*POLICY_LISTS, *POLICY_SWITCHES)},
            )
        )

    @action.post(action_name="release_mailbox")
    @_mailbox_failures("release the mailbox")
    async def release_mailbox_action(self):
        """Release the address for good. Distinct from disabling, on purpose."""
        request_info = get_current_request_info()
        if not request_info or not request_info.someone_typeid:
            return ApiFailResponse(message="Authentication required", status_code=401)
        mailbox = await AgentMailbox.for_agent(self)
        released = await mailbox.release() if mailbox is not None else False
        return ApiSuccessResponse(data={"agent_id": self.id, "released": released})

    @action.get(action_name="stream_inbox_scope")
    async def stream_inbox_scope_action(self):
        """IDs admitted to this Agent's local Stream Inbox and Conversation views.

        About the Agent's own views, not about the mailbox — which is why it
        stays here while every mailbox verb moved.
        """
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415
        from flow_sdk.stream_inbox.agent_scope import (  # noqa: PLC0415
            AgentStreamInboxScopeError,
            resolve_agent_stream_inbox_scope,
        )

        try:
            scope = await resolve_agent_stream_inbox_scope(self.id)
            return ApiSuccessResponse(data=scope.as_dict())
        except AgentStreamInboxScopeError as exc:
            return ApiFailResponse(message=str(exc), status_code=exc.status_code)

    # ── deploy to the cloud ───────────────────────────────────────────────

    async def webhook_specs(self) -> list["DeploymentWebhookSpec"]:
        """One hub webhook per driver among this agent's sources that takes provider pushes (its manifest's
        ``webhook``): named by the driver, its URL stored and placed as the driver's URL variable."""
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
        from flow_sdk.builtin.source_requirements import driver_of  # noqa: PLC0415
        from flow_sdk.schema.data_spec.webhook_spec import WEBHOOK_ROUTE, DeploymentWebhookSpec  # noqa: PLC0415

        specs: dict[str, DeploymentWebhookSpec] = {}
        for provider in dict.fromkeys(str(s.provider or "") for s in await DataSource.find_owned(self.typeid)):
            driver = await driver_of(provider)
            if driver is None or driver.webhook is None:
                continue
            hook = driver.webhook
            specs[provider] = DeploymentWebhookSpec(
                name=provider,
                var=driver.auth.vars[hook.url_var],
                path=WEBHOOK_ROUTE.format(name=provider),
                methods=list(hook.methods),
                required_headers=list(hook.required_headers),
            )
        return list(specs.values())

    async def hub_desks(self) -> list[str]:
        """The hub help desks this agent's sources read (their driver's ``hub_desk`` config key), by project id."""
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
        from flow_sdk.builtin.source_requirements import driver_of  # noqa: PLC0415

        desks: list[str] = []
        for source in await DataSource.find_owned(self.typeid):
            driver = await driver_of(str(source.provider or ""))
            entry = (source.config or {}).get(driver.hub_desk) if driver is not None and driver.hub_desk else None
            desks.append(str((entry.get("id") if isinstance(entry, dict) else entry) or "").strip())
        return list(dict.fromkeys(d for d in desks if d))

    # ── the run verb (HTTP) ───────────────────────────────────────────────

    @action.post(action_name="run")
    async def run_action(self):
        """Run this agent once. `POST /agent/<id>/run  {"prompt": "..."}`

        The UI's entry point. Deliberately a command that ACKNOWLEDGES rather
        than a bare bus emission: the caller needs the process to navigate to
        (the answer's ``executor``), and a fire-and-forget emit with no
        registered handler would be a silent no-op. The lifecycle is emitted as node-addressed events
        alongside — see ``agent_run.dispatch_agent_run``, which owns the
        local/remote routing.
        """
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        prompt = str((body or {}).get("prompt") or "").strip()
        if not prompt:
            return ApiFailResponse(message="prompt is required")

        # Every outcome — disabled here, placed remotely, busy, accepted — is the
        # launch's own answer, and the body of every response is that answer
        # (``executor`` names the process to navigate to). Only ``busy`` is 409.
        agent = await self.fresh()
        answer = await agent.launch(prompt, deployment=await agent.local_deployment())
        payload = answer.model_dump(mode="json")
        if answer.busy:
            return ApiFailResponse(message=answer.detail, status_code=409, data=payload)
        return ApiSuccessResponse(data=payload)

    @action.post(action_name="ask")
    async def ask_action(self):
        """`POST /agent/<id>/ask {"text", "conversation_id"?, "message_id"?}` → `{answer, conversation_id}` — one message to
        this agent and its reply.

        What a hub uses to talk to the agent it placed on this machine (a person's WhatsApp message, routed
        to their own box): the message goes onto the agent's own ``chat`` channel and is answered by the
        same loop that answers every channel here — started when it is not serving. ``conversation_id``
        continues a conversation (one per person). No reply in time is a 504 naming the conversation."""
        import json  # noqa: PLC0415

        from flow_sdk.builtin.agent_serve import CHAT  # noqa: PLC0415
        from flow_sdk.builtin.service_endpoint import ServiceEndpoint  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415
        from flow_sdk.server.routes import service_channel  # noqa: PLC0415

        body = await self._body()
        text = str(body.get("text") or "").strip()
        if not text:
            return ApiFailResponse(message="text is required", status_code=400)
        agent = await self.fresh()
        if not agent.enabled:
            return ApiFailResponse(message=f"agent {agent.name!r} is disabled", status_code=409)
        from flow_sdk.builtin import deployment_process  # noqa: PLC0415

        deployment = await agent.local_deployment()
        if not (deployment.serving and deployment_process.alive(deployment)):
            deployment = await agent.run_locally()
        endpoint = await ServiceEndpoint.find_existing(str(deployment.typeid), CHAT)
        if endpoint is None:
            return ApiFailResponse(message="this agent's chat channel could not be made", status_code=500)
        # ``message_id`` names the caller's message, so asking again (after a 504) waits on the SAME
        # message and its reply -- a fresh copy would be a second turn, answered twice or refused.
        metadata = {"conversation_id": str(body.get("conversation_id") or "")}
        if str(body.get("message_id") or "").strip():
            metadata["message_id"] = str(body["message_id"]).strip()
        request = {"messages": [{"role": "user", "content": text}], "metadata": metadata}
        outcome = await service_channel.ask(endpoint, "hub", request)
        if not isinstance(outcome, tuple):
            detail = json.loads(bytes(outcome.body) or b"{}").get("error") or {}
            return ApiFailResponse(
                message=detail.get("message") or "no answer", status_code=outcome.status_code, data=detail
            )
        completion, conversation_id = outcome
        answer = ((completion.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        return ApiSuccessResponse(data={"answer": answer, "conversation_id": conversation_id})

    # ── places (HTTP) — see ``agent_places`` ──────────────────────────────

    @staticmethod
    async def _body() -> dict:
        request_info = get_current_request_info()
        return (await request_info.get_post_data() if request_info else None) or {}

    @staticmethod
    async def _place_answer(run) -> "ApiSuccessResponse | ApiFailResponse":
        """One envelope for the place verbs: a caller error keeps its status code."""
        from flow_sdk.builtin.agent_schedule import ScheduleError  # noqa: PLC0415

        try:
            return ApiSuccessResponse(data=await run())
        except ScheduleError as exc:
            return ApiFailResponse(message=str(exc), status_code=exc.status_code)

    @action.get(action_name="places")
    async def places_action(self):
        """`GET /agent/<id>/places` — this computer first, then every cloud place, with
        each place's overrides, whether it is enabled, schedule count and whether it answers email."""
        from flow_sdk.builtin import agent_places  # noqa: PLC0415

        async def run():
            # Local now, the hub's list in the background: a change lands as ``deployment.synced``.
            if self.project_id:
                Deployment.reconcile_soon(f"project-{self.project_id}")
            rows = await agent_places.list_places(self)
            return [{**row, "deployment": row["deployment"].model_dump(mode="json")} for row in rows]

        return await self._place_answer(run)

    @action.post(action_name="set_place_override")
    async def set_place_override_action(self):
        """`POST /agent/<id>/set_place_override {deployment_id, field, value}` — `value: null` resets."""
        from flow_sdk.builtin import agent_places  # noqa: PLC0415

        body = await self._body()
        return await self._place_answer(
            lambda: agent_places.set_place_override(
                self, str(body.get("deployment_id") or ""), str(body.get("field") or ""), body.get("value")
            )
        )

    @action.post(action_name="place_action")
    async def place_action(self):
        """`POST /agent/<id>/place_action {deployment_id, op, trigger_id}` — `run_now` a schedule
        on a CLOUD place, through the hub, which alone reaches the machine."""
        from flow_sdk.builtin import agent_places  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
        from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind  # noqa: PLC0415

        body = await self._body()

        async def relay():
            deployment = await agent_places._require_place(self, str(body.get("deployment_id") or ""))
            if deployment.is_local:
                raise agent_places.PlaceError(
                    "this computer's place actions run here, not through the hub", status_code=409
                )
            payload = {
                "deployment_id": deployment.id,
                "op": str(body.get("op") or ""),
                "trigger_id": str(body.get("trigger_id") or ""),
            }
            try:
                data = await HubProxy.call("POST", self.get_type(), self.id, "place_action", payload=payload)
            except HubError as exc:
                if exc.kind is HubFailureKind.NOT_CONFIGURED:
                    raise agent_places.PlaceError(
                        "cloud login required to reach a cloud machine", status_code=401
                    ) from exc
                raise agent_places.PlaceError(f"the hub refused: {exc}", status_code=502) from exc
            return data

        return await self._place_answer(relay)

    @action.get(action_name="auto_launch_state")
    async def auto_launch_state_action(self):
        """`GET /agent/<id>/auto_launch_state` — ``{"launched": bool | None}``.

        Whether this agent already auto-launched in its OWN project; ``None`` when it
        has no project. A project that picks the agent up through a context folder
        keeps its mark under that project, which this does not look at.
        """
        from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

        launched = self.id in Agent.auto_launched_ids(self.project_id) if self.project_id else None
        return ApiSuccessResponse(data={"launched": launched})

    @action.get(action_name="assistant_skill_catalog")
    async def assistant_skill_catalog_action(self):
        """`GET /agent/<id>/assistant_skill_catalog` — ``[{name, description}]``, the Flowpad
        Assistant's skills this agent may pick for ``assistant_skills``."""
        import asyncio  # noqa: PLC0415

        from flow_sdk.builtin.agentic_process.assistant_view import skill_catalog  # noqa: PLC0415
        from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

        return ApiSuccessResponse(data=await asyncio.to_thread(skill_catalog))

    @action.post(action_name="reset_auto_launch")
    async def reset_auto_launch_action(self):
        """`POST /agent/<id>/reset_auto_launch` — let this agent auto-launch again on its project's next open."""
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        if not self.project_id:
            return ApiFailResponse(message="this agent is not in a project", status_code=400)
        await Agent.reset_auto_launch(self.project_id, self.id)
        return ApiSuccessResponse()

    @action.get(action_name="version")
    async def version_action(self):
        """`GET /agent/<id>/version` — published commit and pending changes on this computer."""
        import asyncio  # noqa: PLC0415

        from flow_sdk.builtin import agent_places  # noqa: PLC0415

        return await self._place_answer(lambda: asyncio.to_thread(agent_places.version_state, self))

    # ── schedules: child trigger assets (HTTP) ────────────────────────────

    @action.post(action_name="add_schedule")
    async def add_schedule_action(self):
        """`POST /agent/<id>/add_schedule {name, every, expr, timezone, prompt, enabled, deliver_to?}`
        — write a schedule under this agent; indexed and armed before returning. On a deployment of the agent
        the schedule is made on Flowpad cloud instead (``add_cloud_schedule``)."""
        from flow_sdk.builtin import agent_schedule  # noqa: PLC0415

        body = await self._body()

        async def run():
            return await agent_schedule.add_cloud_schedule(self, body) or await agent_schedule.add_schedule(self, body)

        return await self._place_answer(run)

    @action.post(action_name="update_schedule")
    async def update_schedule_action(self):
        """`POST /agent/<id>/update_schedule {trigger_id, ...fields}` — only the
        fields present change; hand-authored parts of the document survive."""
        from flow_sdk.builtin import agent_schedule  # noqa: PLC0415

        body = await self._body()
        trigger_id = str(body.get("trigger_id") or "")
        return await self._place_answer(lambda: agent_schedule.update_schedule(self, trigger_id, body))

    @action.get(action_name="schedules")
    async def schedules_action(self):
        """`GET /agent/<id>/schedules` — see ``agent_schedule.list_schedules``."""
        from flow_sdk.builtin import agent_schedule  # noqa: PLC0415

        return await self._place_answer(lambda: agent_schedule.list_schedules(self))

    @action.post(action_name="remove_schedule")
    async def remove_schedule_action(self):
        """`POST /agent/<id>/remove_schedule {trigger_id}` — disarm, delete folder and row. On a deployment of
        the agent only what the agent made is cancelled (``remove_deployed_schedule``)."""
        from flow_sdk.builtin import agent_schedule  # noqa: PLC0415

        trigger_id = str((await self._body()).get("trigger_id") or "")

        async def remove():
            if not await agent_schedule.remove_deployed_schedule(self, trigger_id):
                await agent_schedule.remove_schedule(self, trigger_id)
            return {"deleted": True, "trigger_id": trigger_id}

        return await self._place_answer(remove)

    @action.post(action_name="run_schedule")
    async def run_schedule_action(self):
        """`POST /agent/<id>/run_schedule {trigger_id}` — fire one of THIS agent's schedules now.

        The ownership check and the fire are one call, made where the trigger lives:
        the hub's ``place_action`` uses it to "Run now" a cloud place's schedule on its machine.
        """
        from flow_sdk.builtin import agent_schedule  # noqa: PLC0415
        from flow_sdk.builtin.trigger import _fire_schedule_job  # noqa: PLC0415

        body = await self._body()

        async def run():
            trigger = await agent_schedule._owned(self, str(body.get("trigger_id") or ""))
            await _fire_schedule_job(trigger.id)
            return {"status": "fired", "trigger_id": trigger.id}

        return await self._place_answer(run)

    # ── the use verb (HTTP) ───────────────────────────────────────────────

    @action.post(action_name="use")
    async def use_action(self):
        """Open a session as this agent. `POST /agent/<id>/use` → process id.

        No turn is started: the process is created and shown. The optional body
        ``auto_prompt: true`` queues the agent's auto prompt as the first turn
        (see ``Agent.use``); the UI sends it and starts the turn after its
        session setup, and the hub never forwards it to a placement machine.
        Local placement only — same routing rule as ``run``.

        The optional body ``project_id`` names the project the session ACTS IN,
        which is not always the project the agent lives in — see ``Agent.use``
        in the TS SDK for why. Omitted, it falls back to the agent's own project.

        The optional body ``deployment_id`` names ONE exact placement of this
        agent (``Agent.useDeployment`` in the TS SDK). Validated the way the hub
        validates it — this agent's, an agent placement, node-backed — and
        opened through the hub when it is not on this machine. Omitted, the
        local placement is used, as before.

        The optional body ``start`` is what the session starts with beyond the agent
        (``SessionStartSpec``): a Vibe button's name, task, key and page.

        The optional body ``worker_type`` is the person's choice of worker for this session
        (see ``Agent.use``).
        """
        from flow_sdk.api.api_types.identifier import is_valid_entity_id  # noqa: PLC0415
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        project_id = str((body or {}).get("project_id") or "").strip() or None
        deployment_id = str((body or {}).get("deployment_id") or "").strip()
        auto_prompt = (body or {}).get("auto_prompt") is True
        launch_surface = (body or {}).get("launch_surface")
        worker_type = str((body or {}).get("worker_type") or "").strip() or None

        try:
            start = SessionStartSpec.model_validate((body or {}).get("start") or {})
        except ValidationError as exc:
            return ApiFailResponse(message=f"start: {validation_summary(exc)}", status_code=400)

        agent = await self.fresh()
        if deployment_id:
            if not is_valid_entity_id(deployment_id):
                return ApiFailResponse(message="deployment_id must be a UUID v4 or v5", status_code=400)
            deployment = await Deployment.get_by_id(deployment_id)
            if deployment is None or not deployment.is_agent_placement_of(agent):
                return ApiFailResponse(message="agent deployment not found", status_code=404)
            deployment = deployment.with_agent(agent)
        else:
            deployment = await agent.local_deployment()
        owner = request_info.someone_typeid if request_info else None
        try:
            process = await agent.use(
                project_id=project_id,
                deployment=deployment,
                owner=owner,
                auto_prompt=auto_prompt,
                launch_surface=launch_surface,
                start=start,
                worker_type=worker_type,
            )
        except NotImplementedError as exc:
            return ApiFailResponse(message=str(exc))
        except Exception as exc:  # noqa: BLE001 — incl. the disabled-agent refusal from create_process()
            return ApiFailResponse(message=f"use failed: {exc}")
        return ApiSuccessResponse(
            data={
                "process_id": process.id,
                "process_typeid": str(process.typeid),
                "deployment_id": deployment.id,
            }
        )

    @action.post(action_name="resume")
    async def resume_action(self):
        """Go on with one of this agent's sessions (:meth:`resume`). ``POST /agent/<id>/resume``
        with body ``process_id`` — a session of THIS agent, else 404."""
        from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        process_id = str((body or {}).get("process_id") or "").strip()
        agent = await self.fresh()
        process = await AgenticProcess.get_by_id(process_id) if process_id else None
        if process is None or process.target_typeid_str != str(agent.typeid):
            return ApiFailResponse(message="no session of this agent", status_code=404)
        await agent.resume(process)
        return ApiSuccessResponse(data={"process_id": process.id})

    # ── projection into the launch bundle ─────────────────────────────────

    @property
    def auto_prompt_text(self) -> str:
        """The auto prompt as ``use(auto_prompt=True)`` queues it; empty = none."""
        return (self.auto_launch_prompt or "").strip()

    @property
    def display_name(self) -> str:
        """How the agent is PRESENTED — the authored title, else the slug, else the id.
        Mirrors ``Agent.getDisplayName`` in ts_sdk so both tiers name it alike."""
        return (self.title or "").strip() or self.name or self.id

    def to_agent_options(self, worker_type: Optional[str] = None, **cli_extra) -> "AgentOptions":
        """Build the vendor options object this agent launches with.

        Only ever sets keys that already exist in ``to_json()`` — the serialized
        shape must stay byte-identical, because ``last_started_hash`` is an md5
        over it and any new/renamed key would flip ``restart_required`` on every
        running process. ``system_prompt`` deliberately does NOT appear here: it
        travels via ``context_data.instructions`` (see ``Deployment.build``).

        ``additional_dirs`` is deliberately absent too: both drivers overwrite
        ``cmd.add_dirs`` with ``AgenticProcess.resolved_add_dirs`` at spawn, so a
        copy here would be dead on arrival AND would perturb the very hash this
        docstring is protecting. The process field is the single source.

        ``cli_extra`` are per-launch transport keys (``output_format`` for a chat
        surface) that go through the CONSTRUCTOR: ``ClaudeAgentOptions`` derives
        ``verbose`` from ``output_format`` there, so setting the field after the
        fact would persist an inconsistent pair into ``cli_config``.
        """
        from flow_sdk.builtin.agentic_process.cli_drivers import factory  # noqa: PLC0415

        # Vendor extras first, so a named field always wins over a free-form key
        # of the same name.
        cli_json: dict = dict(self.cli_options or {})
        for key, value in (
            ("model", self.model),
            ("permission_mode", self.permission_mode),
            ("effort", self.effort),
            ("disallowed_tools", self.disallowed_tools),
            ("allowed_tools", self.allowed_tools),
            ("ignore_user_instructions", self.ignore_user_instructions or None),
        ):
            if value is not None:
                cli_json[key] = value
        cli_json.update({k: v for k, v in cli_extra.items() if v is not None})

        return factory(cli_json, driver_key(worker_type or self.worker_type))


def _token_allocation_of(body: dict):
    """A request's ``token_allocation``: a ``TokenAllocationSpec``, ``None`` (release it), or ``_UNSET`` when the
    request does not mention it (leave it as it is). ``ValueError`` names a malformed one."""
    from pydantic import ValidationError  # noqa: PLC0415

    from flow_sdk.schema.data_spec.token_allocation_spec import TokenAllocationSpec  # noqa: PLC0415

    if "token_allocation" not in body:
        return _UNSET
    if body["token_allocation"] is None:
        return None
    try:
        return TokenAllocationSpec.model_validate(body["token_allocation"])
    except ValidationError as exc:
        raise ValueError(f"invalid token allocation: {exc.errors(include_input=False)}") from exc
