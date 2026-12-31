import asyncio
import dataclasses
import logging
import ntpath
import os
import random
import re
import string
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Callable, List, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    TypeAdapter,
    computed_field,
    model_validator,
)
from pydantic.alias_generators import to_camel

from flow_sdk._compat import StrEnum  # 3.10-safe StrEnum (project pins py3.10)
from flow_sdk.api.api_types.api_field import APIField, EntityField, Persist, Sharing
from flow_sdk.api.api_types.identifier import is_valid_entity_id, mint_uuid
from flow_sdk.builtin.agent_cloud_deploy import _UNSET, DeployRequest
from flow_sdk.builtin.asset_menu import BrowsingOptions
from flow_sdk.builtin.faas.compute_node import ComputeNode
from flow_sdk.builtin.project_secrets import SecretsUseMineRequest
from flow_sdk.builtin.worker_sessions import get_worker_sessions
from flow_sdk.config import PLATFORM_WIN32, StorageProvider
from flow_sdk.core import Entity, action
from flow_sdk.core.entity.entity_model import migrate_presence_shaped_members
from flow_sdk.core.entity.setup_skip_mark import SetupSkippable
from flow_sdk.core.flow.flow_source_control import ComputeSourceControlInitializeOptions
from flow_sdk.core.flow.models.execution.env_context import get_env_vars_context
from flow_sdk.core.project_status import changes_status as _changes_status
from flow_sdk.core.urls.service_urls import build_hub_url
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.db.load_context import stored_row_load_active
from flow_sdk.flowpad_types.enums.auth_enums import INVITE_ROLES
from flow_sdk.fs_store.operations.all_projects import invalidate_projects_cache
from flow_sdk.fs_store.origin.field import as_project_origin
from flow_sdk.fs_store.origin.git_origin import GitOrigin, fresh_clone_slot
from flow_sdk.fs_store.origin.hub_repo_origin import HubRepoOrigin
from flow_sdk.fs_store.path_utils import (
    canonical_posix_path,
    is_indexable_project_folder,
    is_path_under,
    is_protected_path,
    is_valid_project_folder,
    legacy_project_scope_id,
    stored_mount_keys,
)
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.request_context.methods import (
    get_current_request_info,
)
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.asset_setup_spec import SetupSkipSpec
from flow_sdk.schema.data_spec.chat_room_spec import ChatRoom, Stakeholders
from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile
from flow_sdk.schema.data_spec.share_request_spec import ShareVia
from flow_sdk.schema.data_spec.share_result_spec import (
    ShareFailedSpec,
    ShareFailedTeamSpec,
    ShareGrantedTeamSpec,
    ShareInvitedSpec,
    ShareResultSpec,
    ShareSkippedSpec,
    ShareSkippedTeamSpec,
)
from flow_sdk.stream_inbox._locks import keyed_loop_lock, new_registry, single_flight
from flow_sdk.utils.git_folder import OnConflict
from flow_sdk.worldview.models import AgentMode

if TYPE_CHECKING:
    from flow_sdk.assets.hub_repo_sync import HubRepoMirror
    from flow_sdk.assets.scanning import AssetCandidate
    from flow_sdk.builtin.agent import Agent
    from flow_sdk.db.drivers.query import ExpressionNode
    from flow_sdk.fs_store.operations.project_cleanup import HarnessIndex
    from flow_sdk.schema.data_spec.credential_spec import CredentialSpec
    from flow_sdk.schema.data_spec.flow_json_spec import DependencyState
    from flow_sdk.schema.data_spec.git_share_spec import GitShare
    from flow_sdk.schema.data_spec.open_link_spec import ProjectOpenLinkSpec
    from flow_sdk.schema.data_spec.share_request_spec import ShareInvitee

log = logging.getLogger(__name__)

#: ``(project id, key)`` whose load-time assets one pass left with nothing missing
#: (``Project.index_missing_assets``) — per process; later calls skip the scan.
_LOAD_READY: set[tuple[str, str]] = set()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _generate_session_code() -> str:
    """Generate a shareable XXXX-XXXX join code."""
    alphabet = string.ascii_uppercase + string.digits
    left = "".join(random.choices(alphabet, k=4))
    right = "".join(random.choices(alphabet, k=4))
    return f"{left}-{right}"


def mount_key(path: str | None) -> str:
    """The canonical lookup key for a project mount path.

    One spelling for BOTH sides of the ``index_by_mount`` dictionary — the keys
    it builds and the paths callers look it up with. They used to differ by a
    trailing-slash strip applied only on the build side, so a root-ish path
    could be stored as ``/x`` and looked up as ``/x/``. That miss reads as "no
    project is mounted here", which is indistinguishable from the real thing at
    every call site.
    """
    return canonical_posix_path(path).rstrip("/") if path else ""


def assets_under_roots(entities: list[Any], roots: list[str]) -> list[Any]:
    """Asset-backed ``entities`` whose ``asset_ref`` lives under one of ``roots``.

    Ordered by canonical asset path, then entity id, so database ROW ORDER can
    never decide which asset a caller treats as "the first one". That is a
    correctness property, not tidiness: for ``Helpdesk``, first-wins picks the
    company a customer's support ticket is delivered to. ``helpdesk_resolver``
    sorts by this same key and calls this helper rather than restating the rule,
    so the two places that decide "the first desk" cannot drift apart.

    The sort key is explicitly ``(path, id)`` — sorting the raw tuples would
    fall through to comparing the entities themselves on a tie, which raises.
    """
    return [
        entity
        for canonical, _entity_id, entity in scoped_assets(entities)
        if any(is_path_under(canonical, root) for root in roots)
    ]


def scoped_assets(entities: list[Any]) -> list[tuple[str, str, Any]]:
    """``(canonical asset path, id, entity)`` for asset-backed ``entities``, in that order.

    The prepared form behind :func:`assets_under_roots`, exposed because
    canonicalizing is a ``realpath`` syscall per entity: a caller asking about
    SEVERAL roots prepares the rows once and filters them per root, instead of
    re-canonicalizing and re-sorting the whole list for every root. Filtering a
    sorted list preserves order, so the "(path, id) decides first-wins" rule is
    the same one either way.
    """
    scoped: list[tuple[str, str, Any]] = []
    for entity in entities:
        asset_ref = getattr(entity, "asset_ref", "")
        if not asset_ref:
            continue
        scoped.append((canonical_posix_path(asset_ref), str(entity.id), entity))
    return sorted(scoped, key=lambda row: row[:2])


def _detach_git_history(repo_root: Path) -> None:
    """Replace a template checkout's history with an empty one, in place.

    Blocking (rmtree + subprocess) — call via ``asyncio.to_thread``.

    Deliberately narrow about what it will delete. It removes exactly one path,
    ``<repo_root>/.git``, and only when that is a real directory INSIDE the
    directory we just cloned into: a template repo controls its own contents,
    and a ``.git`` symlink pointing at somebody else's repository is the one
    way this could be turned into a delete-arbitrary-directory primitive. A
    checkout with no ``.git`` (already detached, re-entered) is fine — this is
    idempotent by design, since setup may be retried.
    """
    import shutil  # noqa: PLC0415

    root = Path(repo_root).resolve()
    git_dir = root / ".git"
    if git_dir.is_symlink():
        raise RuntimeError(f"refusing to detach: {git_dir} is a symlink")
    if git_dir.is_dir():
        # Confirm it really is under the root we resolved, not reached via one.
        if git_dir.resolve().parent != root:
            raise RuntimeError(f"refusing to detach: {git_dir} resolves outside {root}")
        shutil.rmtree(git_dir)
    # A fresh empty repo so the customer's first commit is theirs. No commit is
    # made — that needs a configured identity, and failing setup on a missing
    # ``user.email`` would be absurd.
    import subprocess  # noqa: PLC0415

    from flow_sdk.utils.git_usable import git_usable  # noqa: PLC0415

    if not git_usable():  # a Mac without the Command Line Tools: git would open Apple's installer dialog
        return
    subprocess.run(["git", "init", "-q"], cwd=root, capture_output=True, timeout=30, check=False)


def _workspace_root() -> Path:
    """This instance's agent mount root, read at call time (see ``agent_workspace_root``)."""
    from flow_sdk.config import agent_workspace_root  # noqa: PLC0415

    return agent_workspace_root()


#: A row on a temp ROOT is not a real work folder, so it is no one's parent project.
_TEMP_ROOTS = frozenset(canonical_posix_path(p) for p in (tempfile.gettempdir(), "/tmp", "/var/tmp"))

#: Device-state key (``project_device_state``): the user removed this never-set-up shared project here.
_REMOVED_HERE = "removed_here"


class NestedProjectError(ValueError):
    """A project was about to be created inside another project's folder, or around one."""


class UnloadableProjectPathError(ValueError):
    """A project was about to live where Flowpad never loads a project from (``~/.flow`` and other internal state):
    it would save, and its kinds would work until the next restart, which skips it (``ensure_project_namespace``)."""


class DuplicateProjectNameError(ValueError):
    """A project was about to take a name another visible project already has.
    ``existing`` is that other project."""

    def __init__(self, message: str, existing: "Project"):
        super().__init__(message)
        self.existing = existing

    async def conflict(self, attempted: str) -> dict:
        """What an install refused with this answers (a 409's ``data``): the name it
        tried, a free one to offer, and the project already holding it — so the
        receiver chooses between opening theirs and another name."""
        return {
            "project_name_conflict": True,
            "attempted_name": attempted,
            "suggested_name": await Project.free_name(attempted),
            "existing_project_id": str(self.existing.id),
        }


class ProjectMoveError(ValueError):
    """A project could not be moved to another workspace. ``status_code`` is the HTTP
    status the move action answers with: 404 (no such local project / workspace), 400
    (already there, or not a movable project) or 409 (the destination has that name)."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def project_name_key(name: str | None) -> str:
    """The name two projects may not share: case-insensitive, and spaces, ``-`` and
    ``_`` fold together — "Sales Desk", "sales-desk" and "sales_desk" are one name."""
    return re.sub(r"[\s_\-]+", "-", (name or "").casefold()).strip("-")


class ProjectInitializeOptions(ComputeSourceControlInitializeOptions):
    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True)

    mcp_connector_init: bool = Field(default=True)


class HelpdeskMode(StrEnum):
    """Who answers helpdesk (support) conversations on this project.

    Only ``HUMAN`` is wired in v1: staff pick tickets up from a shared pool and
    reply under the masked ``display_name``. ``AI`` / ``HYBRID`` are reserved
    for an automated responder and are intentionally not yet implemented.
    """

    HUMAN = "human"
    AI = "ai"
    HYBRID = "hybrid"


class HelpdeskConfig(BaseModel):
    """Per-project helpdesk (support center) configuration.

    When ``enabled``, the project accepts guest-opened helpdesk conversations
    (support tickets). All staff replies in those conversations are displayed
    under the single ``display_name`` identity regardless of which member
    actually replied — the responder's real ``sender_id`` is preserved on the
    wire, only the displayed ``sender_name`` is masked to ``display_name``.

    ``portal_git_url`` is the desk's PORTAL repository — the help content a
    requester clones and browses locally. Independent of the ticket queue: a
    desk may have a queue and no portal, and the two are configured separately.
    """

    enabled: bool = False
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    welcome_message: Optional[str] = None
    mode: HelpdeskMode = HelpdeskMode.HUMAN
    portal_git_url: Optional[str] = None
    #: The desk's two agents (agent ids): the support agent talks to the customer, the internal agent works with the
    #: team. Named on the hub (its ``helpdesk_agents`` action).
    support_agent: Optional[str] = None
    internal_agent: Optional[str] = None
    #: A ticket its desk marked solved closes by itself this many days later, unless somebody writes in it first.
    #: ``0`` turns it off.
    auto_close_days: int = Field(default=7, ge=0, le=365)
    #: The support agent's address when customers may open tickets by email; where the internal agent's notes are
    #: emailed. Set on the hub (its ``helpdesk_email`` action), which reads the mail and sends it.
    email_address: Optional[str] = None
    team_email: Optional[str] = None


# Roles a project invite may carry. The hub's ``can_assign`` is the authority
# role-set grant policy remains authoritative; reject unknown roles up front.

ProjectInviteRole = str
PROJECT_INVITE_ROLES: tuple[str, ...] = INVITE_ROLES
PROJECT_DEFAULT_INVITE_ROLE: ProjectInviteRole = "reader"


class ProjectInviteRoleError(ValueError):
    """A ``share()`` invitee's role isn't one of ``PROJECT_INVITE_ROLES``.

    A ``ValueError`` subclass, not a distinct type — anything catching
    ``ValueError`` broadly still works — but the dedicated type lets
    ``share_action.py`` tell "bad role" apart from a hub-call failure
    (``FlowpadClient._unwrap`` also raises plain ``ValueError``) without
    inspecting message text.
    """


def project_share_landing_path(project_id: str) -> str:
    """The app path a project invitation lands on — the SPA's ``project/:projectId`` route."""
    return f"/project/{project_id}"


# How many person invites a share keeps in flight at once. Each invite is a hub
# write that may open a conversation and post into it, so a large team is
# spread over a few parallel requests rather than one burst per member.
_SHARE_INVITE_CONCURRENCY = 4


@dataclasses.dataclass
class _SharePerson:
    """One person a share is about to address — ``Project.share``'s working row.

    Process-local merge state, never serialized: what travels is the
    ``ShareResultSpec`` built from it.
    """

    user_id: Optional[str] = None
    email: Optional[str] = None
    roles: Optional[list[str]] = None

    def identity(self) -> dict[str, Optional[str]]:
        return {"user_id": self.user_id, "email": self.email}


def _merge_share_people(people: list[_SharePerson]) -> list[_SharePerson]:
    """One entry per person, keyed by hub user id, falling back to email.

    Earlier entries win their role; a later entry only fills in what an earlier
    one lacked, so the invite goes by the stable key and nobody is invited twice.
    """
    merged: list[_SharePerson] = []
    by_user_id: dict[str, _SharePerson] = {}
    by_email: dict[str, _SharePerson] = {}
    for person in people:
        found = (person.user_id and by_user_id.get(person.user_id)) or (person.email and by_email.get(person.email))
        if not found:
            found = _SharePerson(**person.identity(), roles=person.roles)
            merged.append(found)
        else:
            found.user_id = found.user_id or person.user_id
            found.email = found.email or person.email
            found.roles = found.roles or person.roles
        if found.user_id:
            by_user_id[found.user_id] = found
        if found.email:
            by_email[found.email] = found
    return merged


def share_team_ref(value: str) -> Optional[str]:
    """The ``team-<uuid>`` typeid a share names, or None for anything else
    (ignored). ``ShareRequestSpec`` already validates this shape on the wire."""
    from flow_sdk.api.api_types.identifier import is_valid_uuid  # noqa: PLC0415

    text = (value or "").strip()
    if text.startswith("team-") and is_valid_uuid(text.removeprefix("team-")):
        return text
    return None


def _local_deployment_payload(project, main_agent, machine: str) -> dict:
    """A new local deployment of ``project`` on this computer, answering with ``main_agent`` (or none)."""
    return {
        "name": f"{project.name or project.id} (local)",
        "main_agent_id": str(main_agent.typeid) if main_agent is not None else None,
        "identity": "agent" if main_agent is not None else "none",
        # Its main agent's chat: an HTTP message channel its loop answers, made when the loop launches.
        "exposes": (
            [{"name": "chat", "subkind": "agent", "protocol": {"spec_kind": "api.chat.openai"}}]
            if main_agent is not None
            else []
        ),
        "target": {"provider": "local", "scope": str(project.id), "location": machine},
        "origin": {"kind": "local", "provider": "local", "external_id": ComputeNode._local_id()},
        "status": {"sync_state": "current", "provider_state": "configured"},
        "project_id": str(project.id),
    }


def _invite_credentials(invitees: Optional[List["ShareInvitee"]]):
    """The stored cloud credentials a project invite is sent with, after its roles check.

    Roles are validated up front, before any hub call, so a bad role fails the
    whole share rather than landing some invites and rejecting others partway
    through.
    """
    from flow_sdk.cli.auth.credentials import load_credentials  # noqa: PLC0415

    for inv in invitees or []:
        if inv.roles is not None and any(role not in PROJECT_INVITE_ROLES for role in inv.roles):
            raise ProjectInviteRoleError(
                f"Project invite role must be one of {PROJECT_INVITE_ROLES}, got {inv.roles!r}"
            )
    creds = load_credentials()
    if not creds or not creds.api_key:
        raise RuntimeError("Cloud login required")
    return creds


def _hub_status_of(exc: ValueError) -> Optional[int]:
    """The HTTP status ``FlowpadClient._unwrap`` put in its message, if any."""
    match = re.search(r"status (\d{3})", str(exc))
    return int(match.group(1)) if match else None


def _invite_message_text(project_name: str, note: Optional[str]) -> str:
    """The invite message: a generic line naming the project, then the sharer's
    note after a blank line when there is one. Same wording the hub used when it
    authored this message, so receivers see no change."""
    text = f'I invited you to project "{project_name}".'
    note = (note or "").strip()
    return f"{text}\n\n{note}" if note else text


def _with_hosted_origin(row: dict) -> dict:
    """A hub project row, with its hosted repository as its origin when the hub stores none.

    The hub keeps ``git_origin`` server-owned (a client's write to it is dropped), so a project
    published to its hub-hosted repository arrives with ``hosted_repo`` alone. That repository is
    where its files live — the hub's own ``launch_info`` reads it the same way. A stored origin wins."""
    row = dict(row or {})
    if row.get("hosted_repo") and not row.get("git_origin") and not row.get("origin"):
        row["git_origin"] = {"kind": "hub_repo", "repo": row["hosted_repo"], "rel_path": "."}
    return row


_STAKEHOLDERS_LOCKS = new_registry()

#: Per project: the update of its files from the hub that runs now, and the detached one with what arrives meanwhile.
_FILES_UPDATE_LOCKS = new_registry()
_FILES_UPDATES = new_registry()


async def _hub_roster(project_id: str) -> list[dict]:
    """A hub project's role roster in the client shape (``name``/``email``/``role``);
    empty when the hub can't be asked."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.transport import hub_http  # noqa: PLC0415
    from flow_sdk.server.routes._hub_reflect import normalize_hub_response  # noqa: PLC0415

    payload = await HubProxy.try_call("GET", BuiltinEntityType.PROJECT, project_id, "members")
    return normalize_hub_response("members", hub_http.rows_of(payload))


def _sharer_name(members: list) -> Optional[str]:
    """Who shared a project with this user: the hub stamps ``invited_by_name`` on
    the caller's own roster row only."""
    return next((m["invited_by_name"] for m in members if isinstance(m, dict) and m.get("invited_by_name")), None)


class Project(SetupSkippable, Entity):
    @classmethod
    async def get_last_active(cls, workspace_id: str | None = None) -> Optional["Project"]:
        """The most recently opened project the user works in (not hidden, not ``scratch``); hydrate only the
        candidates down to the winner."""
        from flow_sdk.config import is_hidden_project, path_in_workspace

        for row in await cls._db.get_entity_locations(cls.get_type(), active_only=True):
            if workspace_id is not None and not path_in_workspace(row.fs_storage_mount_path, workspace_id):
                continue
            if not is_hidden_project(row.fs_storage_mount_path or "", row.system):
                project = await cls.get_by_id(row.id)
                if project is not None and not project.scratch:
                    return project
        return None

    # What the last ``share()`` with invitees or teams did, per person. Process
    # state, never a field: it is not persisted and never travels with the row.
    _last_share_result: Optional[ShareResultSpec] = PrivateAttr(default=None)

    type: str = APIField(default=BuiltinEntityType.PROJECT.value)
    name: str | None = APIField(default=None, description="Display name of the project")
    #: The ``flow.json`` dependencies skipped in this project's setup on THIS machine, by dependency name
    #: (``SetupSkipSpec``, ``core/entity/setup_skip_mark``). PRIVATE: a dependency has no row of its own here — the
    #: project's flow.json declares it — so the project carries its mark.
    setup_skipped: dict[str, SetupSkipSpec] = APIField(default_factory=dict, sharing=Sharing.PRIVATE)
    #: Stored, never read off the path: a test project lives under the temp dir too. Not ``hidden``, which would
    #: also stop its namespace loading at startup (``ensure_project_namespace``).
    scratch: bool = APIField(
        default=False,
        description="True for a tool's own working folder (a mockify mock project), left out of the user's project list",
        sharing=Sharing.PRIVATE,
    )
    artifacts: List[str] = APIField(
        default_factory=list,
        description="List of artifact IDs belonging to this project",
    )
    # Help-desk (support center) config. None on ordinary projects. Persisted
    # (persist=TRUE) so it round-trips FS<->DB and is readable on the hub at
    # message-write time to mask responder identity. See ``HelpdeskConfig``.
    helpdesk: Optional[HelpdeskConfig] = APIField(
        default=None,
        persist=Persist.TRUE,
        description="Help-desk configuration; set on a project that answers support tickets.",
    )
    # A budget every worker in this project must spend. PRIVATE and not persisted to the
    # FS carrier: it names a hub entity this box's user has a role on, which is a fact
    # about an account rather than about the work, so it must not travel with a shared
    # project to someone for whom the id means nothing (or, worse, means something else).
    llm_endpoint_typeid: str | None = APIField(
        default=None,
        sharing=Sharing.PRIVATE,
        description="Hub LLMEndpoint every agentic process in this project must spend. None = no "
        "project constraint, and the box-wide default order applies. This is a CONSTRAINT, not a "
        "preference: when it cannot be honoured the spawn fails naming this project, because "
        "falling back would lose the accounting the constraint exists to guarantee and silently "
        "spend the user's own subscription instead. A process may name its own endpoint, which "
        "wins -- see AgenticProcess.llm_endpoint_typeid.",
    )
    last_mode: str | None = APIField(
        default=None,
        description="RETIRED: a view mode belongs to a session (AgenticProcess.last_mode), not a "
        "project. Kept as a column so stored rows still load; nothing reads or writes it.",
        sharing=Sharing.PRIVATE,
    )
    # TRAVELS to the hub (unlike `last_mode` next to it, which is per-device UI
    # state). The language a project is worked in is a property of the WORK, not
    # of the machine reading it: a recipient of a shared project — including the
    # box behind a sandbox handover — opens it in the language its author chose.
    locale: str | None = APIField(
        default=None,
        description="UI language for this project, as a supported locale code (see "
        "flow_sdk.i18n.supported_locales — en-US|he|ar). Applied on project load so "
        "the app switches language when you enter a project that reads differently. "
        "Shared: travels with the project so a recipient opens it in the same language.",
    )
    # They travel like `locale`. Only the NAME of the icon: a drawing somebody made is an asset of its own, the
    # project's icon pack. Written by ``flow_sdk.icons.own.set_icon``.
    icon: str | None = APIField(default=None, description="The project's own icon: a name or a tag. Unset = the type's.")
    icon_color: str | None = APIField(default=None, description="The colour of `icon`, one of ``TAB_COLORS``.")
    fs_storage_provider: StorageProvider | None = EntityField(default=StorageProvider.SANDBOX, sharing=Sharing.PRIVATE)
    fs_storage_mount_path: str | None = APIField(
        default=None, description="Full path to the project folder", sharing=Sharing.PRIVATE
    )
    # Portable repository identity for a project shared through the hub. This
    # is never the sender's local worktree path; the recipient uses it to
    # clone/materialize its own checkout.
    # ── Collaboration overlay (merged from the former CollaborationSpace entity) ──
    session_code: str | None = APIField(
        default=None,
        description="Shareable join code for the project's collaboration space, e.g. ABCD-EFGH. Lazily generated.",
        sharing=Sharing.PRIVATE,
    )
    host_member_id: str | None = APIField(
        default=None,
        description="Stable local member_id of whoever first started collaboration on this project",
        sharing=Sharing.PRIVATE,
    )
    presence: list[dict] = APIField(
        default_factory=list,
        description="Local collaboration presence: [{member_id, name, joined_at, last_seen_at}] (session-code join, no roles). Renamed from ``members`` to free that name for the hub role roster now on the Entity base.",
        sharing=Sharing.PRIVATE,
    )
    #: The rooms and people attached to this project without being its members. PRIVATE: third parties'
    #: addresses, kept in this machine's record of the project — never in its files, never on the hub.
    stakeholders: Stakeholders = APIField(default_factory=Stakeholders, sharing=Sharing.PRIVATE)
    # ── Hub collaboration (Project as a shared unit — mirrors Conversation) ──
    # The project's own (uuid4) id IS the shared hub identity: on share the hub
    # row and the recipient's local mirror both live under it (no separate cloud
    # id). This works because project ids are opaque uuid4, not path-derived.
    # The hub role roster is cached generically on the Entity base as ``members``
    # ([{user_id, email, name, role}] with roles owner/admin/member/reader),
    # written by the reflected ``members`` action mirror and read by the Members
    # UI. Distinct from the local ``presence`` overlay (session-code join, no roles).
    hub_published_at: str | None = APIField(
        default=None,
        description=(
            "When THIS instance published the project to the hub. Distinct from "
            "``remote``, which is also set when a project is shared TO us — so "
            "``remote`` cannot answer 'may I write to the hub row?' and this can."
        ),
        sharing=Sharing.PRIVATE,
    )
    version_conflicts: list[str] = APIField(
        default_factory=list,
        description="Files of which another member published a change to the same lines changed here: they stay as "
        "they are on this computer until the person chooses whose version to keep (``keep-version``).",
        sharing=Sharing.PRIVATE,
    )
    # ── Indexer-denormalized fields (project consolidation, Path A 2026-05-09) ──
    # Written by the indexer at adopt time via ``Project.from_record`` so the
    # frontend can render activity hints (session count, last activity) without
    # querying records. Records remain backend-only.
    session_count: int = APIField(
        default=0,
        persist=Persist.FALSE,
        description="Total session count across providers (Claude + Codex) at this project's cwd. "
        "Denormalized from the matching ProjectFsRecord at indexer-write time.",
        sharing=Sharing.PRIVATE,
    )
    last_session_at: str | None = APIField(
        default=None,
        persist=Persist.FALSE,
        description="ISO timestamp of the most recent session activity at this project's cwd, "
        "denormalized from the matching ProjectFsRecord. Null if no sessions yet.",
        sharing=Sharing.PRIVATE,
    )

    @property
    def protected_path(self) -> bool:
        """Whether this project's source path is forbidden as a delete target."""
        return bool(self.fs_storage_mount_path and is_protected_path(self.fs_storage_mount_path))

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_presence(cls, data):
        return migrate_presence_shaped_members(data)

    @computed_field
    @property
    def include_dirs(self) -> list[str]:
        """Project context folders, derived from Folder context links.

        Walks both context buckets (private links never leave this machine;
        shared links travel with the project) and reads each folder's
        canonical path from the per-entry sidecar stamped at link time —
        strictly sync/in-memory, because the agentic-process spawn path reads
        this via ``getattr`` (see ``resolved_add_dirs``). Entries without a
        locally-resolvable sidecar path (e.g. a shared link received from a
        peer) are skipped. Legacy stashed values are merged until migrated.
        """
        out: list[str] = []
        seen: set[str] = set()
        for tid in self.context_of_type("folder", bucket="both"):
            entry = self.get_context_entry_data(tid) or {}
            p = entry.get("path")
            if isinstance(p, str) and p and p not in seen:
                seen.add(p)
                out.append(p)
        return out

    @computed_field
    @property
    def context_roots(self) -> list[str]:
        """API mirror of :meth:`direct_context_roots` — see it for the rule.

        Serialized because the boundary has frontend consumers now (the home
        agent tiles ask "which directories count as this project's?"), and a
        client re-deriving mount + ``include_dirs`` would be a fourth copy of
        the rule that canonicalizes differently from the three server-side ones.
        """
        return self.direct_context_roots()

    def direct_context_roots(self) -> list[str]:
        """Canonical Project root followed by its direct context roots.

        This is the shared scope boundary for project-owned features such as
        Journey auto-launch and adopted Helpdesk resolution. Ordering is
        meaningful: the Project itself wins, then context links in declaration
        order. Duplicate paths are removed without sorting.
        """
        roots: list[str] = []
        known = stored_mount_keys([self.fs_storage_mount_path or ""])
        for path in (self.fs_storage_mount_path, *self.include_dirs):
            if not path:
                continue
            try:
                canonical = known.get(path) or canonical_posix_path(path)
            except OSError:
                continue
            if canonical not in roots:
                roots.append(canonical)
        return roots

    @computed_field  # type: ignore[prop-decorator]
    @property
    def local_status(self) -> Optional[dict[str, Any]]:
        """This project's status on this machine (``core/project_status``), read from its instance file on every
        serialization and never checked here — so a GET and every push carry the stored answer. Never stored on the
        row, never sent to the hub."""
        if not getattr(self, "id", None):
            return None
        from flow_sdk.core.project_status import read_stored  # noqa: PLC0415

        try:
            return read_stored(str(self.id)).model_dump(mode="json")
        except Exception:  # noqa: BLE001 — a status that cannot be read is no status, never a failed row
            return None

    @computed_field
    @property
    def customization(self) -> dict[str, Any]:
        """Optional per-project branding, read from ``.flow/customization/``.

        A project (e.g. a launched template, or a cloned helpdesk portal) can
        ship a ``.flow/customization/`` folder to brand surfaces that render it:
        * ``string.json`` → ``{"home_title": "..."}`` overrides the greeting.
        * ``home.png`` present → the home renders it as a background.
        * ``string.json`` → ``{"brand": {...}}`` names the project's identity —
          see ``_read_brand``. Used by the helpdesk portal, ignored elsewhere.

        Strictly sync + best-effort (missing mount / dir / file / bad JSON →
        defaults), like ``include_dirs`` — it serializes into the Project
        payload the UI already receives, so no route or bootstrap change.
        Image BYTES are served on demand via the generic ``fs`` download action;
        here we surface only a flag (home background) or a repo-relative path
        (brand logos) so the UI knows what to ask for.
        """
        import json  # noqa: PLC0415
        from pathlib import Path  # noqa: PLC0415

        default = {"home_title": None, "has_home_background": False, "brand": None}
        root = self.fs_storage_mount_path
        if not root:
            return default
        cust_dir = Path(root) / ".flow" / "customization"
        # Fast path: almost every project has no customization dir — one stat and
        # out, rather than stat-ing each file below on every serialization.
        try:
            if not cust_dir.is_dir():
                return default
        except OSError:
            return default
        home_title: str | None = None
        brand: dict[str, Any] | None = None
        try:
            string_path = cust_dir / "string.json"
            if string_path.is_file():
                data = json.loads(string_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    raw = data.get("home_title")
                    if isinstance(raw, str) and raw.strip():
                        home_title = raw.strip()
                    brand = self._read_brand(data.get("brand"), Path(root))
        except (OSError, ValueError):
            pass
        try:
            has_bg = (cust_dir / "home.png").is_file()
        except OSError:
            has_bg = False
        return {"home_title": home_title, "has_home_background": has_bg, "brand": brand}

    def home_page_typeid(self) -> str | None:
        """The home TypeId or ./asset path the manifest DECLARES, or ``None``.

        Declared, not resolved: whether the asset exists and lives in this
        project needs the DB. ``open_home_page`` is the resolver.
        """
        from flow_sdk.assets.project_manifest import read_home_page  # noqa: PLC0415

        root = self.fs_storage_mount_path
        return read_home_page(Path(root)) if root else None

    async def resolve_home_page_typeid(self, reference: str | None = None) -> str | None:
        """Resolve a portable manifest pointer through the normal asset identity seam.

        Paths are relative to THIS checkout, never the publisher's path. The
        resolved path must stay inside it (including symlinks), and resolution
        never stamps an identity into a read-only asset.
        """
        from flow_sdk.fs_store.resolve import NotAnAsset, resolve_asset  # noqa: PLC0415
        from flow_sdk.schema.data_spec.project_manifest_spec import ProjectManifestSpec  # noqa: PLC0415

        reference = reference if reference is not None else self.home_page_typeid()
        reference = ProjectManifestSpec.model_validate({"home_page": reference}).home_page
        if not reference or not reference.startswith("./"):
            return reference
        if not self.fs_storage_mount_path:
            return None
        root = Path(self.fs_storage_mount_path).resolve()
        target = (root / reference[2:]).resolve()
        if not target.is_relative_to(root):
            return None
        try:
            resolved = await resolve_asset(target, write=False)
        except NotAnAsset:
            return None
        return str(TypeId(type=resolved.type_name, id=resolved.id))

    @action.post(action_name="set-home-page")
    async def set_home_page_action(self, typeid: str = "") -> "ApiResponse":
        """`POST /project/<id>/set-home-page {typeid}` — name (or, empty, clear) the home page.

        Written into ``project_manifest.json`` so it travels with the repo. The
        asset must be this project's own or a direct context folder's — the same
        boundary ``open_home_page`` enforces — so the setting is refused here
        rather than silently ignored on every Home click.
        """
        from flow_sdk.assets.project_manifest import ManifestError, set_home_page  # noqa: PLC0415

        if not self.fs_storage_mount_path:
            return ApiFailResponse(message="Project has no local working directory")
        typeid = (typeid or "").strip() or None
        if typeid is not None:
            resolved = await self.resolve_home_page_typeid(typeid)
            if resolved:
                await self._index_home_page(resolved)
            if not resolved or await self._own_asset(resolved) is None:
                return ApiFailResponse(message=f"{typeid} is not an asset of this project", status_code=400)
        try:
            spec = set_home_page(Path(self.fs_storage_mount_path), typeid)
        except ManifestError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        await self._reindex_manifest()
        return ApiSuccessResponse(data={"home_page": spec.home_page})

    @action.post(action_name="set-env-files")
    async def set_env_files_action(self, paths: list[str] | None = None) -> "ApiResponse":
        """`POST /project/<id>/set-env-files {paths}` — replace the env files this project's
        credentials read besides the root ``.env.local``.

        Written into ``project_manifest.json`` so it travels with the repo. Each path is
        project-relative; one that could leave the project is refused, not dropped.
        """
        from flow_sdk.assets.project_manifest import ManifestError, set_env_files  # noqa: PLC0415

        if not self.fs_storage_mount_path:
            return ApiFailResponse(message="Project has no local working directory")
        if paths is not None and not isinstance(paths, list):
            return ApiFailResponse(message="paths must be a list of project-relative paths", status_code=400)
        try:
            spec = set_env_files(Path(self.fs_storage_mount_path), [str(p) for p in paths or []])
        except ManifestError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        await self._reindex_manifest()
        return ApiSuccessResponse(data={"env_files": spec.env_files})

    @action.post(action_name="set-browser")
    async def set_browser_action(self, browser: str = "") -> "ApiResponse":
        """`POST /project/<id>/set-browser {browser}` — the browser selected on THIS computer, for
        every project (a browser's id from the list; "" selects none). Saved on this instance; a
        session reads it at its first launch and keeps it. Selecting a browser ends a failure
        reported on it."""
        from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415

        try:
            selected = await asyncio.to_thread(browser_choice.set_selected_browser, browser)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"browser": selected})

    @action.post(action_name="browser-control")
    async def browser_control_action(self, on: bool = True) -> "ApiResponse":
        """`POST /project/<id>/browser-control {on}` — browser control on THIS computer, for every project.
        Off: a session nobody gave a browser gets none, and is told nothing about browsers. Sessions that
        already launched keep theirs."""
        from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415

        return ApiSuccessResponse(
            data={"control": await asyncio.to_thread(browser_choice.set_browser_control, bool(on))}
        )

    @action.get(action_name="browser-status")
    async def browser_status_action(self, process_id: str = "") -> "ApiResponse":
        """`GET /project/<id>/browser-status?process_id=` — this machine's browsers, the one selected
        on it, the browser a session has (``session``: for a session, what it launches with; else
        what a new session here would get) with who decided it or why it has none, and a session's
        last browser call. Polled by the footer chip, so the file and CDP reads run off the event loop."""
        from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415
        from flow_sdk.core import browser_drivers  # noqa: PLC0415

        process = None
        if process_id:
            from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415

            process = await AgenticProcess.get_by_id(process_id)

        from flow_sdk.core.capabilities.registry import resolve_default_worker_type  # noqa: PLC0415

        worker_type = process.worker_type if process is not None else await resolve_default_worker_type()
        data = (process.context_data or {}) if process is not None else {}

        def _probe() -> tuple[Any, ...]:
            scan, windows = browser_choice.machine_scan(), {}
            selected = browser_choice.selected_browser()
            control = browser_choice.browser_control()
            found = browser_choice.machine_view(unlisted=True, scan=scan, windows=windows)
            launch = browser_choice.launch_for(worker_type, data, browsers=found, selected=selected, control=control)
            last_use = None
            if process is not None:
                from flow_sdk.builtin.agentic_process.transcript_cache import transcript_path  # noqa: PLC0415

                # The harness transcript, then any the process tees into its own record folder
                # (the headless stream) — the newest call wins.
                paths = [transcript_path(process), *process._record_dir().glob("*transcript*.jsonl")]
                uses = [u for u in (browser_choice.last_browser_use(p, unnamed=launch.kind) for p in paths) if u]
                last_use = max(uses, key=lambda u: u["at"] or "") if uses else None
            proven = browser_choice.proof(process, launch, last_use) if process is not None else ("", "")
            if proven[0]:  # only a proof changes a row: the list is built again with it
                found = browser_choice.machine_view(unlisted=True, proven=proven, scan=scan, windows=windows)
            # The session's own browser is shown even when no list holds it (one it was given by name).
            rows = [b for b in found if browser_drivers.listed(b.id) or b.id == launch.browser]
            # The selected one first, then the ones set up, then the ones used last: with nothing
            # selected, the first row is the browser the person most likely means.
            rows.sort(key=lambda b: b.last_used or "", reverse=True)
            rows.sort(key=lambda b: (b.id != selected, not b.pickable))
            # The pages a browser of Flowpad's own has open (its card's "Tabs"); a person's own profile has none listed.
            tabs = {
                b.id: browser_drivers.open_tabs(b.id) if windows[b.id] == "running" else []
                for b in rows
                if b.id in windows
            }
            return launch, last_use, rows, selected, tabs, control, browser_choice.choices_for(worker_type, found)

        launch, last_use, rows, selected, tabs, control, choices = await asyncio.to_thread(_probe)
        return ApiSuccessResponse(
            data={
                "selected": selected,
                # Browser control on this computer: off, the selected browser is given to no session.
                "control": control,
                "session": launch.model_dump(mode="json"),
                # One per browser profile: what the menu lists and `flow browser list` prints.
                "browsers": [b.model_dump(mode="json") for b in rows],
                # Those the session can be moved to: within its worker's reach.
                "choices": choices,
                "tabs": tabs,
                "last_use": last_use,
            }
        )

    @action.post(action_name="select-browser")
    async def select_browser_action(self, process_id: str = "", browser: str = "") -> "ApiResponse":
        """`POST /project/<id>/select-browser {process_id, browser}` — the person's order for ONE
        session (``AgenticProcess.choose_browser``)."""
        from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415

        process = await AgenticProcess.get_by_id(process_id) if process_id else None
        if process is None:
            return ApiFailResponse(message=f"no session {process_id!r}", status_code=404)
        try:
            chosen = await process.choose_browser(browser)
        except (ValueError, RuntimeError) as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"browser": chosen, "applies": "next launch"})

    @action.post(action_name="browser-error")
    async def browser_error_action(self, browser: str = "", message: str = "") -> "ApiResponse":
        """`POST /project/<id>/browser-error {browser, message}` — a session's report that a browser
        is failing, shown on its row on this computer; an empty message clears it."""
        from flow_sdk import browsers  # noqa: PLC0415

        if refused := self._not_a_browser(browser):
            return refused
        await asyncio.to_thread(browsers.report_browser_error, browser, message)
        return ApiSuccessResponse(data={"browser": browser, "error": message.strip()})

    @action.post(action_name="browser-open")
    async def browser_open_action(
        self,
        browser: str = "",
        setup: bool = False,
        url: str = "",
        front: bool = True,
        tab: str = "",
        process_id: str = "",
    ) -> "ApiResponse":
        """`POST /project/<id>/browser-open {browser, setup, url}` — bring that browser's window up on this
        computer, on ``url`` when given (a channel's sign-in page); with ``setup``, on its setup page
        (names it and marks it with its id) — for Flowpad's own browser that page is returned as
        ``url`` for a Flowpad tab instead. A page already open on ``url``'s site is shown, not opened again.
        ``front=False`` starts Flowpad's own browser without taking focus. ``tab``: the ``BrowserTab`` target to show
        (a channel's own tab), before any other page on the site. ``process_id``: that session's browser, on ``url``,
        else on its own tab (``flow browser front``); the person's own browser needs ``url``. Refused on a machine
        nobody is looking at."""
        from flow_sdk import browsers  # noqa: PLC0415
        from flow_sdk.core import browser_drivers  # noqa: PLC0415
        from flow_sdk.core.agent_browser import AgentBrowserError  # noqa: PLC0415
        from flow_sdk.core.browser_profiles import BrowserProfileError  # noqa: PLC0415
        from flow_sdk.instance_settings.runtime import get_assigned_runtime  # noqa: PLC0415

        if runtime := get_assigned_runtime():
            return ApiFailResponse(message=f"this backend runs as {runtime}, not on your machine", status_code=403)
        if setup:
            # The setup page opens with a key of its own, and a page's key never mints (`may_mint`).
            from flow_sdk.core.webapp import page_key  # noqa: PLC0415

            info = get_current_request_info()
            if info is None or not page_key.may_mint(info.request, app_shell=True):
                return ApiFailResponse(message="Only Flowpad on this computer may set up a browser.", status_code=403)
        if process_id:
            from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
            from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415

            session = await AgenticProcess.get_by_id(process_id)
            if not (session and (browser := await session.session_browser())):
                return ApiFailResponse(message="this session has no browser", status_code=400)
            if not url and not browser_drivers.owned_by_flowpad(browser):
                return ApiFailResponse(
                    message="nothing was shown: Flowpad cannot see the pages open in the user's own browser. "
                            'Name the page: flow browser front "<address>"', status_code=400)
            if not url and session.browser_tab and (held := await BrowserTab.get_by_id(session.browser_tab)):
                url, tab = held.url or "", held.target or ""
        in_flowpad = setup and browser_drivers.setup_in_flowpad(browser)
        if url and not url.startswith(("https://", "http://")):
            return ApiFailResponse(message=f"not a web page: {url!r}", status_code=400)
        page = await asyncio.to_thread(browsers.setup_url, browser, self.id, in_flowpad=in_flowpad) if setup else url
        # A driver set up in a Flowpad tab: the page comes back for the app to show.
        if in_flowpad:
            return ApiSuccessResponse(data={"browser": browser, "opened": False, "url": page})
        try:
            await asyncio.to_thread(browsers.open_browser, browser, page, front, tab)
        except (AgentBrowserError, BrowserProfileError) as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"browser": browser, "opened": True})

    @action.post(action_name="browser-create")
    async def browser_create_action(self, name: str = "", app: str = "") -> "ApiResponse":
        """`POST /project/<id>/browser-create {name, app}` — make a browser of Flowpad's own on this computer, with
        an empty profile of its own (``browsers.create_browser``). Not opened and not selected."""
        from flow_sdk import browsers  # noqa: PLC0415

        try:
            made = await asyncio.to_thread(browsers.create_browser, name, app)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"browser": made.model_dump(mode="json")})

    @action.post(action_name="browser-delete")
    async def browser_delete_action(self, browser: str = "") -> "ApiResponse":
        """`POST /project/<id>/browser-delete {browser}` — delete a browser made here, with its profile and the
        sign-ins in it (``browsers.delete_browser``). Any other browser is refused."""
        from flow_sdk import browsers  # noqa: PLC0415
        from flow_sdk.core.agent_browser import AgentBrowserError  # noqa: PLC0415

        try:
            deleted = await browsers.delete_browser(browser)
        except (ValueError, AgentBrowserError) as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"browser": deleted})

    @action.post(action_name="browser-name")
    async def browser_name_action(self, browser: str = "", name: str = "") -> "ApiResponse":
        """`POST /project/<id>/browser-name {browser, name}` — what a person calls a browser on
        this computer. Naming a browser of their own is what sets it up, so that name cannot be
        cleared; "" on one of Flowpad's goes back to its title. Its id never changes. With no
        browser selected on this computer yet, the one this name sets up becomes it."""
        from flow_sdk import browsers  # noqa: PLC0415

        if refused := self._not_a_browser(browser):
            return refused
        from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415

        def save() -> str:
            from flow_sdk.core import browser_drivers  # noqa: PLC0415

            sets_it_up = browser_drivers.needs_name(browser)
            browsers.rename_browser(browser, name)
            # The first browser a person sets up is the one they mean: it becomes the selected one.
            # Renaming one that is already set up selects nothing.
            return browser_choice.select_if_none(browser) if sets_it_up else browser_choice.selected_browser()

        try:
            selected = await asyncio.to_thread(save)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"browser": browser, "name": name.strip(), "selected": selected})

    @action.post(action_name="browser-hidden")
    async def browser_hidden_action(self, browser: str = "", hidden: bool = True) -> "ApiResponse":
        """`POST /project/<id>/browser-hidden {browser, hidden}` — take a browser off this
        computer's list, or put it back. Flowpad stops offering it; nothing is uninstalled."""
        from flow_sdk import browsers  # noqa: PLC0415

        if refused := self._not_a_browser(browser):
            return refused
        await asyncio.to_thread(browsers.hide_browser, browser, hidden)
        return ApiSuccessResponse(data={"browser": browser, "hidden": hidden})

    @action.post(action_name="browser-reset")
    async def browser_reset_action(self, browser: str = "") -> "ApiResponse":
        """`POST /project/<id>/browser-reset {browser}` — forget all this computer knows about a
        browser, so it is set up again from scratch. Nothing is uninstalled."""
        from flow_sdk import browsers  # noqa: PLC0415

        if refused := self._not_a_browser(browser):
            return refused
        await asyncio.to_thread(browsers.reset_browser, browser)
        return ApiSuccessResponse(data={"browser": browser})

    @staticmethod
    def _not_a_browser(browser: str) -> "ApiResponse | None":
        """The refusal for a value that names no browser (a driver's name names several)."""
        from flow_sdk.browsers import browser_id_of  # noqa: PLC0415

        return (
            None
            if browser_id_of(browser)
            else ApiFailResponse(message=f"{browser!r} is not a browser (`flow browser list`)", status_code=400)
        )

    async def _reindex_manifest(self) -> None:
        """Re-index ``project_manifest.json`` after a field write. The row is the
        projection every reader queries (the home-page picker, Credentials), and
        nothing else re-indexes it — without this a saved value stays invisible."""
        from flow_sdk.builtin.project_manifest import ensure_manifest_indexed  # noqa: PLC0415

        await ensure_manifest_indexed(self)

    async def _own_asset(self, typeid: str) -> Entity | None:
        """The entity ``typeid`` names, if it lives in this Project or a direct
        context folder (the auto-launch boundary), else ``None``."""
        try:
            asset = await Entity.get_by_typeid(typeid)
        except ValueError:  # an unregistered type
            return None
        if asset is None or not assets_under_roots([asset], self.direct_context_roots()):
            return None
        return asset

    async def index_missing_assets(
        self, key: str, types: set[str], wanted: "Callable[[AssetCandidate], bool]", *, once: bool = True
    ) -> None:
        """Index the repo assets an open loads by itself — those of ``types`` that
        ``wanted`` picks under this project's roots — when their rows are missing.

        The project's first index runs detached (``activate``), so on the first open of a
        folder a decision that reads these rows (the home page, agent auto-launch) would
        look before they exist. This indexes only what ``wanted`` picks, and only when its
        row is missing; once one pass under ``key`` leaves nothing missing, later calls
        return at once — unless ``once`` is False, for assets that keep appearing while the
        project is open (an app the agent has just built): every call looks again. It follows the walk's rules — a protected folder only on consent
        (an open is a foreground ask), a borrowed checkout read-only — and is deliberately
        independent of the auto-index preference: the open itself needs these rows.
        Never raises: the open goes on without them.
        """
        if once and (self.id, key) in _LOAD_READY:
            return
        from flow_sdk.assets.scanning import scan_repo_tree  # noqa: PLC0415
        from flow_sdk.builtin.folder import Folder  # noqa: PLC0415
        from flow_sdk.fs_store.indexer.special_folders import IndexDecision, gate_root  # noqa: PLC0415
        from flow_sdk.fs_store.reindex import reindex_paths  # noqa: PLC0415
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        def picked() -> list[tuple[str, str]]:
            infos = SchemaRegistry.repo_family_to_info()
            return [
                (root, str(candidate.path))
                for root in self.direct_context_roots()
                if gate_root(root, foreground=True) is IndexDecision.WALK
                for candidate in scan_repo_tree(Path(root), infos, types=types).candidates
                if candidate.included and wanted(candidate)
            ]

        try:
            missing: dict[str, list[str]] = {}
            for root, path in await asyncio.to_thread(picked):
                if await Entity.get_by_asset_ref(path, resolve_containing=True, strict=True) is None:
                    missing.setdefault(root, []).append(path)
            borrowed = await Folder.borrowed_checkout_paths() if missing else set()
            for root, paths in missing.items():
                await reindex_paths(paths, write=root not in borrowed)
            if once:
                _LOAD_READY.add((self.id, key))
        except Exception:  # noqa: BLE001 — an asset that cannot index never blocks the open
            log.warning("load-time assets %s of project %s could not be indexed", key, self.id, exc_info=True)

    async def refresh_pulled_assets(self) -> None:
        """Refresh this checkout's asset projections before deciding what to open.

        A Git pull changes the sources without going through an editor: ``reconcile_under``,
        read-only -- imported identities and bytes belong to the publisher, not to this
        checkout's index.
        """
        from flow_sdk.fs_store.indexer.special_folders import IndexDecision, gate_root  # noqa: PLC0415
        from flow_sdk.fs_store.reindex import reconcile_under  # noqa: PLC0415

        root = Path(self.fs_storage_mount_path).resolve()
        if gate_root(str(root), foreground=True) is not IndexDecision.WALK:
            raise RuntimeError("The pulled project's folder cannot be indexed")
        # What the pull added or changed is re-indexed; what it deleted takes its row with it.
        result, issues = await reconcile_under(root, write=False)
        if issues or result.skipped:
            # Best effort: the pull landed and the files are on disk. An asset that cannot index is
            # logged and left for a person to fix; it never fails the update of everything else.
            log.warning(
                "project %s: %d pulled asset(s) could not be indexed: skipped=%s issues=%s",
                self.id,
                len(result.skipped) + len(issues),
                result.skipped,
                issues,
            )
        _LOAD_READY.difference_update(key for key in tuple(_LOAD_READY) if key[0] == self.id)

    async def _index_home_page(self, typeid: str) -> None:
        """``index_missing_assets`` for the declared home page, when its row is missing."""
        from flow_sdk.fs_store.indexer.reconcile import reconcile  # noqa: PLC0415
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        home = TypeId(typeid)
        info = SchemaRegistry.get(home.type)
        if info is None:
            return
        await self.index_missing_assets(
            f"home_page:{typeid}",
            {home.type},
            lambda candidate: reconcile(info, candidate.layout, None, None, write=False) == home.id,
        )

    async def open_home_page(self) -> dict[str, Any]:
        """The declared home page's ``{asset, type}``, only if it is this project's own
        (a cloned manifest must not point Home at another project's asset); else nulls.

        A web app home is LOADED (``core/setup/load``): its shared operational run verifies
        its entry and local placement, repairing a missing endpoint. ``load_run`` names
        that background work; the view adopts it. Never place independently here, which
        would race the same placement in the load run. Never wait on the run here."""
        from flow_sdk.core.setup.load import load_project  # noqa: PLC0415

        typeid = await self.resolve_home_page_typeid()
        if typeid:
            await self._index_home_page(typeid)
        asset = await self._own_asset(typeid) if typeid else None
        lifecycle = await load_project(self, asset=asset)
        if asset is None:
            return {"asset": None, "type": None, "lifecycle": lifecycle.model_dump(mode="json")}
        answer: dict[str, Any] = {
            "asset": typeid,
            "type": asset.get_type(),
            "lifecycle": lifecycle.model_dump(mode="json"),
            "load_run": lifecycle.run,
        }
        return answer

    async def mcp_server_rows(self) -> list[dict]:
        """This project's MCP servers with their credential state — names only, never a value (a listing reads
        no vault value either)."""
        from flow_sdk.builtin.mcp_credentials import linked_servers, resolve_mcp_env  # noqa: PLC0415

        entries, declared = await linked_servers(self)
        _env, states = await resolve_mcp_env(self, [e.spec for e in entries], declared, read_vault=False)
        return [
            {
                "name": e.spec.name,
                "transport": e.spec.transport,
                "target": e.spec.url if e.spec.is_remote else " ".join([e.spec.command, *e.spec.args]).strip(),
                "credential": e.spec.credential,
                "state": states[e.spec.name],
                "source": e.source,
                "source_file": e.source_file,
            }
            for e in entries
        ]

    @action.get(action_name="mcp-servers")
    async def mcp_servers_action(self) -> "ApiResponse":
        """`GET /project/<id>/mcp-servers` — the project's MCP servers: name, transport, url/command,
        credential, state (ok / needs_credential / vault_sealed / unlinked). Never a value."""
        return ApiSuccessResponse(data={"servers": await self.mcp_server_rows()})

    @action.get(action_name="plugins")
    async def plugins_action(self) -> "ApiResponse":
        """`GET /project/<id>/plugins` — the plugins this project makes, as its home lists them."""
        from flow_sdk.builtin.agent_plugin import AgentPlugin  # noqa: PLC0415

        rows = await asyncio.gather(*(p.summary() for p in await AgentPlugin.of_project(str(self.id))))
        return ApiSuccessResponse(data={"plugins": [r.model_dump(mode="json") for r in rows]})

    @action.get(action_name="plugin-parts")
    async def plugin_parts_action(self) -> "ApiResponse":
        """`GET /project/<id>/plugin-parts` — what the project has that a plugin could carry."""
        from flow_sdk.plugins.parts import candidates  # noqa: PLC0415

        root = self.fs_storage_mount_path
        found = await asyncio.to_thread(candidates, Path(root)) if root else []
        return ApiSuccessResponse(data={"parts": [c.model_dump(mode="json") for c in found]})

    @action.post(action_name="create-plugin")
    async def create_plugin_action(self, name: str, parts: list[dict[str, str]]) -> "ApiResponse":
        """`POST /project/<id>/create-plugin {name, parts: [{kind, name}]}` — a new plugin of these parts."""
        from flow_sdk.builtin.agent_plugin import AgentPlugin  # noqa: PLC0415
        from flow_sdk.plugins.checks import name_ok  # noqa: PLC0415
        from flow_sdk.plugins.edit import create  # noqa: PLC0415
        from flow_sdk.schema.data_spec.agent_plugin_spec import PartKind  # noqa: PLC0415

        root = self.fs_storage_mount_path
        if not root or not name_ok(name):
            return ApiFailResponse(
                message="A plugin's name is lowercase letters, digits, dots and dashes.",
                status_code=422,
                data={"code": "name_invalid"},
            )
        chosen = [(PartKind(p["kind"]), str(p["name"])) for p in parts]
        try:
            path = await asyncio.to_thread(create, Path(root), name, chosen)
        except FileExistsError as exc:
            return ApiFailResponse(message=str(exc), status_code=409, data={"code": "exists"})
        row = await AgentPlugin.index_file(path, str(self.id))
        return ApiSuccessResponse(data={"id": str(row.id)})

    @action.post(action_name="mcp-check")
    async def mcp_check_action(self, name: str = "") -> "ApiResponse":
        """`POST /project/<id>/mcp-check {name}` — resolve the server's credential, then one MCP
        initialize + tools/list (``check_server``)."""
        from flow_sdk.builtin.mcp_credentials import STATE_UNKNOWN, check_server, linked_servers  # noqa: PLC0415

        entries, _declared = await linked_servers(self)
        spec = next((e.spec for e in entries if e.spec.name == name), None)
        if spec is None:
            detail = f"no MCP server {name!r} in this project"
            return ApiSuccessResponse(data={"ok": False, "name": name, "state": STATE_UNKNOWN, "detail": detail})
        return ApiSuccessResponse(data=await check_server(self, spec))

    @action.get(action_name="home-page")
    async def home_page_action(self) -> "ApiResponse":
        """`GET /project/<id>/home-page` — ``open_home_page``, for the loaders' redirect.

        A failure is a SUCCESS envelope carrying ``error``: the TS client unwraps a
        fail envelope to ``undefined``, which would read as "no home page"."""
        try:
            return ApiSuccessResponse(data=await self.open_home_page())
        except Exception as exc:  # noqa: BLE001 — the loader must get a stable answer, never a 500
            log.warning("project home page failed for %s: %s", self.id, exc)
            return ApiSuccessResponse(data={"asset": None, "type": None, "error": str(exc)})

    @action.get(action_name="home-page-typeid")
    async def home_page_typeid_action(self, reference: str = "") -> "ApiResponse":
        """`GET /project/<id>/home-page-typeid?reference=` — ``resolve_home_page_typeid`` alone.

        For a surface that only SHOWS the home page (the Customize card): the TypeId
        ``reference`` (default: the declared one) names in this checkout, or null.
        Unlike ``home-page`` it never loads the project. The row is indexed when
        missing, as ``open_home_page`` does, so the caller can read the asset."""
        typeid = await self.resolve_home_page_typeid(reference or None)
        if typeid:
            await self._index_home_page(typeid)
        return ApiSuccessResponse(data={"typeid": typeid})

    # ── setup: is this project ready here, and the wizard that makes it so ─────────

    @action.post(action_name="load")
    async def load_action(self, approved: bool = False, asset: str = "", display: str = "") -> "ApiResponse":
        """Load this provider; only explicit approval allows missing setup to run."""
        from flow_sdk.core.setup.load import load_project  # noqa: PLC0415

        target = await self._own_asset(asset) if asset else None
        if asset and target is None:
            return ApiFailResponse(message="The requested asset does not belong to this project", status_code=400)
        if display:
            from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415

            try:
                identity = TypeId(display)
                process = (
                    await AgenticProcess.get_by_id(identity.id) if identity.type == AgenticProcess.get_type() else None
                )
            except (ValueError, TypeError, IndexError):
                process = None
            # Any session may show any app (a mock lives in its own project); it only has to exist.
            if process is None:
                return ApiFailResponse(message=f"Display session {display} was not found", status_code=400)
        result = await load_project(self, approved=approved, asset=target, display=display)
        return ApiSuccessResponse(data=result.model_dump(mode="json"))

    @action.get(action_name="load-state")
    async def load_state_action(self, asset: str = "", validate: bool = False, display: str = "") -> "ApiResponse":
        """Observe the current provider lifecycle, without starting or approving anything. ``validate``:
        a READY verdict counts only while the app still answers where it runs (else none — load it)."""
        from flow_sdk.core.setup import load as lifecycle  # noqa: PLC0415

        result = (
            await lifecycle.validate(str(self.id), asset, display)
            if validate
            else lifecycle.load_state(str(self.id), asset=asset)
        )
        return ApiSuccessResponse(data=result.model_dump(mode="json") if result is not None else None)

    # ── the project's apps: which port each process declares, and where it runs now ────────

    async def _own_apps(self, name: str = "") -> list:
        from flow_sdk.builtin.faas.micro_app import WebApp  # noqa: PLC0415

        # The index pass runs when the person selects something, not when a folder appears: an app the
        # agent copied in a minute ago has no row yet, and "this project has no such app" sends
        # ``flow app open`` to the folder-guessing fallback. Index what is on disk before answering.
        await self.index_missing_assets("webapp", {"micro_app"}, lambda _candidate: True, once=False)
        return await WebApp.with_folder(self.id, name)

    @action.get(action_name="app-ports")
    async def app_ports_action(self) -> "ApiResponse":
        """Every process of every app here: the port it declares, its live port, and its state."""
        from flow_sdk.builtin import webapp_setup  # noqa: PLC0415

        rows: list[dict] = []
        for app in await self._own_apps():
            rows.extend({**row, "path": app.asset_ref} for row in await webapp_setup.ports(str(app.id)))
        return ApiSuccessResponse(data={"ports": rows})

    @action.post(action_name="app-stop")
    async def app_stop_action(self, app: str = "", restart: bool = False, wait: bool = False,
                              asked: bool = False) -> "ApiResponse":
        """Stop the app's processes on this machine, whoever started them; ``restart`` brings them up again
        (``app-start``)."""
        return await self._run_apps(app, stop=True, start=restart, wait=wait, asked=asked)

    @action.post(action_name="app-start")
    async def app_start_action(self, app: str = "", wait: bool = False, asked: bool = False) -> "ApiResponse":
        """Bring the app up the one way (``core/webapp/coordinator``): warm check → setup when owed → up →
        bounded recovery. Answers each app's load verdict — a running one is followed through ``load-state``,
        or waited for (``wait``). ``asked``: someone at a shell named this app (``flow app open``) — the yes
        to its own commands on this machine, which an Open alone is not."""
        return await self._run_apps(app, stop=False, start=True, wait=wait, asked=asked)

    async def _run_apps(self, app: str, *, stop: bool, start: bool, wait: bool = False,
                        asked: bool = False) -> "ApiResponse":
        from flow_sdk.builtin import webapp_setup  # noqa: PLC0415
        from flow_sdk.core.setup.load import bring_up  # noqa: PLC0415
        from flow_sdk.core.webapp import coordinator  # noqa: PLC0415
        from flow_sdk.schema.data_spec.asset_setup_spec import LoadState  # noqa: PLC0415

        found = await self._own_apps(app)
        if not found:
            return ApiFailResponse(message=f"This project has no web app named {app!r}", status_code=404)
        results = []
        for one in found:
            row: dict = {"app": one.name, "asset": str(one.typeid)}
            if stop:
                stopped = await coordinator.stop(one)
                still = [p for p in await webapp_setup.ports(str(one.id)) if p.get("port")]
                row.update(
                    ok=not still,
                    detail=stopped.detail
                    if not still
                    else f"{one.name} is still served on port {still[0]['port']} by a program Flowpad did not start",
                )
                if still:
                    results.append(row)
                    continue
            if start:
                if asked:
                    await webapp_setup.allow_commands(one)
                loaded = await bring_up(self, asset=one, wait=wait)
                page = next((p for p in await webapp_setup.ports(str(one.id)) if p["process"] == "page"), {})
                row.update(
                    ok=loaded.state is not LoadState.FAILED,
                    detail=loaded.detail,
                    port=str(page["port"]) if page.get("port") else None,
                    load=loaded.model_dump(mode="json"),
                )
            results.append(row)
        return ApiSuccessResponse(data={"apps": results})

    @action.get(action_name="app-lifecycle")
    async def app_lifecycle_action(self, app: str = "") -> "ApiResponse":
        """Each app's lifecycle record on this machine (``webapp.lifecycle``) — ``flow app status``."""
        found = await self._own_apps(app)
        if not found:
            return ApiFailResponse(message=f"This project has no web app named {app!r}", status_code=404)
        return ApiSuccessResponse(
            data={"apps": [{"app": one.name, "asset": str(one.typeid), "lifecycle": one.lifecycle} for one in found]}
        )

    @action.post(action_name="app-handling")
    async def app_handling_action(
        self, app: str = "", fingerprint: str = "", handling: dict | None = None, test: bool = False
    ) -> "ApiResponse":
        """Add a learned handling to an app (``flow app handling add``), or only test it (``test``): it must match
        the failure ``fingerprint`` names (the app's open failure, or one in its failure log)."""
        from flow_sdk.core.webapp import handling as handlings  # noqa: PLC0415
        from flow_sdk.core.webapp import record  # noqa: PLC0415
        from flow_sdk.schema.data_spec.webapp_lifecycle_spec import WebappHandlingSpec  # noqa: PLC0415

        found = await self._own_apps(app)
        if len(found) != 1:
            return ApiFailResponse(message=f"Name one web app of this project (got {app!r})", status_code=404)
        one = found[0]
        proof = handlings.proof_of(one.asset_ref, fingerprint, record.read(str(one.id)))
        if proof is None:
            return ApiFailResponse(
                message=f"No failure with fingerprint {fingerprint!r} for {one.name}", status_code=404
            )
        try:
            spec = WebappHandlingSpec.model_validate(handling or {})
            if test:
                return ApiSuccessResponse(
                    data={
                        "matches": handlings.matches(
                            spec
                            if (spec.fingerprint or spec.pattern)
                            else spec.model_copy(update={"fingerprint": proof.fingerprint}),
                            proof,
                        ),
                        "failure": proof.model_dump(mode="json"),
                    }
                )
            added = handlings.add(one.asset_ref, spec, proof=proof)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=422)
        return ApiSuccessResponse(
            data={"added": added.model_dump(mode="json"), "file": str(handlings.file_of(one.asset_ref))}
        )

    @action.get(action_name="setup-requirements")
    async def setup_requirements_action(self, include_ready: bool = False) -> "ApiResponse":  # noqa: ARG002
        """`GET /project/<id>/setup-requirements` — ``ready``, what is left to set up, and the gaps. Every MUST value
        and needed connection counts; OPTIONAL values never do. Names only. The stored ``setup`` part of this project's
        status (``core/project_status``), refreshed first when it is due; it always lists what is set up and each
        step's tree node too, so ``include_ready`` is accepted for old callers and changes nothing."""
        from flow_sdk.core.project_status import SETUP, fresh  # noqa: PLC0415

        part = await fresh(str(self.id), SETUP)
        if part.value is None:  # never answered here; a failed recheck still has its last answer
            return ApiFailResponse(message=f"Couldn't check what this project needs here: {part.error or 'no answer'}")
        return ApiSuccessResponse(data=part.value)

    @action.post(action_name="setup")
    async def setup_action(self, root: str = "") -> "ApiResponse":
        """`POST /project/<id>/setup {root?}` — set the project up here (its setup tree, leaf first); its
        questions come to the app. ``root`` sets up one node of the tree and what it needs (a source, a web
        app). Answers at once with the run's address, which a screen claims to draw them in place."""
        from flow_sdk.builtin.project_setup import start_setup  # noqa: PLC0415
        from flow_sdk.core.wizard.first_run import FirstRunPending  # noqa: PLC0415

        try:
            return ApiSuccessResponse(data={"run": await start_setup(self, root=root)})
        except FirstRunPending as exc:
            return ApiFailResponse(message=str(exc), status_code=412, data={"error_code": exc.code})

    @action.post(action_name="setup-stop")
    async def setup_stop_action(self, root: str = "") -> "ApiResponse":
        """`POST /project/<id>/setup-stop {root?}` — stop the setup run going here. Answers ``{stopped}``."""
        from flow_sdk.builtin.project_setup import stop_setup  # noqa: PLC0415

        return ApiSuccessResponse(data={"stopped": await stop_setup(str(self.id), root)})

    @action.post(action_name="setup-skip")
    async def setup_skip_action(
        self, typeid: str = "", scope: str = "local", name: str = "", note: str = "", group: Optional[str] = None
    ) -> "ApiResponse":
        """`POST /project/<id>/setup-skip {typeid, scope, name?, group?, note?}` — skip a setup requirement:
        ``local`` marks its record on this machine; ``always`` removes its asset from the project and stages
        that in git (a dependency: ``typeid`` is the project's and ``name`` the dependency's). Answers with the
        readiness that follows."""
        from flow_sdk.builtin.project_setup import SkipRefused, readiness_of, skip_requirement  # noqa: PLC0415
        from flow_sdk.request_context.json_body import current_user_id  # noqa: PLC0415

        if not typeid:
            return ApiFailResponse(message="typeid is required", status_code=400)
        try:
            await skip_requirement(self, typeid, scope=scope, name=name, group=group, note=note, by=current_user_id())
        except SkipRefused as exc:
            return ApiFailResponse(message=str(exc), status_code=409)
        return ApiSuccessResponse(data=(await readiness_of(self)).model_dump(mode="json"))

    @action.post(action_name="setup-automation")
    async def setup_automation_action(self, typeid: str = "", on: bool = True) -> "ApiResponse":
        """`POST /project/<id>/setup-automation {typeid, on}` — turn one of this project's automations on or off
        on THIS machine (never in its file). Answers with the readiness that follows."""
        from flow_sdk.builtin.project_setup import SkipRefused, decide_automation, readiness_of  # noqa: PLC0415

        if not typeid:
            return ApiFailResponse(message="typeid is required", status_code=400)
        try:
            await decide_automation(self, typeid, bool(on))
        except SkipRefused as exc:
            return ApiFailResponse(message=str(exc), status_code=409)
        return ApiSuccessResponse(data=(await readiness_of(self)).model_dump(mode="json"))

    @action.post(action_name="setup-unskip")
    async def setup_unskip_action(self, typeid: str = "", name: str = "", group: Optional[str] = None) -> "ApiResponse":
        """`POST /project/<id>/setup-unskip {typeid, name?, group?}` — undo a local skip and return readiness."""
        from flow_sdk.builtin.project_setup import SkipRefused, readiness_of, unskip_requirement  # noqa: PLC0415

        if not typeid:
            return ApiFailResponse(message="typeid is required", status_code=400)
        try:
            await unskip_requirement(self, typeid, name=name, group=group)
        except SkipRefused as exc:
            return ApiFailResponse(message=str(exc), status_code=409)
        return ApiSuccessResponse(data=(await readiness_of(self)).model_dump(mode="json"))

    @classmethod
    @action.get(action_name="last-active")
    async def last_active_action(cls) -> "ApiResponse":
        """`GET /project/last-active` — ``{"project_id"}`` of the project this instance was last used in
        (:meth:`get_last_active`, the project the app opens on), ``None`` when there is none. What a CLI
        command outside any project folder scopes a new asset to, the way the app scopes it to the open one."""
        project = await cls.get_last_active()
        return ApiSuccessResponse(data={"project_id": str(project.id) if project else None})

    @action.get(action_name="status")
    async def status_action(self, parts: str = "") -> "ApiResponse":
        """`GET /project/<id>/status?parts=setup,...` — this project's stored status, at once. Every asked part that
        is missing, old or stale starts refreshing behind the answer and is pushed on the Project row when it lands."""
        from flow_sdk.core.project_status import read  # noqa: PLC0415

        return ApiSuccessResponse(data=read(str(self.id), parts.split(",") if parts else None).model_dump(mode="json"))

    @action.get(action_name="setup-run")
    async def setup_run_action(self, root: str = "") -> "ApiResponse":
        """`GET /project/<id>/setup-run?root=` — whether the setup is running, and its tree so far."""
        from flow_sdk.builtin.project_setup import setup_run  # noqa: PLC0415

        return ApiSuccessResponse(data=setup_run(str(self.id), root))

    @staticmethod
    def _read_brand(raw: Any, root: "Path") -> dict[str, Any] | None:
        """Validate a ``brand`` block from ``string.json``, or ``None``.

        Shape (every key optional)::

            {"name", "tagline", "accent", "logo", "logo_dark"}

        ``logo`` / ``logo_dark`` are REPO-RELATIVE paths (e.g. ``brand/mark.svg``)
        and are surfaced only when the file actually exists, so a consumer can
        hand the path straight to the ``fs`` download action without a probe.
        Unlike ``home.png`` this accepts any extension — the desk names the file,
        which is what lets a portal ship an SVG.

        Paths that escape the project root are dropped: this data comes from a
        cloned third-party repo, and the download action would happily serve
        ``../../.ssh/id_rsa``. Returns ``None`` when nothing usable survives, so
        "has a brand" is a single truthiness check at every call site.
        """
        if not isinstance(raw, dict):
            return None

        def _text(key: str) -> str | None:
            value = raw.get(key)
            return value.strip() if isinstance(value, str) and value.strip() else None

        # Resolved once, not per key: both logo lookups compare against it.
        try:
            root_resolved = root.resolve()
        except OSError:
            return None

        def _asset(key: str) -> str | None:
            rel = _text(key)
            if not rel:
                return None
            candidate = (root / rel).resolve()
            try:
                # `is_relative_to` is the containment check; `resolve()` above
                # collapses any `..` first so a traversal cannot slip past it.
                if not candidate.is_relative_to(root_resolved) or not candidate.is_file():
                    return None
            except OSError:
                return None
            return rel.lstrip("/")

        brand = {
            "name": _text("name"),
            "tagline": _text("tagline"),
            "accent": _text("accent"),
            "logo": _asset("logo"),
            "logo_dark": _asset("logo_dark"),
        }
        return brand if any(brand.values()) else None

    @computed_field
    @property
    def hidden(self) -> bool:
        """App-managed project: infrastructure the user visits, never works in.

        The ONE answer to "is this one of ours", published so no client holds a
        second copy of the rule — the same reason ``context_roots`` is
        serialized. ``is_hidden_project`` decides it (SDK-shipped path, the
        agent mount root, a helpdesk portal checkout, or the ``system`` flag),
        and it has to be COMPUTED rather than stored: the portal is recognised
        by where it lives, which is why ``helpdesk-ensure`` deliberately does
        not stamp ``system`` on it (that flag means "SDK-shipped", and would be
        a lie), and why rows minted by the per-cwd project walk carry no flag
        at all.

        The frontend needs it for more than list filtering: a hidden project
        must never become the CURRENT project, or opening the help desk
        silently switches the footer, the workdir and every project-scoped
        action out of the project the user was actually in.
        """
        from flow_sdk.config import is_hidden_project  # noqa: PLC0415

        mount = self.fs_storage_mount_path or ""
        return is_hidden_project(mount, self.system, canonical=stored_mount_keys([mount]).get(mount))

    @computed_field
    @property
    def folder_name_mismatch(self) -> str | None:
        """The mount folder's own name when it is not the project's name, else None.

        A rename changes the name, never the folder (the path keys sessions,
        records and discovery), so the two drift apart; the UI flags the drift.
        Compared as ``project_name_key``, so "sales desk" in ``sales-desk/`` matches."""
        mount = self.fs_storage_mount_path
        if not mount or self.hidden:
            return None
        folder = PurePosixPath(mount).name
        return folder if folder and project_name_key(folder) != project_name_key(self.name) else None

    @computed_field
    @property
    def context_dir_infos(self) -> list[dict[str, str | bool]]:
        """Per-context-folder info the UI needs beyond the bare path.

        Same sync sidecar walk as ``include_dirs`` (and the same ordering),
        plus the ``origin_kind`` stamped at link time ("git" / "local") so the
        UI can render git-backed folders distinctly, and the linked Folder's
        ``typeid`` so the UI can reference the folder entity (e.g. as a
        message attachment chip). Entries linked before the stamp existed —
        and legacy stashed dirs — default to "local".
        """
        out: list[dict[str, str | bool]] = []
        seen: set[str] = set()
        for tid in self.context_of_type("folder", bucket="both"):
            entry = self.get_context_entry_data(tid) or {}
            p = entry.get("path")
            if isinstance(p, str) and p and p not in seen:
                seen.add(p)
                out.append(
                    {
                        "path": p,
                        "origin_kind": str(entry.get("origin_kind") or "local"),
                        "typeid": str(tid),
                        "dependency": str(entry.get("dependency") or ""),
                        "required": bool(entry.get("required", True)),
                        "local": bool(entry.get("local", False)),
                        "via": str(entry.get("via") or ""),
                    }
                )
        return out

    @model_validator(mode="after")
    def set_fs_storage_mount_path(self):
        """Resolve a safe mount path and create its folder when needed."""
        # A remote mirror (a project shared TO this instance) has no local
        # working directory — it lives under the sharer's cwd on their machine,
        # not ours. Never derive a mount path from its display name or mkdir a
        # folder for it; that would materialize a bogus directory named after the
        # project on every recipient. Only canonicalize an explicit path below.
        if self.remote and not self.fs_storage_mount_path:
            return self
        # A row read back from the database holds the path this validator already resolved when
        # it was written. Resolving it again is filesystem work on every load of every project.
        if self.fs_storage_mount_path and stored_row_load_active():
            return self
        if self.name and not self.fs_storage_mount_path:
            if os.path.isabs(self.name) or ntpath.isabs(self.name):
                # Name is an absolute path - use it directly as mount path
                self.fs_storage_mount_path = self.name
                self.name = ntpath.basename(self.name.rstrip("/\\"))
            elif "/" in self.name or "\\" in self.name:
                # Name is a VFS-relative path - convert to absolute OS path
                # VFS root maps to OS root ("/" on Unix, "C:\" on Windows)
                if sys.platform == PLATFORM_WIN32:
                    drive = os.path.splitdrive(str(_workspace_root()))[0]
                    os_root = drive + os.sep
                else:
                    os_root = os.sep
                relative_name = self.name.lstrip("/\\")
                self.fs_storage_mount_path = os.path.normpath(os.path.join(os_root, relative_name))
                self.name = os.path.basename(self.fs_storage_mount_path)
            else:
                # Simple name like "my_first_project"
                leaf = os.path.basename(self.name)
                self.fs_storage_mount_path = os.path.join(str(_workspace_root()), leaf)

        # Retain protected legacy paths so the model carries one truthful source
        # value. They remain readable for cleanup/migration, but must never be
        # created, canonicalized, recovered, or recursively deleted.
        if self.protected_path:
            return self

        # Canonicalize only; the folder is created on first save (``_ensure_mount_dir``).
        if self.fs_storage_mount_path:
            self.fs_storage_mount_path = canonical_posix_path(self.fs_storage_mount_path)
        return self

    def _ensure_mount_dir(self) -> None:
        """Create the source folder for a project being persisted for the first time.

        Runs on first ``save`` only, never from the validator: a validator runs
        on EVERY load, so a mkdir there re-materialized the folder of a project
        mid-delete (``_delete_with_children`` rmtree's it, then unindex
        re-instantiates the row) and left an empty directory behind for every
        deleted or never-materialized project. Protected legacy paths are never
        created. Failure is non-fatal and expected for discovered/external roots
        (e.g. decoded Claude project paths on read-only mounts), so it logs at
        debug level only.
        """
        mount = self.fs_storage_mount_path
        if not mount or self.protected_path:
            return
        try:
            os.makedirs(mount, exist_ok=True)
        except OSError as e:
            logging.debug(f"Project: could not create mount path {mount!r}: {e}")

    @classmethod
    def derive_id_for_path(cls, path: str) -> str | None:
        """Legacy record ``project_id`` alias for a mount path.

        ``Project.id`` is the canonical entity id used by UI scope filters and
        project routes. Existing fs-record rows may still be stamped with this
        path-derived uuid5 before a Project row exists, so scope resolution
        keeps accepting it as a record-match alias. ``None`` when no path is
        given.
        """
        return legacy_project_scope_id(path)

    @classmethod
    def _row_id_policy(cls, data: dict) -> str:
        """Return an opaque uuid4 entity id for this Project.

        Project entity ids are random uuid4, like every other entity — so a
        project can be shared under its own id (the Conversation model). The
        canonical ``fs_storage_mount_path`` is still the natural key, but dedup
        is the job of ``find_by_cwd`` (a lookup), NOT of a path-derived id.
        ``derive_id_for_path`` lives on only as a record-match *alias* (records
        stamped with it still resolve via ``record_projects``); it must never
        become the entity id again.

        Order of precedence:
          1. ``data['id']`` if it's a valid entity id (v4/v5 — a caller/materialize
             pre-mint, or an existing v5 project being reconstructed pre-migration).
          2. Random uuid4.

        Uses ``is_valid_entity_id`` (the v4/v5 mint/adopt gate), NOT ``is_valid_uuid``:
        a foreign non-v4/v5 id (e.g. a client-supplied v7) must not be adopted as an
        entity id. Deliberately keeps this override rather than inheriting the base —
        the base derives ``uuid5(type:id)`` from a non-uuid slug, which would
        reintroduce a v5 project id.
        """
        from flow_sdk.api.api_types.identifier import is_valid_entity_id

        rid = data.get("id") or ""
        if rid and is_valid_entity_id(rid):
            return rid
        return mint_uuid()

    async def inline_credential(self, name: str) -> Optional["CredentialSpec"]:
        """The inline declaration an installed root supplies for an explicit credential setup."""
        from flow_sdk.builtin.project_setup import _needs_of_roots  # noqa: PLC0415

        pack = (await _needs_of_roots(self)).packs.get(name)
        return pack.inline if pack else None

    def env_file_path(self, environment: Optional[str] = None) -> "Path | None":
        """This project's env file for ``environment`` (default ``development``: ``.env.local``), or
        ``None`` when the project has no folder on this machine. The one credential values are
        WRITTEN to; the env files the project declares (``set-env-files``) are only read."""
        from flow_sdk.builtin.credential_store import project_scope  # noqa: PLC0415
        from flow_sdk.builtin.env_local_store import env_local_path  # noqa: PLC0415
        from flow_sdk.schema.data_spec.credential_contract import normalize_environment  # noqa: PLC0415

        return env_local_path(project_scope(self).root, normalize_environment(environment))

    @classmethod
    async def in_workspace_folder(cls, group: str, name: str, someone=None) -> "Project":
        """The project in ``<agent workspace>/<group>/<name>``: made with its folder on first ask, found again by the
        folder's path (its natural key) after."""
        from flow_sdk.config import StorageProvider, agent_workspace_root  # noqa: PLC0415
        from flow_sdk.fs_store.path_utils import canonical_posix_path  # noqa: PLC0415
        from flow_sdk.sources.files import safe_name  # noqa: PLC0415

        folder = agent_workspace_root() / group / safe_name(name, fallback=group)
        folder.mkdir(parents=True, exist_ok=True)
        canonical = canonical_posix_path(str(folder))
        project = await cls.find_by_cwd(canonical)
        if project is None:
            project = cls(
                type="project",
                name=await cls.free_name(name),
                fs_storage_mount_path=canonical,
                fs_storage_provider=StorageProvider.LOCAL.value,
            )
            await project.save(someone)
        return project

    @classmethod
    async def find_by_cwd(cls, cwd: str) -> "Project | None":
        """The Project whose ``fs_storage_mount_path`` is the given cwd, or ``None``.

        This is the natural key for project dedup. Callers that mint a fresh
        Project should always check find_by_cwd first; idempotent upsert is
        ``find_by_cwd or save-new``.

        The natural key is QUERIED, never scanned: a mount is stored canonical
        (the validator on write; ``_tidy_project_rows`` at startup for a row
        older than that), so a miss on the query is a miss. A turn in a new
        folder is always a miss, and scanning every project there froze the
        event loop once an eval had left 2,600 of them (2026-12-13).
        """
        if not cwd:
            return None
        if not is_valid_project_folder(cwd):
            return None
        return next(iter(await cls._mount_owners(canonical_posix_path(cwd))), None)

    @classmethod
    async def _mount_owners(cls, canonical: str) -> list["Project"]:
        """Projects whose stored mount IS ``canonical`` — the indexed EQ query only.

        The one natural-key read shared by ``find_by_cwd``, the create hook and
        the save-time warning. Mounts are written canonical, so no scan."""
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        matches = await cls.get_all(
            QueryFilter(match=ExpressionNode(op=QueryOp.EQ, operands=["fs_storage_mount_path", canonical]))
        )
        return [p for p in matches if p.fs_storage_mount_path and is_valid_project_folder(p.fs_storage_mount_path)]

    @classmethod
    async def _enclosing_owners(cls, path: str) -> list["Project"]:
        """Projects whose mount is a PARENT folder of ``path``, nearest first — one indexed IN query
        over the parents, not one query per level. Shared by the nesting refusal and the dependency
        resolver (an asset folder inside a project is that project's, never a project of its own)."""
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        parents = [str(parent) for parent in PurePosixPath(path).parents]
        matches = await cls.get_all(
            QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["fs_storage_mount_path", parents]))
        )
        owners = [p for p in matches if p.fs_storage_mount_path and is_valid_project_folder(p.fs_storage_mount_path)]
        return sorted(owners, key=lambda p: len(p.fs_storage_mount_path or ""), reverse=True)

    @staticmethod
    def _mounted_under(path: str) -> "ExpressionNode":
        """Matches exactly the projects whose folder is inside ``path`` (canonical), as a range and never a scan."""
        from flow_sdk.db.drivers.query import ExpressionNode, QueryOp  # noqa: PLC0415

        at = path.rstrip("/")
        # "0" is the character after "/": everything under the folder sorts between the two.
        return ExpressionNode(op=QueryOp.AND, operands=[
            ExpressionNode(op=QueryOp.GE, operands=["fs_storage_mount_path", f"{at}/"]),
            ExpressionNode(op=QueryOp.LT, operands=["fs_storage_mount_path", f"{at}0"]),
        ])

    @classmethod
    async def any_at_or_under(cls, path: str) -> bool:
        """Whether ``path`` (canonical) is a project's folder or holds one."""
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        at = ExpressionNode(op=QueryOp.EQ, operands=["fs_storage_mount_path", path.rstrip("/")])
        match = ExpressionNode(op=QueryOp.OR, operands=[at, cls._mounted_under(path)])
        return bool(await cls.get_all(QueryFilter(match=match, limit=1)))

    async def find_existing_for_create(self) -> "Project | None":
        """A folder is one project: a create for an owned mount resolves to its owner.
        The validator already canonicalized the mount, so only the indexed query runs."""
        if self.remote or not self.fs_storage_mount_path:
            return None
        return next(iter(await self._mount_owners(self.fs_storage_mount_path)), None)

    @classmethod
    async def index_by_mount(cls) -> dict[str, "Project"]:
        """One read → ``{canonical_mount: Project}``, for resolving MANY paths.

        ``find_by_cwd`` is one query *per call*; a caller resolving a whole tree
        of paths with it does one query per path. This is the
        object-carrying twin of ``indexer.roots.load_project_mounts()``, which
        returns ``(mount, id)`` pairs only — callers that must then read each
        project's fields (``context_dir_infos``, ``name``) need the entities.

        Read-only: a pure lookup that never mints. Callers wanting find-or-create
        want ``recover_by_path`` instead. First mount wins on a duplicate,
        matching ``find_by_cwd``'s first-match contract.
        """
        out: dict[str, Project] = {}
        for proj in await cls.get_all():
            mount = proj.fs_storage_mount_path
            if not mount or not is_valid_project_folder(mount):
                continue
            key = mount_key(mount)
            if key and key not in out:
                out[key] = proj
        return out

    @classmethod
    async def recover_by_path(cls, path: str, *, mint_in_temp: bool = True) -> "Project | None":
        """Recover (or materialize) a Project for ``path``.

        Used by ``AgenticProcess.recover_project_action`` to resurrect orphaned
        processes whose ``project_id`` references a deleted project. ``path`` is
        typically ``AgenticProcess.workdir``.

        Phase 1 — exact-match an existing Project by canonical mount_path
                  (delegates to ``find_by_cwd``).
        Phase 2 — construct a fresh Project with an opaque uuid4 id. Records
                  stamped with the path-derived alias still resolve via
                  ``record_projects`` (injected by ``resolve_project_scope``), so
                  the entity id need not equal the alias.

        Returns ``None`` when ``path`` is empty or cannot be a project folder, and — with
        ``mint_in_temp=False`` (a turn binding its process) — for a temp folder with no project
        yet, so a turn in a scratch folder mints nothing.
        """
        if not path:
            return None

        if not is_valid_project_folder(path):
            return None
        canonical = canonical_posix_path(path)

        # Phase 1: existing project at this canonical cwd.
        existing = await cls.find_by_cwd(canonical)
        if existing is not None:
            return existing
        if not mint_in_temp and not is_indexable_project_folder(path):
            return None

        # Phase 2: construct a fresh Project with an opaque uuid4 id. Records
        # stamped with the path-derived alias still resolve via ``record_projects``
        # (``derive_id_for_path`` is injected server-side by resolve_project_scope),
        # so the entity id no longer needs to equal the alias.
        proj = cls.model_validate(
            {
                "fs_storage_mount_path": canonical,
                "name": os.path.basename(canonical.rstrip(os.sep)) or canonical,
            }
        )
        proj.id = cls.allocate_id(proj.model_dump())
        await proj.save()
        return proj

    @classmethod
    async def from_record(cls, record, notify: bool = True):  # type: ignore[override]
        """Create or update a Project from a Record's meta_dict.

        Overrides ``Entity.from_record`` to dedup by canonical mount_path
        (the natural key) instead of by id (which is now an opaque uuid4).
        Without this override, every call would mint a new entity since the
        base implementation looks up by ``allocate_id``-derived id.

        Path source priority (first non-empty wins):
          1. ``fs_storage_mount_path`` — explicit field on the record's meta
          2. ``cwd`` — what ``ProjectFsRecord`` exposes (the natural key)
          3. ``real_path`` — legacy claude-project metadata
          4. ``name`` if it's an absolute path

        With (2) in place, the indexer-driven flow auto-adopts: each
        ``ProjectFsRecord`` written by ``upsert_for_cwd`` gets a matching
        ``Project`` entity created (or updated) on ``rec.sync_to_db()``.
        """
        data = record.meta_dict()
        mount_path = data.get("fs_storage_mount_path") or data.get("cwd") or data.get("real_path")
        if not mount_path:
            name = data.get("name", "")
            if name and (os.path.isabs(name) or ntpath.isabs(name)):
                mount_path = name

        if mount_path and not is_valid_project_folder(mount_path):
            return None

        # A record with no path is LOCATIONLESS — never fall through to a
        # construction from `name`. `set_fs_storage_mount_path`'s simple-name
        # branch would root it at `<agent_workspace_root()>/<name>`, which for any
        # project living outside the agent workspace silently RELOCATES it
        # there; the next PTY spawn (`os.makedirs(cwd)`) then materializes that
        # folder, so deleting it never sticks. A project whose record lost its
        # `cwd` must stay unresolved and be repaired at the source, not be
        # given an invented home. (Deriving a mount from a name is a
        # create-time affordance for a project the user is naming — never for
        # adopting a record that already describes one on disk.)
        if not mount_path:
            return None

        canonical_mp = canonical_posix_path(mount_path)
        # Two rows can share one folder: the record updates its own row, not the first one found.
        owners = await cls._mount_owners(canonical_mp)
        existing = next((p for p in owners if str(p.id) == str(data.get("id"))), next(iter(owners), None))

        if existing is not None:
            current_name = existing.name
            # Update in place — apply meta fields the entity understands.
            for k, v in data.items():
                if k in ("id", "type"):
                    continue
                # ``include_dirs`` is computed from flow.json's resolved links;
                # a stored copy from an old row means nothing.
                if k == "include_dirs":
                    continue
                field = cls.model_fields.get(k)
                if field is not None:
                    # Declared fields validate through their annotation —
                    # metadata.json carries e.g. TypeId lists as plain strings
                    # (json default=str) and must coerce back on adopt.
                    try:
                        setattr(existing, k, TypeAdapter(field.annotation).validate_python(v))
                    except Exception:
                        pass
                elif hasattr(existing, k):
                    try:
                        setattr(existing, k, v)
                    except Exception:
                        pass
            # Ensure the canonical form is what's stored.
            existing.fs_storage_mount_path = canonical_mp
            # Denormalize indexer-supplied activity hints (Path A).
            if "session_count" in data:
                existing.session_count = int(data.get("session_count") or 0)
            if "last_session_at" in data:
                existing.last_session_at = data.get("last_session_at")
            try:
                await existing.save(notify=notify)
            except DuplicateProjectNameError as e:
                # A taken name must not cost the project the rest of its refresh: it keeps the name it has.
                log.info("[project] %s keeps its name %r on refresh: %s", existing.id, current_name, e)
                existing.name = current_name
                await existing.save(notify=notify)
            return existing

        # Net-new project: opaque uuid4 entity id (via ``allocate_id``). Records
        # stamped with ``derive_id_for_path(cwd)`` still resolve via the record
        # alias, so the entity id no longer needs to equal that derived value.
        create_kwargs = {k: v for k, v in data.items() if k != "id"}
        create_kwargs["fs_storage_mount_path"] = canonical_mp
        # Drop record-only fields the Project entity doesn't carry — provenance
        # flags stay on ProjectFsRecord (backend only). Only denormalized
        # activity hints surface on the entity.
        for record_only in ("claude_project", "codex_project", "encoded_path", "last_indexed_at", "real_path", "cwd"):
            create_kwargs.pop(record_only, None)
        proj = cls(**create_kwargs)
        proj.id = cls.allocate_id(create_kwargs)
        await proj.save(notify=notify)
        return proj

    @classmethod
    def accepted_from_hub(cls, hub_row: dict, *, nulls_clear: bool = False) -> dict:
        return super().accepted_from_hub(_with_hosted_origin(hub_row), nulls_clear=nulls_clear)

    def _hub_body(self) -> dict:
        """Hub POST body for a shared project.

        The project's own (uuid4) id is the shared identity — the base body
        already emits ``id = self.id`` (same-id invariant), so no id swap. This
        override only strips local-only project fields the hub doesn't host
        (the working-dir path, the presence overlay, indexer hints).

        ``name`` travels VERBATIM: a project's display label is ``name`` on
        both sides. There is deliberately no ``name``→``title`` mapping here —
        that rename was the seam a project rename fell through (the reflected
        update PUT sends the raw request body, not this method, so the renamed
        ``name`` was dropped by the hub as an unknown field).
        """
        body = super()._hub_body()
        for local_only in (
            # The local project state (mount path, presence overlay, session counters, last_mode…) is
            # withheld by its declarations (``Sharing.PRIVATE``); these are not declared fields.
            "include_dirs",
            "context_roots",
            "context_dir_infos",
            "local_status",
        ):
            body.pop(local_only, None)
        return body

    async def ensure_on_hub(self) -> bool:
        """Publish this Project once and persist the local publication marker.

        Deploying a Project or one of its repository-backed assets is a single
        user operation. Callers must not have to manually publish the Project
        first merely to satisfy the asset publisher's parent-before-child
        ordering requirement.
        """
        if self.remote:
            return False
        await self.share()
        self.remote = True
        await self.save()
        return True

    async def publish_current(
        self, actor: "TypeId", *, agent: "Agent | None" = None, commit_changes: bool = False
    ) -> None:
        """Publish this computer's copy of the project, with *agent* registered in it: what a deployment update and
        sharing an agent send. ``commit_changes`` commits and pushes its checkout's changes before; without it they
        are refused (``AssetPublishError``)."""
        if commit_changes and await self.has_work_to_push():
            await self.commit_and_push()
        await self.ensure_on_hub()
        if agent is not None:
            await agent.ensure_on_hub(actor, force=True)
        else:
            await self.publish_files_to_hub()

    async def serve_files_from_hub(self) -> None:
        """Members clone the project's published copy, not its owner's own repository, which they may have no access
        to. Only the owner sets it: when another member shares, the project keeps the origin it has."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        hosted = await HubProxy.call("POST", BuiltinEntityType.PROJECT, str(self.id), "hosted_repo", payload={})
        try:
            await self._set_hub_origin(HubRepoOrigin(repo=hosted["repo"], rel_path="."))
        except HubError as exc:
            if exc.http_status != 403:
                raise

    async def share(
        self,
        invitees: Optional[List["ShareInvitee"]] = None,
        *,
        teams: Optional[List[str]] = None,
        note: Optional[str] = None,
        via: ShareVia = ShareVia.GIT,
        link_only: bool = False,
    ) -> "Project":
        """Publish this project to the hub, then invite people and whole teams.

        ``via=ShareVia.HUB_REPO`` (opt-in) also pushes the project's HEAD to its
        hub-hosted repository and points the hub row's origin there, so recipients
        clone it with their hub login (``publish_files_to_hub``). The default
        leaves the origin as the project's own git remote when that is on GitHub, the
        only one the hub hands to members; a project in any other git repository is
        published like ``HUB_REPO``. A publish that fails raises, invites nobody and
        leaves a project that was not linked before unlinked. ``link_only`` is for a
        caller that publishes one asset itself: the project's files are not published.

        Each new invitee gets ONE ``MembershipRequest`` via
        ``POST /graph/project/<id>/members`` — by hub user id when known, else by
        email — whose second target is a 1:1 invite conversation this client
        opens; the invite message (carrying ``note``) is posted there once the
        invite lands. ``role`` is optional per invitee (default ``member``).

        ``teams`` are ``team-<uuid>`` typeids (a bare uuid means a team). Each is
        granted on the hub as ONE group principal — never expanded into people —
        and gets one invite conversation granted to the whole team.

        People merge into one set keyed by user id, then email; the sharer,
        anyone already on the project's roster (any status, including through a
        team) and any team already granted are skipped. Person invites run with
        bounded concurrency, and one recipient's failure does not stop the
        others: the outcome is kept on ``last_share_result``. ``invite`` is the same invite step without the
        publish, for a project whose hub row already exists.
        """
        from flow_sdk.cloud_client.client import ApiConfig, FlowpadClient  # noqa: PLC0415
        from flow_sdk.core.entity.parent_share import parent_share_typeid  # noqa: PLC0415

        creds = _invite_credentials(invitees)

        parent_tid = parent_share_typeid(self)
        if parent_tid is not None:
            self.add_shared_context_entities(parent_tid, via="static")
        if self.fs_storage_mount_path:
            origin = await asyncio.to_thread(GitOrigin.for_asset_path, self.fs_storage_mount_path)
            if origin is not None:
                self.origin = origin  # SHARED: the body carries it under its hub name
        was_linked = self.remote is True
        publishes_files = via is ShareVia.HUB_REPO or (not link_only and self._origin_is_not_on_github())
        if publishes_files and not was_linked:
            await self._refuse_unfinished_git_work()
        body = self._hub_body()

        self._last_share_result = None
        async with FlowpadClient(ApiConfig.from_env(), api_key=creds.api_key) as client:
            # Idempotent, restoring the contract of the ``Entity.share`` this
            # overrides (``entity_model.py`` passes the same flag): a 409 means the
            # hub already holds a row at this id, so the create's post-condition is
            # already satisfied. Without it the publish DEAD-ENDS — the flip below
            # never runs, the local row never learns it is published, and the only
            # remediation the UI offers is the same POST that just 409'd.
            created = await client.post(build_hub_url(self.get_type()), body, idempotent=True)
            if created is None:
                await self.confirm_hub_row_is_ours(
                    remedy="A project's id lives in its folder's .flow/id, so a cloned repo carries the "
                    "original author's id: link it from the account that owns it, or give this folder a new project id."
                )
            if "remote" in type(self).model_fields:
                self.remote = True
            # Publication marker. Receiver materialization also sets ``remote``,
            # so only this line distinguishes "I published it" from "it was
            # shared to me" — which is what the push-to-cloud gate needs.
            self.hub_published_at = _now_iso()
            if publishes_files:
                published = False
                try:
                    await self.publish_files_to_hub()
                    published = True
                finally:
                    if not published and not was_linked:
                        await self._mark_not_linked()
            else:
                await self._name_own_origin_on_hub()
            if invitees or teams:
                await self._send_invites(client, creds, invitees, teams, note)
        warnings = self.share_warnings()
        if warnings:
            self._last_share_result = (self._last_share_result or ShareResultSpec()).model_copy(
                update={"warnings": warnings}
            )
        return self

    def share_warnings(self) -> list[str]:
        """What a member will be missing: every REQUIRED ``file:`` dependency is a folder on
        this machine only. Git and hub sources resolve on every member's machine."""
        from flow_sdk.assets import flow_json  # noqa: PLC0415

        root = Path(self.fs_storage_mount_path) if self.fs_storage_mount_path else None
        return [
            f"{dep.name}: {dep.source} is a folder on this machine; members will not have it"
            for dep in flow_json.read(root).entries()
            if dep.required and dep.parsed.kind == "file"
        ]

    async def publish_files_to_hub(self, *, on_conflict: OnConflict = OnConflict.UNDO) -> HubRepoOrigin:
        """Put the project folder into this project's hub-hosted repository and make that
        the hub row's origin. The LOCAL row keeps its own git origin: only recipients read
        the hub's. Git ignore rules apply even when the folder is not a checkout.

        What other members published meanwhile is kept, and written into the folder here. ``on_conflict``
        says whose version stays where both changed the same lines; by default that refuses the publish."""
        from flow_sdk.assets.git_publish import AssetPublishCode, AssetPublishError  # noqa: PLC0415
        from flow_sdk.assets.hub_repo_sync import (  # noqa: PLC0415
            git_source_state,
            remember_project,
            sync_project_with_hub,
        )
        from flow_sdk.builtin.asset_publishing import actor_author  # noqa: PLC0415
        from flow_sdk.builtin.project_manifest import ensure_manifest_indexed, ensure_project_namespace  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        mount = Path(self.fs_storage_mount_path or "")
        if not mount.is_absolute() or not mount.is_dir():  # publishing "no files" would remove everybody's
            raise AssetPublishError(AssetPublishCode.NO_FOLDER, "This project has no folder on this computer")
        if not (mount / ".git").exists():  # in a checkout a file made now is one more change to commit
            # Members get the project's name for its kinds with its files: they never make one of their own.
            await asyncio.to_thread(ensure_project_namespace, self)
            await ensure_manifest_indexed(self)
        repo = await HubProxy.call("POST", BuiltinEntityType.PROJECT, self.id, "hosted_repo", payload={})
        if not repo or not repo.get("repo"):
            raise RuntimeError("The hub has no repository for this project")
        origin = HubRepoOrigin(repo=repo["repo"], rel_path=".")
        mirror = self._hub_mirror(origin, repo.get("default_branch") or "main")
        if mirror is None:
            raise RuntimeError("Cloud login required to share through the hub repository")
        request_info = get_current_request_info()
        actor = request_info.someone_typeid if request_info else None
        try:
            synced = await sync_project_with_hub(
                mirror=mirror,
                checkout=mount,
                author=actor_author(actor),
                project_typeid=str(self.typeid),
                on_conflict=on_conflict,
            )
        except AssetPublishError as exc:
            exc.data["project_id"] = str(self.id)  # whose files the person is asked to choose between
            if "files" in exc.data:
                await self._keep_version_conflicts(exc.data["files"])
            raise
        await self._keep_version_conflicts([])
        await asyncio.to_thread(remember_project, origin.repo_id, repo=origin.repo, project_id=str(self.id))
        if synced.came_home:
            await self._files_came_home(mirror, origin.repo_id)
        state = await asyncio.to_thread(git_source_state, mount)
        if state is not None and state.unpushed:  # the others' work is a commit its own remote does not hold yet
            pushed = await (await self.git_workdir()).push_commits(on_conflict=OnConflict.UNDO)
            if not pushed.ok:  # published all the same: the footer shows what is not pushed
                logging.warning("[project] %s: published, but its own remote is behind: %s", self.id, pushed.message)
        # No origin write: the hub serves a hosted project's own repo as its origin.
        return origin

    @action.post(action_name="keep-version")
    async def keep_version_action(self) -> "ApiResponse":
        """`POST /project/<id>/keep-version {keep: mine | theirs, commit_changes?}` — publish the project's files,
        keeping that version of the lines both people changed (``version_conflicts``, or a publish refused as
        ``asset_conflict``). ``commit_changes`` commits and pushes its checkout's changes before."""
        from flow_sdk.assets.git_publish import AssetPublishError  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        keep = body.get("keep")
        if keep not in (OnConflict.MINE, OnConflict.THEIRS):
            return ApiFailResponse(message="keep is mine or theirs", status_code=400)
        try:
            if body.get("commit_changes") is True and await self.has_work_to_push():
                await self.commit_and_push()
            await self.publish_files_to_hub(on_conflict=OnConflict(keep))
        except AssetPublishError as exc:
            return ApiFailResponse(
                message=exc.actionable, status_code=exc.status_code, data={"code": str(exc.code), **exc.data}
            )
        except HubError as exc:
            return exc.fail_response("Could not publish the project")
        return ApiSuccessResponse(data={"kept": keep})

    @staticmethod
    def _hub_mirror(origin: HubRepoOrigin, branch: str = "main") -> "HubRepoMirror | None":
        """This computer's mirror of a hub-hosted repo; None when it is signed out of the cloud."""
        from flow_sdk.assets.hub_repo_sync import HubRepoMirror, mirror_root  # noqa: PLC0415
        from flow_sdk.builtin.faas.git_repo import GitRepo  # noqa: PLC0415
        from flow_sdk.cli.auth.hub_login import resolve_hub_api_key  # noqa: PLC0415
        from flow_sdk.cloud_client.transport.hub_http import hub_graph_url  # noqa: PLC0415

        token = resolve_hub_api_key(require_live=True)
        # This desktop's own hub URL, not the hub's ``clone_url``: the hub spells it
        # with ITS external host, which a box behind a proxy (Docker) cannot reach.
        clone_url = hub_graph_url("git_repo", origin.repo_id, "git")
        if not token or not clone_url:
            return None
        return HubRepoMirror(
            root=mirror_root(origin.repo_id),
            clone_url=clone_url,
            branch=branch,
            token=token,
            open_repo=GitRepo.local,
        )

    async def followed_repo(self) -> "HubRepoOrigin | None":
        """The hub repo this computer's folder of the project follows, or None. A machine signed in as an agent
        follows none: a deployment runs the version it was given until it is updated."""
        from flow_sdk.assets.hub_repo_sync import synced_repo_of  # noqa: PLC0415
        from flow_sdk.cli.app_config import get_principal  # noqa: PLC0415

        mount = Path(self.fs_storage_mount_path or "")
        if not self.remote or not mount.is_absolute() or not mount.is_dir():
            return None
        if (get_principal() or {}).get("type") == "identity":
            return None
        if isinstance(self.origin, HubRepoOrigin):
            return self.origin
        repo = await asyncio.to_thread(synced_repo_of, str(self.id))  # its author's folder: the repo it published to
        return HubRepoOrigin(repo=repo, rel_path=".") if repo else None

    async def update_files_from_hub(self) -> bool:
        """Bring what other members published into this computer's folder; whether anything came. Publishes
        nothing, and never writes over a change made here: ``version_conflicts`` says what waits for a choice."""
        from flow_sdk.assets.hub_repo_sync import update_folder_from_hub  # noqa: PLC0415

        origin = await self.followed_repo()
        mirror = self._hub_mirror(origin) if origin is not None else None
        if mirror is None:
            return False
        async with keyed_loop_lock(_FILES_UPDATE_LOCKS, str(self.id)):
            synced = await update_folder_from_hub(mirror=mirror, checkout=Path(self.fs_storage_mount_path))
            await self._keep_version_conflicts(synced.waiting if synced else [])
            if synced is None or synced.waiting:
                return False
            await self._files_came_home(mirror, origin.repo_id)
            return True

    @action.post(action_name="update-files")
    async def update_files_action(self) -> "ApiResponse":
        """`POST /project/<id>/update-files` — bring in what other members published, before one of their assets is
        opened. Answers once the files are in the folder and indexed, also when an update already runs."""
        from flow_sdk.assets.git_publish import AssetPublishError  # noqa: PLC0415

        try:
            return ApiSuccessResponse(data={"updated": await self.update_files_from_hub()})
        except AssetPublishError as exc:
            return ApiFailResponse(
                message=exc.actionable, status_code=exc.status_code, data={"code": str(exc.code), **exc.data}
            )

    async def _keep_version_conflicts(self, files: list[str]) -> None:
        """Record what waits for the person's choice, on the row as it is now: the screens of the project follow it."""
        row = await Project.get_one({"id": self.id})
        if row is not None and row.version_conflicts != files:
            row.version_conflicts = files
            await row.save()
        self.version_conflicts = files

    @classmethod
    def schedule_files_update(cls, project_id: str) -> None:
        """``update_files_from_hub`` detached: one at a time per project, and one more for what arrives meanwhile
        (a single publish announces every asset it changed)."""
        from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

        async def _run() -> None:
            try:
                project = await cls.get_one({"id": project_id})
                if project is not None:
                    await project.update_files_from_hub()
            except Exception as exc:  # noqa: BLE001 — offline, or no longer a member: the next open asks again
                logging.warning("[project] %s: files not updated from the hub: %s", project_id, exc)

        update = single_flight(_FILES_UPDATES, project_id, _run, "[project] %s: files not updated from the hub")
        create_detached_task(update, name=f"project-files-update:{project_id}")

    async def _files_came_home(self, mirror: "HubRepoMirror", repo_id: str) -> None:
        """Files other members published were written into the folder: index them, and take them as published."""
        from flow_sdk.assets.hub_repo_sync import refresh_synced_trees  # noqa: PLC0415
        from flow_sdk.builtin.agentic_process.agentic_process import _index_additional_dir  # noqa: PLC0415

        await refresh_synced_trees(mirror, repo_id)
        # A member's checkout is somebody else's repository: read only, as its set-up indexes it.
        read_only = isinstance(self.origin, HubRepoOrigin)
        await _index_additional_dir(
            self.fs_storage_mount_path, read_only=read_only, project_id=str(self.id), own=True, prune=True
        )

    def _origin_is_not_on_github(self) -> bool:
        """Whether the project's git repository is one the hub never hands to members. A GitHub reached another way
        (an SSH host alias, an Enterprise host) counts as GitHub: its files are uploaded only when asked for."""
        return isinstance(self.origin, GitOrigin) and "github" not in self.origin.provider.lower()

    async def _refuse_unfinished_git_work(self) -> None:
        """Raise what ``publish_files_to_hub`` would refuse this checkout for, before the hub has a row for it."""
        from flow_sdk.assets.hub_repo_sync import git_source_state  # noqa: PLC0415

        if not self.fs_storage_mount_path:
            return
        state = await asyncio.to_thread(git_source_state, Path(self.fs_storage_mount_path))
        refusal = state.refusal() if state is not None else None
        if refusal is not None:
            raise refusal

    async def _mark_not_linked(self) -> None:
        """The hub announces a project's row before its files are there, which marks the row here as linked: take that
        back, so the project is offered for linking again and nobody is invited to one without files."""
        self.remote = False
        self.hub_published_at = None
        row = await Project.get_one({"id": self.id})
        if row is not None and row.remote:
            row.remote = False
            await row.save()

    async def _name_own_origin_on_hub(self) -> None:
        """Tell the hub where this project's own git repository is. The hub keeps ``git_origin``
        server-owned and drops it from the create body, so its owner names it through the project's
        ``git_origin`` action. A hub without that action still took it from the body: not fatal."""
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        if not isinstance(self.origin, GitOrigin):
            return
        try:
            await self._set_hub_origin(self.origin)
        except HubError as exc:
            logging.warning("[project.share] the hub did not take %s's origin: %s", self.id, exc)

    async def _set_hub_origin(self, origin: "GitOrigin | HubRepoOrigin") -> None:
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        payload = {"git_origin": origin.model_dump(mode="json")}
        await HubProxy.call("POST", BuiltinEntityType.PROJECT, str(self.id), "git_origin", payload=payload)

    # ── git share: members use the project's private GitHub repo through the hub ──

    async def git_share(self) -> "GitShare":
        """Whether this project's git is shared with its members, as the hub reports it."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.schema.data_spec.git_share_spec import GitShare  # noqa: PLC0415

        if not self.remote:
            return GitShare()
        return GitShare.from_hub(
            await HubProxy.try_call("GET", BuiltinEntityType.PROJECT, str(self.id), action="git_share")
        )

    async def share_git(self) -> "GitShare":
        """Let this project's members clone and push its private GitHub repo through the hub.

        Their project role decides how: readers pull, editors push. The hub links the
        repo under the project and relays git with a token the Flowpad GitHub App mints
        per request for that one repo — nothing long-lived is stored, and the GitHub repo
        itself is never changed. When GitHub needs a step first the answer says which
        (``install_required`` with ``install_url``, or ``github_connect_required``); take
        it and call again. Once shared, the hub row's git origin becomes the hub's, so a
        member who accepts the project clones it through the hub.
        """
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.schema.data_spec.git_share_spec import GitShare, GitShareError  # noqa: PLC0415

        origin = await self._github_origin()
        data = await HubProxy.call(
            "POST",
            BuiltinEntityType.PROJECT,
            str(self.id),
            "git_share",
            payload={"repo": f"{origin.owner}/{origin.name}"},
        )
        share = GitShare.from_hub(data)
        if share.shared:
            if not share.git_repo:
                raise GitShareError("The hub shared the repo but did not say where it serves it")
            served = HubRepoOrigin(repo=share.git_repo, rel_path=".")
            await HubProxy.call(
                "PUT", BuiltinEntityType.PROJECT, str(self.id), payload={"git_origin": served.model_dump(mode="json")}
            )
        return share

    async def unshare_git(self) -> "GitShare":
        """Stop sharing this project's git: members can no longer fetch or push through the
        hub. Their clones keep what they have, and the GitHub repo is untouched."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.schema.data_spec.git_share_spec import GitShare  # noqa: PLC0415

        origin = await self._github_origin()
        share = GitShare.from_hub(await HubProxy.call("DELETE", BuiltinEntityType.PROJECT, str(self.id), "git_share"))
        # Members who accept the project from now on are pointed at GitHub again.
        await HubProxy.call(
            "PUT", BuiltinEntityType.PROJECT, str(self.id), payload={"git_origin": origin.model_dump(mode="json")}
        )
        return share

    async def _github_origin(self) -> GitOrigin:
        """This project's GitHub origin — what a git share is OF; ``GitShareError`` when there is none to share."""
        from flow_sdk.schema.data_spec.git_share_spec import GitShareError  # noqa: PLC0415

        if not self.remote:
            raise GitShareError("Link the project to the cloud first: its members are the hub project's members")
        origin = (
            await asyncio.to_thread(GitOrigin.for_asset_path, self.fs_storage_mount_path)
            if self.fs_storage_mount_path
            else None
        )
        if origin is None or origin.provider != "github" or not origin.owner or not origin.name:
            raise GitShareError("This project's folder has no GitHub origin to share")
        return origin

    @classmethod
    async def holding_stakeholders(cls) -> "list[Project]":
        """The projects that hold a room or a person as a stakeholder (every held entry stores its ``address``)."""
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        rows = await cls.get_all(
            QueryFilter(match=ExpressionNode(op=QueryOp.LIKE, operands=["stakeholders", "%address%"]))
        )
        return [p for p in rows or [] if p.stakeholders.rooms or p.stakeholders.profiles]

    async def set_stakeholder(
        self, kind: str, channel: str, address: str, name: Optional[str] = None, *, attached: bool = True
    ) -> "Project":
        """Attach a room (``kind="room"``) or a person's profile (``"person"``) to this project, or detach it.
        A person must be a contact the user trusts; a room attaches as it is. Idempotent."""
        from flow_sdk.builtin.user import User  # noqa: PLC0415
        from flow_sdk.schema.data_spec.message_sender_spec import MessageSender  # noqa: PLC0415

        channel, address = (channel or "").strip(), (address or "").strip()
        if kind not in ("room", "person") or not channel or not address:
            raise ValueError("A stakeholder is a room or a person, with a channel and an address.")
        if attached and kind == "person":
            contact = await User.find_by_address(channel, address)
            if contact is None or not contact.trusts(MessageSender.external(channel, address)):
                raise PermissionError("Trust this person first: only a trusted contact can be attached to a project.")
            name = name or contact.name
        async with keyed_loop_lock(
            _STAKEHOLDERS_LOCKS, str(self.id)
        ):  # two attaches at once: each reads what the other wrote
            project = await Project.get_one({"id": self.id}) or self
            held, field = project.stakeholders, "rooms" if kind == "room" else "profiles"
            current = getattr(held, field)
            if attached != held.has(kind, channel, address):
                if attached:
                    entry = (ChatRoom if kind == "room" else ContactProfile)(
                        channel=channel, address=address, name=name or None
                    )
                    kept = (*current, entry)
                else:
                    kept = tuple(e for e in current if not e.is_same(channel, address))
                project.stakeholders = held.model_copy(update={field: kept})
                await project.save()
        self.stakeholders = project.stakeholders
        return self

    async def invite(
        self,
        invitees: Optional[List["ShareInvitee"]] = None,
        *,
        teams: Optional[List[str]] = None,
        note: Optional[str] = None,
    ) -> "Project":
        """Invite people and whole teams to this ALREADY-PUBLISHED project.

        ``share``'s invite step without its publish: an invite is a membership
        grant on the hub row, so it neither re-publishes the project nor needs
        what publishing needs (a clean tree, a pushed branch, GitHub). The hub
        row must already exist. The per-person outcome is kept on
        ``last_share_result``.
        """
        from flow_sdk.cloud_client.client import ApiConfig, FlowpadClient  # noqa: PLC0415

        creds = _invite_credentials(invitees)
        self._last_share_result = None
        if invitees or teams:
            async with FlowpadClient(ApiConfig.from_env(), api_key=creds.api_key) as client:
                await self._send_invites(client, creds, invitees, teams, note)
        return self

    async def _send_invites(
        self,
        client,
        creds,
        invitees: Optional[List["ShareInvitee"]],
        teams: Optional[List[str]],
        note: Optional[str],
    ) -> None:
        """Invite each new person and grant each new team; the outcome lands on ``last_share_result``.

        A PERSON gets a project invite, then a fresh 1:1 invite conversation with
        the invite message in it. A TEAM is granted on the hub as ONE group
        principal (no expansion into people), then gets one invite conversation
        granted to the whole team, so its current and future members all read it.
        Both conversations take the generic share-message path
        (``_invite_conversation``); only the project grant is project-specific.
        """
        from flow_sdk.builtin.user import normalize_email  # noqa: PLC0415
        from flow_sdk.builtin.user import recipient_user_id as parse_recipient_user_id  # noqa: PLC0415

        people: list[_SharePerson] = []
        for inv in invitees or []:
            if inv.user_id:
                user_id = parse_recipient_user_id(inv.user_id)
                if user_id:
                    people.append(_SharePerson(user_id=user_id, roles=inv.roles))
            elif email := normalize_email(inv.email or ""):
                people.append(_SharePerson(email=email, roles=inv.roles))
        people = _merge_share_people(people)

        # A grant is idempotent in intent, but inviting someone who already
        # holds a role is a 400 on the hub, a pending invitee already has their
        # invitation, and a team already granted must not get a second
        # conversation. Read the roster once and act only on who is missing.
        roster, granted_groups = await self._hub_roster_statuses(client)
        sharer = creds.user if isinstance(creds.user, dict) else {}
        sharer_id = str(sharer.get("id") or "").strip()
        sharer_email = normalize_email(str(sharer.get("email") or ""))

        skipped: list[ShareSkippedSpec] = []
        to_send: list[_SharePerson] = []
        for person in people:
            if (sharer_id and person.user_id == sharer_id) or (sharer_email and person.email == sharer_email):
                skipped.append(ShareSkippedSpec(**person.identity(), reason="self"))
                continue
            status = roster.get(person.user_id or "") or roster.get(person.email or "")
            if status is not None:
                reason = "already_invited" if status == "pending" else "already_member"
                skipped.append(ShareSkippedSpec(**person.identity(), reason=reason))
                continue
            to_send.append(person)

        new_teams: list[str] = []
        skipped_teams: list[ShareSkippedTeamSpec] = []
        for team in teams or []:
            team_ref = share_team_ref(team)
            if team_ref is None:
                continue
            if team_ref in new_teams or any(t.team == team_ref for t in skipped_teams):
                continue
            if team_ref in granted_groups:
                skipped_teams.append(
                    ShareSkippedTeamSpec(team=team_ref, name=granted_groups[team_ref], reason="already_granted")
                )
                continue
            new_teams.append(team_ref)

        project_ref = f"project-{self.id}"
        project_name = self.name or "project"
        message_text = _invite_message_text(project_name, note)
        gate = asyncio.Semaphore(_SHARE_INVITE_CONCURRENCY)

        async def send_person(person: _SharePerson):
            async with gate:
                if person.user_id:
                    field, recipient_key = "recipient_user_id", person.user_id
                else:
                    field, recipient_key = "recipient_email", person.email
                # The hub emails this invite, so its link lands on the project.
                request = {
                    field: recipient_key,
                    "invitation_targets": [
                        {
                            "typeid": project_ref,
                            "roles": person.roles if person.roles is not None else [PROJECT_DEFAULT_INVITE_ROLE],
                        }
                    ],
                    # Set on the invitation rather than left to the hub's
                    # fallback, so it holds whichever target the hub picks.
                    "callback_override": project_share_landing_path(self.id),
                }
                if note and note.strip():
                    request["message"] = note.strip()
                try:
                    await client.post(build_hub_url(self, action="members"), request)
                except ValueError as exc:  # any non-200 (``FlowpadClient._unwrap``)
                    return ShareFailedSpec(**person.identity(), status=_hub_status_of(exc), message=str(exc))
                # The hub posts the invite into the 1:1 conversation between sharer and person, as
                # it does for every share — no second conversation from here.
                return ShareInvitedSpec(**person.identity())

        async def grant_team(team_ref: str):
            # The hub emails each person in the team the same invite a person gets,
            # so the link and note ride on the project grant, as in ``send_person``.
            request = {
                "principal": team_ref,
                "invitation_targets": [{"typeid": project_ref, "roles": [PROJECT_DEFAULT_INVITE_ROLE]}],
                "callback_override": project_share_landing_path(self.id),
            }
            if note and note.strip():
                request["message"] = note.strip()
            try:
                await client.post(build_hub_url(self, action="members"), request)
            except ValueError as exc:
                return ShareFailedTeamSpec(team=team_ref, status=_hub_status_of(exc), message=str(exc))
            # The grant landed; the conversation only delivers the invite message.
            conversation_id = await self._invite_conversation(
                client, project_name, message_text, notify_by_email=False, principals=[team_ref]
            )
            return ShareGrantedTeamSpec(team=team_ref, conversation_id=conversation_id)

        person_outcomes = await asyncio.gather(*(send_person(p) for p in to_send))
        # Teams run one at a time: a share names a handful of them, and each
        # costs a grant plus its conversation.
        team_outcomes = [await grant_team(team_ref) for team_ref in new_teams]

        self._last_share_result = ShareResultSpec(
            invited=[o for o in person_outcomes if isinstance(o, ShareInvitedSpec)],
            skipped=skipped,
            failed=[o for o in person_outcomes if isinstance(o, ShareFailedSpec)],
            granted_teams=[o for o in team_outcomes if isinstance(o, ShareGrantedTeamSpec)],
            skipped_teams=skipped_teams,
            failed_teams=[o for o in team_outcomes if isinstance(o, ShareFailedTeamSpec)],
        )
        if self._last_share_result.invited or self._last_share_result.granted_teams:
            # The hub's roster just changed. This row's ``members`` is a cache of it: without this
            # read the sender's own member list stays as it was before the invite.
            from flow_sdk.server.routes._hub_reflect import mirror_hub_response_into_local  # noqa: PLC0415

            if roster := await _hub_roster(str(self.id)):
                await mirror_hub_response_into_local(self, "members", roster)

    async def _invite_conversation(self, client, title: str, text: str, **admit) -> str | None:
        """Deliver the invite message the way any shared entity is sent: a new
        conversation shared to the invitee (``Conversation.share``, ``admit`` =
        its recipient / principal / email options), then the message carrying
        ``project-<id>`` (``handle_add_message``, the ``add_message`` handler).
        Root-level on purpose: a project's child conversation is readable by
        every project member, which would leak the note. The project grant
        already landed, so this is best-effort: ``None`` when the conversation
        could not be shared — it is removed — and its id otherwise, even when
        only the message failed.
        """
        from flow_sdk.app.actions.notification_action import handle_add_message  # noqa: PLC0415
        from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
        from flow_sdk.builtin.user import User  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse  # noqa: PLC0415

        local = await User.get_local()
        someone_typeid = str(local.typeid) if local else None
        # The sharer is on the roster from the first save: the row reaches the stream inbox
        # seconds before the hub roster or the invite message, and with neither it
        # read "Unknown". The hub never receives this list (``_hub_body`` drops it).
        sharer = await User.current_sender_participant()
        conversation = Conversation.model_validate({"title": title, "status": "open", "members": [sharer]})
        conversation.id = Conversation.allocate_id(conversation.model_dump())
        try:
            await conversation.save(someone_typeid)
            await conversation.share(**admit)
            conversation.remote = True
            await conversation.save(someone_typeid)
        except Exception as exc:  # noqa: BLE001 — reported as "invited, no conversation"
            logging.warning("[project.share] invite conversation (%s) failed: %s", ", ".join(sorted(admit)), exc)
            await conversation.discard_invite_conversation(client)
            return None
        sent = await handle_add_message(
            {"conversation_id": conversation.id, "message": text, "asset_references": [f"project-{self.id}"]},
            someone_typeid,
        )
        if isinstance(sent, ApiFailResponse):
            logging.warning("[project.share] invite message in %s failed: %s", conversation.id, sent.message)
        return conversation.id

    @property
    def last_share_result(self) -> Optional[ShareResultSpec]:
        """Per-person outcome of the last ``share()``/``invite()`` that invited anyone, else ``None``."""
        return self._last_share_result

    async def _hub_roster_statuses(self, client) -> tuple[dict[str, str], dict[str, Optional[str]]]:
        """Who is already on this project's hub roster.

        Returns ``({user_id or email: status}, {group typeid: name})``. People
        who reach the project through a granted team come back as ordinary user
        rows, so they are skipped as ``already_member`` like direct members.

        An unreadable roster returns empty maps, which falls through to inviting
        everyone, the behaviour before this read existed.
        """
        from flow_sdk.builtin.user import normalize_email  # noqa: PLC0415

        try:
            rows = await client.get(build_hub_url(self, action="members"))
        except Exception:  # noqa: BLE001 — degrade to the old invite-everyone path
            logging.warning("[project.share] roster read failed for %s; inviting all", self.id)
            return {}, {}
        statuses: dict[str, str] = {}
        groups: dict[str, Optional[str]] = {}
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            row_type = row.get("type") or "user"
            if row_type in ("team", "organization"):
                group_id = row.get("id") or row.get("user_id")
                if isinstance(group_id, str) and group_id.strip():
                    groups[f"{row_type}-{group_id.strip()}"] = row.get("name") or row.get("user_name")
                continue
            status = str(row.get("status") or "approved").lower()
            for key in ("user_email", "email", "recipient_email"):
                email = normalize_email(row.get(key) or "")
                if email:
                    statuses[email] = status
            user_id = row.get("user_id")
            if isinstance(user_id, str) and user_id.strip():
                statuses[user_id.strip()] = status
        return statuses, groups

    async def setup_from_git_origin(self) -> "Project":
        """Materialize this shared project into a local Git worktree.

        The hub carries only ``GitOrigin``. This method owns the recipient-side
        placement: reuse a matching local checkout when present, otherwise clone
        into the workspace slot ``GitOrigin.next_clone_target`` picks, then bind
        the existing shared Project id to that checkout and index it.

        Indexing is READ-ONLY and awaited, and both halves matter:

        * read-only, because this is somebody else's repository. The indexer
          stamps identity into id-less files when it may write, which dirties a
          fresh checkout and makes the recipient's next ``git pull`` fail with
          "local changes would be overwritten" — for a course, that is the
          student unable to receive the next lecture.
        * awaited, because the caller navigates into the project the moment this
          returns, and the auto-launch check that runs there can only find an
          ``agentic-assets/agent/**`` agent that is already a row.

        Dependencies resolve like ``create-project-from-git``: ``flow.json`` is
        third-party content, so a failure is logged and the install stands — the
        project is usable without what it additionally asked for, and resolving
        is idempotent, so re-opening retries.
        """
        origin = as_project_origin(self.origin)
        if origin is None:
            raise RuntimeError("Shared project has no Git origin")

        from flow_sdk.app.actions.oauth_action import _get_github_token_for_current_user  # noqa: PLC0415
        from flow_sdk.builtin.agentic_process.agentic_process import _index_additional_dir  # noqa: PLC0415
        from flow_sdk.builtin.fs_origin_driver import get_origin_driver  # noqa: PLC0415

        # The hub-hosted copy is read with the HUB token (its driver resolves it — a
        # GitHub token must never be offered to the hub) into this project's own
        # workspace slot, as a working checkout rather than the asset cache. A git
        # origin keeps the git driver's own placement and the user's GitHub token.
        token, slot = None, None
        if isinstance(origin, HubRepoOrigin):
            mount = Path(self.fs_storage_mount_path) if self.fs_storage_mount_path else None
            reuse = mount is not None and (mount / ".git").is_dir()
            slot = mount if reuse else await asyncio.to_thread(fresh_clone_slot, self.name or "project")
        else:
            token = await _get_github_token_for_current_user()
        root, _ = await get_origin_driver(origin.kind).materialize(
            origin, preferred_root=slot, preferred_project_id=str(self.id), token=token
        )
        target_dir = str(root)
        self.fs_storage_mount_path = canonical_posix_path(target_dir)
        # Keep the name the sender shared; the folder leaf is only a fallback.
        # Overwriting it renamed the recipient's project after the repo folder —
        # a course shared as "Web basics" arriving as "repo" or "remote" — and
        # the sender's name is the one thing the two ends should agree on.
        if not (self.name or "").strip():
            self.name = os.path.basename(target_dir.rstrip(os.sep))
        self.remote = True
        await self.save()
        await self.setup_for_desktop()
        await _index_additional_dir(target_dir, read_only=True, project_id=str(self.id), own=True)

        try:
            await self.resolve_dependencies()
        except Exception as exc:  # noqa: BLE001 -- see the docstring: reported, not raised
            logging.error("setup-from-git: resolving dependencies FAILED: %s", exc, exc_info=True)
        return self

    @action.post(action_name="setup-from-git")
    async def setup_from_git(self) -> ApiResponse:
        """Materialize a remote project's transmitted GitOrigin locally."""
        try:
            return ApiSuccessResponse(data=await self.setup_from_git_origin())
        except Exception as exc:  # noqa: BLE001
            return ApiFailResponse(message=str(exc), status_code=400)

    @action.post(action_name="setup-from-bootstrap-git")
    async def setup_from_bootstrap_git(self, url: str, branch: str = "") -> ApiResponse:
        """Seed this project from a TEMPLATE repo — files, not history.

        The sibling of ``setup_from_git``, and deliberately its opposite in the
        one way that matters. ``setup_from_git`` binds a project to a repo it
        keeps tracking; this SEVERS the link: the checkout's ``.git`` is removed
        and a fresh empty repo initialized in its place, so the customer's first
        commit is their own and the vendor's history is not theirs to carry.
        The template is a starting point, not an upstream.

        Which leaves the obvious question — how does a template improve after it
        is cloned? It doesn't. That is what the template's ``flow.json``
        dependencies are for: they stay linked to the vendor's repos, and so keep
        updating in every engagement long after the template that named them went
        stale. Anything meant to keep improving belongs in a dependency, not in
        the template body.

        Not re-committed after init: an initial commit needs a git identity this
        machine may not have configured, and failing setup on that would be
        absurd. The customer gets their files staged for a first commit they
        author.
        """
        if not url or not url.strip():
            return ApiFailResponse(message="url is required")

        origin = GitOrigin.from_url(url.strip(), branch=branch.strip(), rel_path=".")
        if origin is None:
            return ApiFailResponse(message=f"Not a recognizable git URL: {url}")

        from flow_sdk.app.actions.oauth_action import (  # noqa: PLC0415
            _get_github_token_for_current_user,
        )
        from flow_sdk.assets import flow_json  # noqa: PLC0415
        from flow_sdk.builtin.agentic_process.agentic_process import (  # noqa: PLC0415
            _index_additional_dir,
        )

        # A fresh slot every time, named after the ENGAGEMENT rather than the
        # template: two engagements from one template are two independent
        # working copies, and a customer whose folder is called
        # ``globex-bootstrap`` has been handed the vendor's name for their
        # own work. An empty/absent preferred root is the driver's clone target.
        from flow_sdk.builtin.fs_origin_driver import get_origin_driver  # noqa: PLC0415

        slot = await asyncio.to_thread(fresh_clone_slot, self.name or origin.name)
        token = await _get_github_token_for_current_user()
        try:
            root, _ = await get_origin_driver(origin.kind).materialize(origin, preferred_root=slot, token=token)
        except RuntimeError as exc:
            return ApiFailResponse(message=str(exc), status_code=502)
        target_dir = str(root)

        target = Path(target_dir)
        # Read the declaration BEFORE severing history — the file itself stays, it
        # is only the vendor's `.git` that goes.
        declared = flow_json.read(target)
        await asyncio.to_thread(_detach_git_history, target)

        self.fs_storage_mount_path = canonical_posix_path(target_dir)
        if not self.name:
            self.name = os.path.basename(target_dir.rstrip(os.sep))
        await self.save()
        await self.setup_for_desktop()
        await _index_additional_dir(target_dir, project_id=str(self.id), own=True)

        states = await self.resolve_dependencies()
        return ApiSuccessResponse(
            data={
                "project_id": self.id,
                "path": self.fs_storage_mount_path,
                "template_url": origin.clone_url(),
                "dependencies": self._states(states),
                "autolaunch_journey": declared.autolaunch_journey,
            }
        )

    @property
    def main_ref(self):
        """FSRef pointing to the project working directory."""
        if not self.fs_storage_mount_path:
            return None
        from pathlib import Path

        from flow_sdk.fs_store.fs_ref import FSRef

        return FSRef(Path(self.fs_storage_mount_path))

    async def git_workdir(self):
        """``GitRepo`` bound to this project's working tree, or ``None`` when the
        project has no working directory or compute node. ``None`` does NOT mean
        "not a git repo" — that stays the async ``is_init()`` probe on the result.

        Mirrored by ``Project.getGitWorkdir()`` in ts_sdk.
        """
        if not self.fs_storage_mount_path:
            return None
        compute_node = await self.get_compute_node()
        if compute_node is None:
            return None
        from flow_sdk.builtin.faas.git_repo import GitRepo

        return GitRepo(self.fs_storage_mount_path, compute_node)

    async def has_work_to_push(self) -> bool:
        """This project is a git checkout with changes not committed, or commits its remote lacks: a deploy
        refuses them."""
        from flow_sdk.assets.hub_repo_sync import git_source_state, is_hub_checkout  # noqa: PLC0415

        root = self.fs_storage_mount_path
        state = await asyncio.to_thread(git_source_state, Path(root)) if root else None
        if state is None or state.refusal() is None:
            return False
        # A member's checkout of the hub repo: the publish itself commits and pushes it.
        return not (isinstance(self.origin, HubRepoOrigin) and is_hub_checkout(Path(root), self.origin.repo_id))

    async def commit_and_push(self) -> None:
        """Commit this checkout's changes and push them, so a deploy can run them. With no remote of its own the
        commit is the whole job: the hub repo is its remote. Raises with git's reason when it cannot."""
        from flow_sdk.assets.git_publish import AssetPublishCode, AssetPublishError  # noqa: PLC0415
        from flow_sdk.assets.hub_repo_sync import committable_paths, git_source_state  # noqa: PLC0415

        checkout = Path(self.fs_storage_mount_path)
        repo = await self.git_workdir()
        paths = await asyncio.to_thread(committable_paths, checkout)
        pushed = await (repo.push(paths=paths) if paths else repo.push_commits())
        if pushed.ok:
            return
        state = await asyncio.to_thread(git_source_state, checkout)
        if pushed.committed and state is not None and not state.remote:
            return
        code = AssetPublishCode.NOT_PUSHED if pushed.committed or not paths else AssetPublishCode.NOT_COMMITTED
        raise AssetPublishError(code, f"Could not commit and push your changes: {pushed.message}")

    async def get_compute_node(self):
        from flow_sdk.config import default_service_config

        # In desktop/local mode, always use the @local compute node singleton
        # (resolved/self-healed by the single source of truth).
        if default_service_config.is_local:
            return await ComputeNode.get_local()

        project_compute_nodes = await ComputeNode.get_all(source_entity=self.typeid)
        if project_compute_nodes:
            if len(project_compute_nodes) > 1:
                logging.warning(f"Multiple compute nodes found for project {self.typeid}")
                project_compute_nodes = list(
                    sorted(
                        project_compute_nodes,
                        key=lambda x: x.created_date or 0,
                        reverse=True,
                    )
                )
            return project_compute_nodes[0]
        return None

    async def get_mcp_connector(self):
        # Deferred: `mcp_server` subclasses pydantic_ai's MCPServerStreamableHTTP
        # at module scope, so importing it up here put mcp + pydantic_ai (~207ms)
        # into every entity import, and so into server startup.
        from flow_sdk.core.flow.mcp_server import MCPConnector, mcp_connector_pool  # noqa: PLC0415

        project_compute_node = await self.get_compute_node()
        if project_compute_node:
            return MCPConnector(compute_node=project_compute_node)
        warm_mcp_connector = await mcp_connector_pool.get_warm_mcp_connector()
        # Ensure compute_node exists in DB before creating relationship
        # Note: The pool's compute_node might think it exists in DB (created_by set from previous save)
        # but the DB may have been reset. Force-check and save if needed.
        compute_node = warm_mcp_connector.compute_node
        db_compute_node = await ComputeNode.get_by_id(compute_node.id)
        if not db_compute_node:
            # Node doesn't actually exist in DB - clear created_by to force save
            compute_node.created_by = None
            await compute_node.save()
        await self.add_child(compute_node)
        return warm_mcp_connector

    @classmethod
    async def get_mcp_connector_for_process(cls, process_typeid: TypeId):
        from flow_sdk.core.flow.mcp_server import MCPConnector  # noqa: PLC0415

        compute_node = await ComputeNode.get_one(source_entity=process_typeid)
        if compute_node:
            return MCPConnector(compute_node=compute_node)

        project = await cls.get_ancestor(process_typeid)
        if not project:
            logging.warning(f"No project or compute node found for process {process_typeid}")
            new_project = cls()
            await new_project.save()
            await new_project.attach_child(process_typeid)
            project = new_project
        return await project.get_mcp_connector()

    @classmethod
    async def get_mcp_connector_for_flow(cls, flow_typeid: TypeId):
        """Backward-compatible alias for get_mcp_connector_for_process."""
        return await cls.get_mcp_connector_for_process(flow_typeid)

    @action.post(action_name="initialize")
    async def initialize(self, initialize_options: ProjectInitializeOptions | None = None):
        if not initialize_options:
            initialize_options = ProjectInitializeOptions()

        mcp_connector = await self.get_mcp_connector()
        if initialize_options.mcp_connector_init:
            process_env_list = await get_env_vars_context(get_current_request_info().user, self)
            # Union in the node's attached credentials. get_env_vars_context
            # wins a name collision, mirroring the setdefault precedence the
            # worker path has always used.
            from flow_sdk.core.flow.models.execution.env_context import (  # noqa: PLC0415
                resolve_node_secret_env,
            )

            taken = {e.name for e in process_env_list}
            process_env_list = process_env_list + [
                e for e in await resolve_node_secret_env(self) if e.name not in taken
            ]
            async with mcp_connector.initialize(initialize_options, process_env_list):
                pass

        compute_node = await self.get_compute_node()
        return ApiSuccessResponse(data={"compute_node": compute_node.model_dump() if compute_node else None})

    @action.get(action_name="get-compute-node")
    async def get_compute_node_action(self):
        compute_node = await self.get_compute_node()
        return ApiSuccessResponse(data={"compute_node": compute_node.model_dump() if compute_node else None})

    @action.get(action_name="published")
    async def published_action(self):
        """What this project has PUBLISHED, joined with local state — the read
        model of the Discover page. Contract and hub equivalence in
        ``flow_sdk.assets.project_manifest``. Read-only: no mint, no write."""
        from flow_sdk.builtin.project_manifest import published_view  # noqa: PLC0415

        return ApiSuccessResponse(data=await published_view(self))

    @action.post(action_name="unpublish")
    async def unpublish_action(self, typeid: str = ""):
        """Drop one row from the manifest by ``typeid`` — for a row whose
        asset has no local entity to toggle (``missing``). The manifest is
        re-indexed so every ``published`` cache follows the file."""
        from flow_sdk.builtin.project_manifest import PublishRefused, drop_row  # noqa: PLC0415

        if not typeid:
            return ApiFailResponse(message="typeid is required", status_code=400)
        try:
            spec = await drop_row(self, typeid)
        except PublishRefused as exc:
            return ApiFailResponse(message=str(exc), status_code=400, data={"code": exc.code})
        return ApiSuccessResponse(data={"typeids": sorted(spec.typeids)})

    @action.post(action_name="install-published")
    async def install_published_action(self, request: dict | None = None, typeid: str = "", overwrite: bool = False):
        """Install one published row (as the hub's ``install_request`` relays
        it) into THIS project: copy from its origin, index keeping the
        publisher's id, record in ``deps.json``. A bare ``typeid`` (the CLI's
        ``flow asset install``) is resolved on the hub first. Refusals are 400
        with a code."""
        from flow_sdk.builtin.project_manifest import (  # noqa: PLC0415
            PublishRefused,
            install_published,
            resolve_published_row,
        )

        try:
            row = request or await resolve_published_row(str(typeid or ""))
            return ApiSuccessResponse(data=await install_published(self, row, overwrite=bool(overwrite)))
        except PublishRefused as exc:
            return ApiFailResponse(message=str(exc), status_code=400, data={"code": exc.code})

    @classmethod
    @action.get(action_name="published_asset")
    async def published_asset_action(cls, typeid: str = "") -> "ApiResponse":
        """`GET /project/published_asset?typeid=`: one published row and its publisher, as the hub answers it."""
        from flow_sdk.builtin.project_manifest import PublishRefused, resolve_published_row  # noqa: PLC0415

        try:
            return ApiSuccessResponse(data=await resolve_published_row(typeid))
        except PublishRefused as exc:
            return ApiFailResponse(message=str(exc), status_code=404, data={"code": exc.code})

    @action.get(action_name="get-assets")
    async def get_assets_action(
        self,
        types: str | None = None,
        limit: int = 1000,
        browsing: BrowsingOptions | None = None,
        query: str | None = None,
    ):
        """Discoverable assets for this project, pre-process (staging).

        The project-level counterpart of ``agentic_process/{id}/get-assets``:
        what a NEW process started in this project would see, before any
        process exists. Same path-scan + longest-prefix attribution
        (``scan_path_asset_descriptors``) over user-home / project-mount /
        context dirs for every requested filesystem type. Response shape matches the process action, plus
        ``project_id`` per row and a top-level ``truncated`` flag — the seam
        for FTS-backed long-tail search. Never unbounded: ``limit`` is
        clamped; callers wanting more should search, not list.

        ``browsing.menu`` adds ONE key, ``menu`` — the Assets navigator's
        structure (per-type groups with accumulated counts) for this project and,
        recursively, for each of its context folders. ``assets`` and
        ``truncated`` are unchanged and always present, so the existing flat
        consumers are untouched. The menu carries no leaves: type rows still
        load their entities lazily from ``/search`` on expand.

        Read-only throughout — no mint, no write, no indexer walk.
        """
        from flow_sdk.assets.catalog import scan_path_asset_descriptors
        from flow_sdk.builtin.asset_context import collect_base_source_dirs, hydrate_asset_descriptor_remote

        requested = (
            [t.strip() for t in types.split(",") if t.strip()]
            if types
            else [
                "skill",
                "subagent",
                "markdown",
                "spec",
            ]
        )
        limit = max(1, min(int(limit), 2000))

        want_assets = browsing is None or browsing.assets
        sources, _seen = collect_base_source_dirs(self)

        # ``query`` narrows BEFORE the cut: a list truncated at ``limit`` must still find what the person
        # typed, or anything past the cut can never be picked (a home folder holds thousands of assets).
        needle = (query or "").strip().lower()
        catalog = (
            await scan_path_asset_descriptors(
                sources,
                own_project_id=str(self.id),
                types=requested,
                limit=0 if needle else limit,
            )
            if want_assets
            else None
        )

        descriptors = catalog.assets if catalog else []
        if needle:
            descriptors = [
                d for d in descriptors if needle in (d.name or "").lower() or needle in (d.posix_path or "").lower()
            ][:limit]
        descriptors = await hydrate_asset_descriptor_remote(descriptors)
        data = {
            "assets": [d.to_row() for d in descriptors],
            "truncated": len(descriptors) >= limit,
            "scan_issues": catalog.model_dump(mode="json")["issues"] if catalog else [],
        }
        if browsing is not None and browsing.menu:
            from flow_sdk.builtin.asset_menu import build_asset_menu  # noqa: PLC0415

            menu = await build_asset_menu(
                self,
                # Only narrow when the CALLER asked for types. ``requested``
                # defaults to the flat staging list (skill/subagent/markdown/spec);
                # the menu's own default is every browseable scannable type,
                # because it stands in for the whole Assets navigator.
                types=requested if types else None,
                recursive=browsing.recursive,
                max_depth=browsing.max_depth,
            )
            data["menu"] = menu.to_row()
        return ApiSuccessResponse(data=data)

    @action.get(action_name="get-worker-sessions")
    async def _get_worker_sessions_action(self):
        """Get worker sessions for current directory."""
        sessions = get_worker_sessions()
        return ApiSuccessResponse(data=sessions)

    # ── Context folders (Folder entities linked via context buckets) ────────

    async def save(self, owner=None, notify: bool = True) -> "Project":
        """Project save.

        On creation the (empty, instant) index is stamped so a brand-new project
        never reads as ``never_indexed`` — otherwise the UI shows a spurious
        "no index / Build Index" warning on a project with nothing to index yet.
        """
        was_create = not self.exist_in_db
        await self._refuse_duplicate_name()
        if was_create:
            self._refuse_unloadable_mount()
            await self._refuse_nested_mount()
            await self._warn_if_mount_owned_elsewhere()
            self._ensure_mount_dir()
        await super().save(owner, notify=notify)
        invalidate_projects_cache()
        if was_create:
            await self._stamp_index_sentinel()
            # Auto-index trigger "Project Create". Detached: a project create must
            # never wait on (or fail because of) a filesystem walk. The hook
            # itself no-ops unless the preference selects that trigger.
            from flow_sdk.fs_store.indexer.auto_index import schedule_auto_index

            schedule_auto_index(str(self.id), created=True)
        # Every Project owns one deterministic DB-only Wiki. This idempotent
        # repair also converges Projects created before Wiki existed.
        from flow_sdk.wiki.service import ensure_default_wiki

        await ensure_default_wiki(self)
        return self

    # A deleted project leaves the scope cache too, or scope resolution keeps serving it
    # (and startup seeding would write its namespace back into the removed folder).
    # Both hooks: the HTTP delete goes through delete_by_id, never the instance delete().
    async def delete(self):
        self._remember_removed_here()
        result = await super().delete()
        invalidate_projects_cache()
        return result

    @classmethod
    async def delete_by_id(cls, eid: str):
        row = await cls.get_one({"id": str(eid)})
        if row is not None:
            row._remember_removed_here()
        result = await super().delete_by_id(eid)
        invalidate_projects_cache()
        return result

    def _remember_removed_here(self) -> None:
        """The user removed a shared project they never set up: this computer remembers it, or the
        sign-in sweep (``new_from_hub``) finds no row and offers it again. Not when the hub's own
        delete or a sign-out drops the row (``mirror_delete``) — nobody chose that."""
        from flow_sdk.core.entity.entity_model import _MIRROR_DELETE  # noqa: PLC0415
        from flow_sdk.project_device_state import update_project_device_state  # noqa: PLC0415

        if self.remote and not self.fs_storage_mount_path and not _MIRROR_DELETE.get():
            update_project_device_state(str(self.id), **{_REMOVED_HERE: True})

    def _visible(self) -> bool:
        """A real work folder: neither hidden (see ``hidden``) nor a row on the temp dir."""
        return not self.hidden and (self.fs_storage_mount_path or "") not in _TEMP_ROOTS

    async def _refuse_duplicate_name(self) -> None:
        """No two visible projects share a name (``project_name_key``), on create and rename."""
        key = project_name_key(self.name)
        if not key or not self._visible():
            return
        if self.exist_in_db:
            # Only a rename is checked, so rows that collided before the rule keep saving.
            # The stored row, not the entity cache, which may already hold the new name.
            stored = await type(self)._db.get_by_id(str(self.id), self.type)
            if stored and project_name_key(stored.name) == key:
                return
        other = await type(self)._project_named(self.name, exclude_id=str(self.id))
        if other is not None:
            raise DuplicateProjectNameError(
                f"a project named {other.name!r} already exists ({other.fs_storage_mount_path}); "
                "project names must be unique",
                existing=other,
            )

    @classmethod
    async def _project_named(cls, name: str | None, *, exclude_id: str | None = None) -> "Project | None":
        """The visible project (other than ``exclude_id``) holding ``name`` (``project_name_key``), or None."""
        key = project_name_key(name)
        if not key:
            return None
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        # Names are stored as typed; LIKE (case-insensitive) with the separators widened
        # to "%" narrows to the candidates, and the key decides.
        candidates = await cls.get_all(
            QueryFilter(match=ExpressionNode(op=QueryOp.LIKE, operands=["name", key.replace("-", "%")]))
        )
        for other in candidates:
            if str(other.id) != exclude_id and other._visible() and project_name_key(other.name) == key:
                return other
        return None

    @classmethod
    async def free_name(cls, base: str, taken: Callable[[str], bool] | None = None) -> str:
        """``base``, or the first ``<base>-N`` no visible project holds (nor ``taken`` claims)."""
        name, n = base, 1
        while (taken is not None and taken(name)) or await cls._project_named(name) is not None:
            n += 1
            name = f"{base}-{n}"
        return name

    # -- Git-reference reception (``TypeInfo.receive_transfer``): an invite
    # message carries the project as its row + GitOrigin; installing it clones.

    @classmethod
    async def pack_reference(cls, entity_id: str, *, transfer_mode: str, repo_cache: dict | None = None):
        """A project rides as a git reference in EITHER transfer mode: its work
        lives in its repository, so no bytes ride. The row rides exactly as a
        share sends it to the hub (``_hub_body`` plus the shared-context
        what the recipient's membership mirror reads back; its dependencies travel in
        its own ``flow.json``. A project
        with no git origin has nothing to clone and packs nothing."""
        from flow_sdk.builtin.flow_message_bundle import ReferencePack  # noqa: PLC0415

        project = await cls.get_one({"id": entity_id})
        origin = as_project_origin(project.origin) if project is not None else None
        if origin is None:
            return None
        metadata = project._hub_body()
        # The hub ignores these; they can hold local directory paths and the
        # local folder name.
        for not_mirrored in ("expand", "folder_name_mismatch"):
            metadata.pop(not_mirrored, None)
        return ReferencePack(metadata=metadata, origin=origin)

    @classmethod
    async def restore_reference(
        cls, entity_id, metadata, origin, *, overwrite, owner_typeid=None, project_root=None, project_id=None
    ) -> bool:
        """Install a received project: its row through the hub membership mirror
        when this desktop has none (an existing row is the mirror's — the bundle
        is a snapshot from when the message was sent and must not roll it back),
        then its own clone unless it is already set up here."""
        from flow_sdk.app.actions.membership_sync import materialize_remote_membership_entity  # noqa: PLC0415

        origin = as_project_origin(origin)
        if origin is None:
            return False
        project = await cls.get_one({"id": entity_id})
        if project is None:
            payload = {**metadata, "id": entity_id, "origin": origin.model_dump(mode="json")}
            project = await materialize_remote_membership_entity(cls, payload, owner_typeid)
            if project is None:
                return False
        if not project.fs_storage_mount_path:
            await project.setup_from_git_origin()
        return True

    @classmethod
    async def hydrate_from_hub(
        cls, project_id: str, someone_typeid: str | None = None, *, name: str | None = None
    ) -> "Project | None":
        """This project as the hub holds it, mirrored locally — for a caller
        that holds only its id (a deep link). Hub-first, through the membership
        mirror. ``None`` when the hub refuses (gone, or not yours); raises
        ``HubError`` when the hub can't answer (no hub, signed out, unreachable),
        so the caller can offer a retry instead of calling it gone. ``name``
        replaces the hub's name — the receiver's choice when it is taken here."""
        from flow_sdk.app.actions.membership_sync import materialize_remote_membership_entity  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        try:
            payload = await HubProxy.call("GET", BuiltinEntityType.PROJECT, project_id)
        except HubError as e:
            if e.status_code in (403, 404, 422):
                return None
            raise
        if not isinstance(payload, dict) or not payload.get("id"):
            return None
        if name:
            payload = {**payload, "name": name}
        return await materialize_remote_membership_entity(cls, payload, someone_typeid)

    @classmethod
    async def resolve_open(cls, entity_id: str, someone_typeid: str | None = None) -> "ProjectOpenLinkSpec":
        """A shared project's link: hydrate it from the hub, then hand the UI
        the "X shared a project with you" set-up (``setup_git`` + origin), the
        project itself when it is installed here, or why it can't open."""
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
        from flow_sdk.schema.data_spec.open_link_spec import ProjectOpenLinkSpec  # noqa: PLC0415

        try:
            project = await cls.hydrate_from_hub(entity_id, someone_typeid)
        except HubError as e:
            log.warning("[project.open] %s: hub unavailable (%s)", entity_id, e)
            return ProjectOpenLinkSpec(project_id=entity_id, project_error="unreachable")
        if project is None:
            return ProjectOpenLinkSpec(project_id=entity_id, project_error="unavailable")
        if project.fs_storage_mount_path:
            return ProjectOpenLinkSpec(project_id=entity_id)
        return await project._setup_link() or ProjectOpenLinkSpec(project_id=entity_id, project_error="unavailable")

    @classmethod
    async def _name_taken_link(cls, row: dict, taken: DuplicateProjectNameError) -> "ProjectOpenLinkSpec | None":
        """The set-up link of a hub project whose name another project here holds:
        the usual one, plus that project and a free name to offer instead."""
        import json  # noqa: PLC0415

        from flow_sdk.fs_store.serializer.hub import HubSerializer  # noqa: PLC0415
        from flow_sdk.schema.data_spec.open_link_spec import ProjectOpenLinkSpec  # noqa: PLC0415

        data = HubSerializer.unwire(cls, _with_hosted_origin(row))
        origin = as_project_origin(data.get("origin"))
        if origin is None:
            return None
        name = str(data.get("name") or taken.existing.name)
        conflict = await taken.conflict(name)
        return ProjectOpenLinkSpec(
            project_id=str(row["id"]),
            setup_git="1",
            git_origin=json.dumps(origin.model_dump(mode="json")),
            title=name,
            sender_name=_sharer_name(await _hub_roster(str(row["id"]))),
            existing_project_id=conflict["existing_project_id"],
            suggested_name=conflict["suggested_name"],
        )

    async def _setup_link(self) -> "ProjectOpenLinkSpec | None":
        """The "X shared a project with you" set-up for this file-less row, or
        ``None`` when it has no origin to clone from. X is whoever invited this
        user, read from the hub roster — which is cached on the row, so the "not set up
        here" warning names the same person when it reopens the set-up."""
        import json  # noqa: PLC0415

        from flow_sdk.schema.data_spec.open_link_spec import ProjectOpenLinkSpec  # noqa: PLC0415
        from flow_sdk.server.routes._hub_reflect import mirror_hub_response_into_local  # noqa: PLC0415

        origin = as_project_origin(self.origin)
        if origin is None:
            return None
        if roster := await _hub_roster(str(self.id)):
            await mirror_hub_response_into_local(self, "members", roster)
        return ProjectOpenLinkSpec(
            project_id=str(self.id),
            setup_git="1",
            git_origin=json.dumps(origin.model_dump(mode="json")),
            title=self.name or None,
            sender_name=_sharer_name(self.members),
        )

    @classmethod
    async def new_from_hub(cls, someone_typeid: str | None = None) -> "list[ProjectOpenLinkSpec]":
        """The hub projects this desktop has never seen, mirrored locally as
        file-less rows, each with its set-up link. A project shared while the
        recipient had no FlowPad (or was signed out) reaches no push and no deep
        link; this is the sweep that finds it after sign-in. A project already
        held here — set up, skipped, or created on this machine — is not new, and
        neither is one the user removed from this computer (``_remember_removed_here``).
        Empty when the hub can't be asked."""
        from flow_sdk.app.actions.membership_sync import materialize_remote_membership_entity  # noqa: PLC0415
        from flow_sdk.cli.auth.hub_login import hub_auth_available  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.transport import hub_http  # noqa: PLC0415
        from flow_sdk.project_device_state import read_project_device_state  # noqa: PLC0415

        if not hub_auth_available():
            return []
        links = []
        for row in hub_http.rows_of(await HubProxy.try_call("GET", BuiltinEntityType.PROJECT)):
            project_id = str(row.get("id") or "")
            if not project_id or await cls.get_one({"id": project_id}) is not None:
                continue
            if read_project_device_state(project_id).get(_REMOVED_HERE):
                continue  # removed from this computer: a link or a new share brings it back, never the sweep
            try:
                project = await materialize_remote_membership_entity(cls, row, someone_typeid)
            except DuplicateProjectNameError as e:
                # Its name is a project here already: it stays unmirrored, offered with
                # the choice (open theirs, or another name) — and one taken name must
                # not sink the sweep for every other project.
                link = await cls._name_taken_link(row, e)
            else:
                link = await project._setup_link() if project is not None else None
            if link is not None:
                links.append(link)
        return links

    def _refuse_unloadable_mount(self) -> None:
        """Refuse a folder the startup sweep never loads (``is_valid_project_folder``, the same test
        ``ensure_project_namespace`` applies), instead of a project that silently loses its kinds on restart."""
        mount = self.fs_storage_mount_path
        if self.remote or self.system or self.hidden or not mount:
            return
        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        flow_home = get_instance_settings().flow_home
        under_state = flow_home and Path(canonical_posix_path(mount)).is_relative_to(canonical_posix_path(flow_home))
        if under_state and not is_valid_project_folder(mount):
            raise UnloadableProjectPathError(
                f"{mount} is inside Flowpad's own state, which is never loaded as a project; "
                "put the project in the workspace or another folder of yours"
            )

    async def _refuse_nested_mount(self) -> None:
        """Projects do not nest: a new one may not sit inside a project's folder, nor
        contain one. A folder belongs to exactly one project — a subfolder an agent
        ran in is part of its project, not a project of its own.

        Rows that are not real work folders are no one's parent: hidden projects
        (shipped, the workspace root, helpdesk portals) and a row on the temp dir."""
        mount = self.fs_storage_mount_path
        if self.remote or self.system or not mount:
            return

        def _counts(other: "Project") -> bool:
            return str(other.id) != str(self.id) and other._visible()

        for owner in await self._enclosing_owners(mount):
            if _counts(owner):
                raise NestedProjectError(
                    f"{mount} is inside project {owner.name!r} ({owner.fs_storage_mount_path}); projects do not nest"
                )
        from flow_sdk.db.drivers.query import QueryFilter  # noqa: PLC0415

        for inner in await type(self).get_all(QueryFilter(match=self._mounted_under(mount))):
            if _counts(inner):
                raise NestedProjectError(
                    f"{mount} contains project {inner.name!r} ({inner.fs_storage_mount_path}); projects do not nest"
                )

    async def _warn_if_mount_owned_elsewhere(self) -> None:
        """Log (never raise) when a brand-new project lands on a folder another
        project already owns: the caller skipped ``find_by_cwd``, the natural
        key. Only the indexed EQ query runs — no table scan on create."""
        mount = self.fs_storage_mount_path
        if not mount:
            return
        try:
            owners = await self._mount_owners(mount)
        except Exception:  # noqa: BLE001
            log.debug("[project] mount-ownership check skipped", exc_info=True)
            return
        for other in owners:
            if str(other.id) != str(self.id):
                log.warning(
                    "[project] creating %r at %s but project %s already owns that folder; "
                    "resolve with Project.find_by_cwd before minting",
                    self.name,
                    mount,
                    other.id,
                )

    async def _stamp_index_sentinel(self) -> None:
        """Stamp a brand-new project's ``.hash`` index sentinel so an empty
        project isn't reported as ``never_indexed``. No-op if a sentinel already
        exists (preserves a stale project's ``index_required`` state)."""
        try:
            record = await self.get_record()
            if record is not None and record.ensure_asset_ref().indexed_at is None:
                record.write_hash()
        except Exception:
            log.debug("[project] index-sentinel stamp on create failed", exc_info=True)

    # ── deployment: this project placed on a machine, with one optional main agent ──

    async def recommended_main_agent(self):
        """The agent ``flow.json`` recommends as main (``mainAgent``, a name), resolved here; None when it
        names none or one this project does not hold."""
        from flow_sdk.assets import flow_json  # noqa: PLC0415
        from flow_sdk.builtin.agent import Agent  # noqa: PLC0415

        root = Path(self.fs_storage_mount_path) if self.fs_storage_mount_path else None
        try:
            name = flow_json.read_main_agent(root) if root is not None else None
        except Exception:  # noqa: BLE001 — a malformed flow.json recommends nothing
            name = None
        if not name:
            return None
        rows = await Agent.get_all({"match": {"name": name, "project_id": str(self.id)}})
        return rows[0] if rows else None

    async def main_agent_for(self, main_agent_id: Optional[str] = None, *, given: bool = False):
        """The main agent a deployment of this project gets: the one named (``""`` with ``given``: none),
        else the project's recommendation. ``ValueError`` for a named agent that is missing or another
        project's."""
        from flow_sdk.builtin.agent import Agent  # noqa: PLC0415

        if not given:
            return await self.recommended_main_agent()
        raw = str(main_agent_id or "").strip().removeprefix("agent-")
        if not raw:
            return None
        agent = await Agent.get_by_id(raw)
        if agent is None:
            raise ValueError(f"agent {main_agent_id!r} not found")
        if agent.project_id and str(agent.project_id) != str(self.id):
            raise ValueError(f"agent {agent.name!r} belongs to another project")
        return agent

    async def local_deployment(self, main_agent=None) -> "Any":
        """Get-or-create this project's ONE deployment on this computer. A new one takes ``main_agent``
        (else the project's recommendation) as its main agent; an existing one keeps its own."""
        from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415
        from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

        existing = await Deployment.find_existing(str(self.typeid), "local")
        if existing is not None:
            return existing.with_element(self)
        main = main_agent if main_agent is not None else await self.recommended_main_agent()
        return await Deployment.upsert(
            parent_type_id=str(self.typeid),
            provider="local",
            element=self,
            payload=_local_deployment_payload(self, main, get_instance_settings().instance_name),
            keep_existing=True,  # one made since the lookup above keeps its own main agent
        )

    async def plan_deployment(
        self,
        environment: Optional[str] = None,
        *,
        provider: Optional[str] = None,
        token_allocation: Any = _UNSET,
        deployment_id: Optional[str] = None,
        main_agent=None,
        mode_fields: Optional[dict] = None,
    ) -> "Any":
        """The cloud placement of this project on ``provider`` in ``environment`` — the hub's row, adopted
        here — before it has a machine. ``main_agent`` answers on it: its webhooks and help desks go along
        so the hub stores their URLs ahead of the machine. ``deployment_id`` plans the row it names again; what
        ``mode_fields`` does not say, the hub keeps from that row.
        ``token_allocation``: the placement's own budget (``None`` releases it; omitted leaves it)."""
        from flow_sdk.builtin.cloud_deploy import DEFAULT_CLOUD_ENVIRONMENT, DEFAULT_CLOUD_PROVIDER  # noqa: PLC0415
        from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.schema.data_spec.credential_contract import normalize_environment  # noqa: PLC0415

        body: dict[str, Any] = {
            "environment": normalize_environment(environment or DEFAULT_CLOUD_ENVIRONMENT),
            "provider": provider or DEFAULT_CLOUD_PROVIDER,
            "main_agent_id": str(main_agent.typeid) if main_agent is not None else None,
            "webhooks": [w.model_dump(mode="json") for w in await main_agent.webhook_specs()] if main_agent else [],
            **({"deployment_id": deployment_id} if deployment_id else {}),
            # Private is planned as such: the hub answers with the agent's one private template.
            **(mode_fields or {}),
        }
        # The desks it staffs (an empty list un-staffs the ones it dropped). A private template staffs none, and the
        # hub refuses being asked: a private plan names no desks.
        mode = (mode_fields or {}).get("agent_mode")
        if mode is None and deployment_id:
            row = await Deployment.get_by_id(deployment_id)
            mode = row.agent_mode if row is not None else None
        if main_agent is not None and mode != AgentMode.PRIVATE:
            body["help_desks"] = await main_agent.hub_desks()
        if token_allocation is not _UNSET:
            body["token_allocation"] = token_allocation.model_dump(mode="json") if token_allocation else None
        data = await HubProxy.call("POST", self.get_type(), self.id, "plan_deployment", payload=body)
        deployment = await Deployment.adopt_from_hub(data.get("deployment"), element=self)
        if deployment is None:
            raise RuntimeError("the hub returned no deployment to plan")
        return deployment

    async def deploy(
        self,
        actor,
        *,
        provider: Optional[str] = None,
        environment: Optional[str] = None,
        machine_size: Optional[str] = None,
        source_kind: str = "commit",
        source_ref: Optional[str] = None,
        main_agent=None,
        token_allocation: Any = _UNSET,
        values: Optional[dict] = None,
        references: Optional[dict] = None,
        monitor_key: bool = False,
        deployment_id: Optional[str] = None,
        mode_fields: Optional[dict] = None,
        commit_changes: bool = False,
        accept_missing: bool = False,
    ) -> dict:
        """Place this project on a machine with ``main_agent`` answering there. ``provider="local"`` is this
        computer's one local deployment (serving the main agent); any other runs ``DEPLOYMENT_STEPS``."""
        from flow_sdk.builtin.agent_cloud_deploy import run_deployment_steps  # noqa: PLC0415

        if provider == "local":
            deployment = await self.local_deployment(main_agent)
            if main_agent is not None and deployment.assign_main_agent(str(main_agent.typeid)):
                await deployment.save()
            if deployment.main_agent_id:
                agent = await deployment.main_agent()
                if agent is not None:
                    deployment = await agent.run_locally()
            return {"deployment_id": str(deployment.id), "deployment": deployment.model_dump(mode="json")}
        return await run_deployment_steps(
            self,
            actor,
            main_agent,
            environment,
            provider=provider or None,
            token_allocation=token_allocation,
            machine_size=machine_size,
            deployment_id=deployment_id,
            values=values,
            references=references,
            monitor_key=monitor_key,
            source_kind=source_kind,
            source_ref=source_ref,
            mode_fields=mode_fields,
            commit_changes=commit_changes,
            accept_missing=accept_missing,
        )

    @action.post(action_name="secrets_use_mine")
    async def secrets_use_mine_action(self, body: SecretsUseMineRequest) -> "ApiResponse":
        """`POST /project/<id>/secrets_use_mine {names}` — copy this computer's values for those variables into
        the project's hub store (write-only). Names come back, never a value."""
        from flow_sdk.builtin.project_secrets import use_mine  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        try:
            return ApiSuccessResponse(data=await use_mine(self, list(body.names)))
        except HubError as exc:
            return exc.fail_response("Could not copy the values to the hub")

    @action.post(action_name="deploy")
    async def deploy_action(self, body: DeployRequest) -> "ApiResponse":
        """`POST /project/<id>/deploy {provider, environment, machine_size, source_kind, source_ref,
        main_agent_id, token_allocation, deployment_id, values, commit_changes,
        accept_missing}` — place this project on a machine.

        ``main_agent_id`` absent: the project's ``mainAgent`` recommendation; ``""``: no agent. A cloud
        deploy publishes, plans and checks readiness (project credentials + the main agent's needs) before
        it answers; the machine starts after, reported on the project's ``deploy`` activity.
        """
        from flow_sdk.assets.git_publish import AssetPublishError  # noqa: PLC0415
        from flow_sdk.builtin.agent_cloud_deploy import (  # noqa: PLC0415
            AlreadyPlaced,
            DeployRunning,
            SeveralPlacements,
        )
        from flow_sdk.builtin.readiness import NotReady  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

        request_info = get_current_request_info()
        actor = request_info.someone_typeid if request_info else None
        if body.provider != "local" and not actor:
            return ApiFailResponse(message="deploy requires an authenticated user", status_code=401)
        try:
            main = await self.main_agent_for(body.main_agent_id, given=body.main_agent_given)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        if main is not None and not main.enabled:
            return ApiFailResponse(message=f"agent {main.name!r} is disabled", status_code=409)
        try:
            data = await self.deploy(
                actor,
                provider=body.provider or None,
                environment=body.environment,
                machine_size=body.machine_size,
                source_kind=body.source_kind,
                source_ref=body.source_ref,
                main_agent=main,
                token_allocation=body.token_allocation if body.allocation_given else _UNSET,
                values=body.values,
                references=body.references,
                monitor_key=body.monitor_key,
                deployment_id=body.deployment_id,
                mode_fields=body.mode_fields,
                commit_changes=body.commit_changes,
                accept_missing=body.accept_missing,
            )
        except DeployRunning as exc:
            return ApiFailResponse(status_code=409, message=str(exc), data={"code": "deploy_running"})
        except AlreadyPlaced as exc:
            return ApiFailResponse(
                status_code=409,
                message=str(exc),
                data={"code": "already_placed", "machine": exc.machine, "deployment_id": exc.deployment_id},
            )
        except SeveralPlacements as exc:
            return ApiFailResponse(
                status_code=409,
                message=str(exc),
                data={"code": "several_placements", "deployments": exc.deployments},
            )
        except NotReady as exc:
            return ApiFailResponse(
                status_code=409,
                message=str(exc),
                data={
                    "code": "not_ready",
                    "readiness": exc.readiness.model_dump(mode="json"),
                    "deployment": exc.deployment.model_dump(mode="json") if exc.deployment else None,
                },
            )
        except AssetPublishError as exc:
            return ApiFailResponse(
                status_code=exc.status_code, message=exc.actionable, data={"code": str(exc.code), **exc.data}
            )
        except HubError as exc:
            return exc.fail_response("Could not deploy")
        except Exception as exc:  # noqa: BLE001
            return ApiFailResponse(message=f"deploy failed: {exc}")
        return ApiSuccessResponse(data={"project_id": self.id, **data})

    async def _main_from_query(self):
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

        info = get_current_request_info()
        raw = info.get_param("main_agent_id") if info else None
        return await self.main_agent_for(raw, given=raw is not None), info

    @action.get(action_name="deploy_defaults")
    async def deploy_defaults_action(self) -> "ApiResponse":
        """`GET /project/<id>/deploy_defaults` — {environment, environments, main_agent_id, source_ref}."""
        from flow_sdk.builtin.cloud_deploy import DEFAULT_CLOUD_ENVIRONMENT, default_cloud_environment  # noqa: PLC0415
        from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415
        from flow_sdk.utils.git import _sync  # noqa: PLC0415

        placed = await Deployment.get_all({"match": {"parent_type_id": str(self.typeid)}})
        used = [row.environment for row in placed if row.environment and not row.is_local]
        main = await self.recommended_main_agent()
        head = _sync(self.fs_storage_mount_path, "rev-parse", "HEAD") if self.fs_storage_mount_path else ""
        return ApiSuccessResponse(
            data={
                "environment": default_cloud_environment(),
                "environments": sorted({DEFAULT_CLOUD_ENVIRONMENT, "staging", *used}),
                "main_agent_id": str(main.typeid) if main is not None else None,
                "source_ref": head.strip() or None,
            }
        )

    @action.get(action_name="requirements")
    async def requirements_action(self) -> "ApiResponse":
        """`GET /project/<id>/requirements?main_agent_id=` — what a deployment with that main agent needs."""
        from flow_sdk.builtin.readiness import describe_tools, requirements  # noqa: PLC0415

        try:
            main, _ = await self._main_from_query()
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        rows = await requirements(main, self) if main is not None else []
        return ApiSuccessResponse(data=[r.model_dump(mode="json") for r in await describe_tools(rows)])

    @action.get(action_name="readiness")
    async def readiness_action(self) -> "ApiResponse":
        """`GET /project/<id>/readiness?deployment_id=&main_agent_id=` — does that deployment (default: this
        computer) hold what the project and its main agent need? Names only."""
        from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415
        from flow_sdk.builtin.readiness import readiness  # noqa: PLC0415

        try:
            main, info = await self._main_from_query()
            deployment = await Deployment.resolve((info.get_param("deployment_id") if info else None) or "")
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        except LookupError as exc:
            return ApiFailResponse(message=str(exc), status_code=404)
        if main is None and deployment.main_agent_id:
            main = await deployment.main_agent()
        return ApiSuccessResponse(data=(await readiness(main, deployment, project=self)).model_dump(mode="json"))

    @action.post(action_name="plan_deployment")
    async def plan_deployment_action(self) -> "ApiResponse":
        """`POST /project/<id>/plan_deployment {environment, provider, deployment_id, main_agent_id,
        token_allocation, identity, agent_mode, ...}` — the cloud placement before its machine, and its readiness."""
        from flow_sdk.builtin.agent import _token_allocation_of  # noqa: PLC0415
        from flow_sdk.builtin.readiness import readiness  # noqa: PLC0415
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        try:
            allocation = _token_allocation_of(body)
            mode_fields = DeployRequest.model_validate(body).mode_fields
            main = await self.main_agent_for(body.get("main_agent_id"), given="main_agent_id" in body)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        try:
            deployment = await self.plan_deployment(
                str(body.get("environment") or "").strip() or None,
                provider=str(body.get("provider") or "").strip() or None,
                token_allocation=allocation,
                deployment_id=str(body.get("deployment_id") or "").strip() or None,
                main_agent=main,
                mode_fields=mode_fields,
            )
        except Exception as exc:  # noqa: BLE001
            return ApiFailResponse(message=f"plan failed: {exc}", status_code=502)
        ready = await readiness(main, deployment, project=self)
        return ApiSuccessResponse(
            data={"deployment": deployment.model_dump(mode="json"), "readiness": ready.model_dump(mode="json")}
        )

    @action.post(action_name="expose-endpoints")
    async def expose_endpoints_action(self) -> "ApiResponse":
        """`POST /project/<id>/expose-endpoints {deployment_typeid}` — bring this project's apps up.

        Asked by the hub right after it placed this project on a machine, and again
        whenever the box says it registered something (``refresh-endpoints``): the
        project's placement here takes the HUB's id, every webapp asset exposes
        what its ``webapp.json`` declares (or its build folder), started here on
        loopback ports, and the answer is every endpoint of that placement — so
        the ids the hub adopts are these, and its ``service`` hop lands on these rows.
        """
        from flow_sdk.api.api_types.identifier import is_valid_entity_id  # noqa: PLC0415
        from flow_sdk.builtin.webapp_placement import expose_project_endpoints  # noqa: PLC0415
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data()) if request_info else {}
        deployment_typeid = str((body or {}).get("deployment_typeid") or "").strip()
        prefix, _, deployment_id = deployment_typeid.partition("-")
        if prefix != "deployment" or not is_valid_entity_id(deployment_id):
            return ApiFailResponse(message="deployment_typeid must be deployment-<uuid>", status_code=400)
        try:
            endpoints = await expose_project_endpoints(self, deployment_typeid)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=409)
        except Exception as exc:  # noqa: BLE001
            return ApiFailResponse(message=f"expose-endpoints failed: {exc}")
        return ApiSuccessResponse(data={"endpoints": [endpoint.model_dump(mode="json") for endpoint in endpoints]})

    @action.post(action_name="activate")
    async def activate(self) -> "ApiResponse":
        """Project activation — the one "the user is now in this project" signal.

        Overrides the generic all-types ``activate`` for projects only:
        ``ActionRegistry.get_by_name`` resolves ``project.activate`` before the
        bare ``activate``, and ``action.all`` builds that key from this class's
        ``type`` field default. The recency stamp is delegated to the generic
        handler verbatim, so the response contract (``{"last_active_at": …}``) is
        unchanged.

        The auto-index is a DETACHED task, never awaited. The caller is a
        fire-and-forget recency stamp from ``setContextEntityTypeId`` on the
        frontend, whose equality guard means this fires exactly once per real
        project switch. Detaching is what guarantees an index conflict (409) or a
        slow walk can never reach the activation response.
        """
        from flow_sdk.builtin.project_dependencies import schedule_resolve  # noqa: PLC0415
        from flow_sdk.core.entity.entity_model import _http_activate
        from flow_sdk.fs_store.indexer.auto_index import schedule_auto_index

        resp = await _http_activate(self)
        if isinstance(resp, ApiSuccessResponse):
            schedule_auto_index(str(self.id), created=False)
            if self.remote:
                self.schedule_files_update(str(self.id))  # what the others published while this computer was off
            # Required dependencies arrive on their own when the project is opened —
            # detached for the same reason as the index: a clone never delays activation.
            schedule_resolve(self)
        return resp

    # ── Dependencies (``flow.json``) ─────────────────────────────────────────
    #
    # The folders this project expects in its context, declared in ``flow.json`` at
    # its root and resolved to folders on this machine by
    # ``flow_sdk.builtin.project_dependencies`` — the one owner. The verbs below are
    # thin: they write the file, then resolve.

    async def dependencies(self, *, fetch: bool = False, asset: str | None = None) -> "list[DependencyState]":
        """Every declared dependency as it stands here. ``fetch=False`` (the default)
        never touches the network: a dependency not on this machine yet reads ``missing``."""
        from flow_sdk.builtin import project_dependencies  # noqa: PLC0415

        if asset:
            if fetch:
                await project_dependencies.asset_holder(self, asset)
                await project_dependencies.resolve(self, fetch=True)
            return await project_dependencies.inspect_dependencies(self, asset=asset)
        return await project_dependencies.resolve(self, fetch=fetch, index=fetch)

    async def dependency_candidates(self, *, asset: str) -> list[str]:
        from flow_sdk.builtin import project_dependencies  # noqa: PLC0415

        return await project_dependencies.source_candidates(self, asset=asset)

    async def preview_dependencies(self, *, asset: str, sources: list[str]) -> "list[DependencyState]":
        from flow_sdk.builtin import project_dependencies  # noqa: PLC0415
        from flow_sdk.dependencies.resolve import typeid_of  # noqa: PLC0415
        from flow_sdk.schema.data_spec.flow_json_spec import parse_source  # noqa: PLC0415

        candidates = set(await self.dependency_candidates(asset=asset))
        for source in sources:
            parsed = parse_source(source)
            if parsed.kind != "ref" or typeid_of(parsed) not in candidates:
                raise ValueError(f"{source!r} is not a data source in this project")
        return await project_dependencies.inspect_dependencies(self, asset=asset, sources=sources)

    @_changes_status
    async def resolve_dependencies(self, *, update: bool = False, only: str = "") -> "list[DependencyState]":
        """Fetch what is missing (clone, hub), link and index it. ``update`` fast-forwards
        the clones Flowpad made and Local packages (``only`` that one); any other checkout
        you made is never pulled."""
        from flow_sdk.builtin import project_dependencies  # noqa: PLC0415

        return await project_dependencies.resolve(self, fetch=True, update=update, only=only)

    @_changes_status
    async def check_dependency_updates(self) -> "list[DependencyState]":
        """Fetch the remotes of the clones Flowpad made and of Local packages, so their ``behind`` counts are current."""
        from flow_sdk.builtin import project_dependencies  # noqa: PLC0415

        return await project_dependencies.check_updates(self)

    @_changes_status
    async def add_dependency(
        self,
        source: str,
        *,
        name: str | None = None,
        path: str | None = None,
        optional: bool = False,
        local: bool = False,
        label: str | None = None,
        description: str | None = None,
        asset: str | None = None,
        background: bool = False,
    ) -> "DependencyState":
        """Declare a dependency in ``flow.json`` and resolve it.

        ``source`` is an id (``<type>-<uuid>`` / ``<kind>.id.<uuid>``), a source string
        (``git+<url>#<branch>``, ``hub:<project id>``, ``file:<path>``), a bare git URL, or a
        folder on disk. A folder inside a git repository is written as its repository — never
        as its path — so the line means the same thing on a teammate's machine.

        ``asset`` (a TypeId) declares it in THAT asset's own ``flow.json`` instead of the
        project's — ids only. ``label`` / ``description`` are the entry's human-friendly name.
        ``background`` returns as soon as flow.json is written, with the entry as it reads
        from the file; the fetch, index and Load then run detached (see ``schedule_add``).

        ``local`` keeps it on this device only: it is never written to ``flow.json`` (or any
        file of the project), so nothing committed or shared records that it exists.
        """
        from flow_sdk.assets import flow_json  # noqa: PLC0415
        from flow_sdk.builtin import project_dependencies  # noqa: PLC0415
        from flow_sdk.schema.data_spec.flow_json_spec import FlowDependency, parse_id, parse_source  # noqa: PLC0415
        from flow_sdk.utils.git_identity import parse_git_origin_url  # noqa: PLC0415

        if not self.fs_storage_mount_path:
            raise ValueError("this project has no folder to hold a flow.json")
        raw = str(source or "").strip()
        default_name, rel = None, "."
        if asset:
            state = await project_dependencies.add_to_asset(
                self,
                asset,
                raw,
                name=name,
                label=label,
                description=description,
                optional=optional,
            )
            return await project_dependencies.load_dependency(state)
        if raw.startswith(("git+", "hub:", "file:")) or parse_id(raw):
            parse_source(raw)
        elif Path(raw).expanduser().is_dir():
            folder = canonical_posix_path(str(Path(raw).expanduser()))
            if is_path_under(folder, canonical_posix_path(self.fs_storage_mount_path)):
                raise ValueError(f"{folder} is inside this project — a project cannot depend on its own folder")
            if local:
                # The user's own checkout, used as it stands — not re-cloned from its origin.
                default_name, raw = Path(folder).name, f"file:{folder}"
            else:
                default_name, raw, rel = await project_dependencies.declaration_for_path(folder)
        elif parse_git_origin_url(raw):
            raw = f"git+{raw}"
        else:
            raise ValueError(f"{source!r} is not an id, a folder, a git URL, or a git+/hub:/file: source")
        if not default_name:
            default_name = project_dependencies.default_name(raw)
        dep = FlowDependency(
            name=name or project_dependencies.safe_name(default_name),
            source=raw,
            path=path or rel,
            required=not optional and not local,
            local=local,
            label=label or None,
            description=description or None,
        )
        if local:
            if dep.parsed.kind == "ref":
                raise ValueError("a local package is a folder or a repository, not an id")
            project_dependencies.save_local_package(str(self.id), dep)
            states = await project_dependencies.resolve(self, fetch=True)
            return await project_dependencies.load_dependency(
                next(s for s in states if s.name == dep.name and s.via is None)
            )
        flow_json.write_dependency(Path(self.fs_storage_mount_path), dep)
        install = [dep.name] if optional else []
        if background:
            # Answer from flow.json alone; the fetch, index and Load run detached. Indexing a
            # large folder takes minutes, and a request must never be held that long.
            states = await project_dependencies.inspect_dependencies(self)
            project_dependencies.schedule_add(self, dep.name, install=install)
            return next(s for s in states if s.name == dep.name and s.via is None)
        states = await project_dependencies.resolve(self, fetch=True, install=install)
        return await project_dependencies.load_dependency(
            next(s for s in states if s.name == dep.name and s.via is None)
        )

    @_changes_status
    async def remove_dependency(self, name: str, *, asset: str | None = None) -> "list[DependencyState]":
        """Drop ``name`` from ``flow.json``; its folder leaves the context. The folder on
        disk is never touched."""
        from flow_sdk.assets import flow_json  # noqa: PLC0415
        from flow_sdk.builtin import project_dependencies  # noqa: PLC0415
        from flow_sdk.plugins import package  # noqa: PLC0415

        if asset:
            return await project_dependencies.remove_from_asset(self, asset, name)
        if not self.fs_storage_mount_path:
            return []
        plugins = await asyncio.to_thread(package.packages_of, self)
        if not project_dependencies.drop_local_package(str(self.id), name):
            flow_json.drop_dependency(Path(self.fs_storage_mount_path), name)
        states = await self.dependencies()
        await package.left(self, plugins)
        return states

    async def update_dependency(
        self,
        name: str,
        *,
        source: str | None = None,
        optional: bool | None = None,
        label: str | None = None,
        description: str | None = None,
    ) -> "list[DependencyState]":
        """Edit ``name``'s entry in ``flow.json`` in place — only the fields given change
        (``""`` clears a label/description). Nothing is fetched or installed: a required
        package that is now missing shows up as a warning, like any other."""
        from flow_sdk.assets import flow_json  # noqa: PLC0415
        from flow_sdk.schema.data_spec.flow_json_spec import parse_source  # noqa: PLC0415

        if not self.fs_storage_mount_path:
            raise ValueError("this project has no folder to hold a flow.json")
        root = Path(self.fs_storage_mount_path)
        dep = flow_json.read(root).find(name)
        if dep is None:
            raise ValueError(f"{name!r} is not declared in flow.json")
        patch: dict = {}
        if source is not None and source.strip() != dep.source:
            patch["source"] = source.strip()
            parse_source(patch["source"])
        if optional is not None:
            patch["required"] = not optional
        if label is not None:
            patch["label"] = label or None
        if description is not None:
            patch["description"] = description or None
        if patch:
            flow_json.write_dependency(root, dep.model_copy(update=patch))
        return await self.dependencies()

    async def install_dependency(self, name: str) -> "DependencyState":
        """Bring in an OPTIONAL dependency — optional ones are never fetched on their own."""
        from flow_sdk.builtin import project_dependencies  # noqa: PLC0415

        states = await project_dependencies.resolve(self, fetch=True, install=[name])
        found = next((s for s in states if s.name == name and s.via is None), None)
        if found is None:
            raise ValueError(f"{name!r} is not declared in flow.json")
        return await project_dependencies.load_dependency(found)

    def dismiss_dependency_warning(self, name: str) -> None:
        """Stop warning about a missing required dependency until Flowpad restarts."""
        from flow_sdk.builtin import project_dependencies  # noqa: PLC0415

        project_dependencies.dismiss(str(self.id), name)

    async def dependency_warnings(self) -> "list[DependencyState]":
        """Required dependencies that are not here and were not dismissed."""
        from flow_sdk.builtin import project_dependencies  # noqa: PLC0415

        return project_dependencies.warnings_for(str(self.id), await self.dependencies())

    @staticmethod
    def _states(states: "list[DependencyState]") -> list[dict]:
        return [s.model_dump(mode="json") for s in states]

    @action.get(action_name="dependencies")
    async def dependencies_action(self, asset: str = "", declarers: bool = False, now: bool = False) -> "ApiResponse":
        """`GET /project/<id>/dependencies` — every declared dependency, and the warnings.
        ``?declarers=1`` adds ``declarers``: every asset whose own flow.json declares
        dependencies, with all its entries (the walk above lists each dependency once).
        ``?now=1``: do not wait for a resolve that is running, answer as things stand; with ``resolving``
        true, ``dependencies.changed`` says when to ask again. A script wants the last word."""
        from flow_sdk.builtin import project_dependencies  # noqa: PLC0415

        try:
            if now and not asset and project_dependencies.turn_taken(str(self.id)):
                states = await project_dependencies.states_now(self)
            else:
                states = await self.dependencies(asset=asset or None)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        warnings = project_dependencies.warnings_for(str(self.id), states)
        return ApiSuccessResponse(
            data={
                "dependencies": self._states(states),
                "warnings": self._states(warnings),
                # True while a resolve (the one opening the project started, say) is still fetching: a
                # ``missing`` dependency may be on its way — the caller should not warn yet.
                "resolving": project_dependencies.is_resolving(str(self.id)),
                # The context the resolved dependencies give: a background add lands it, and a listing
                # is how a caller learns it (the add itself answered before the fetch).
                **self._context_payload(),
                **(
                    {"declarers": [d.model_dump(mode="json") for d in await project_dependencies.declarers(self)]}
                    if declarers
                    else {}
                ),
            }
        )

    @action.get(action_name="dependency-candidates")
    async def dependency_candidates_action(self, asset: str = "") -> "ApiResponse":
        try:
            candidates = await self.dependency_candidates(asset=asset)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"source_typeids": candidates})

    @action.post(action_name="preview-dependencies")
    async def preview_dependencies_action(self, asset: str = "", sources: list[str] | None = None) -> "ApiResponse":
        from flow_sdk.builtin import project_dependencies  # noqa: PLC0415

        try:
            states = await self.preview_dependencies(asset=asset, sources=sources or [])
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(
            data={
                "dependencies": self._states(states),
                "warnings": self._states(project_dependencies.warnings_for(str(self.id), states)),
            }
        )

    @action.post(action_name="add-dependency")
    async def add_dependency_action(
        self,
        source: str = "",
        name: str = "",
        path: str = "",
        optional: bool = False,
        local: bool = False,
        label: str = "",
        description: str = "",
        asset: str = "",
    ) -> "ApiResponse":
        try:
            state = await self.add_dependency(
                source,
                name=name or None,
                path=path or None,
                optional=optional,
                local=local,
                label=label or None,
                description=description or None,
                asset=asset or None,
                background=True,
            )
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"dependency": state.model_dump(mode="json"), **self._context_payload()})

    @action.post(action_name="remove-dependency")
    async def remove_dependency_action(self, name: str = "", asset: str = "") -> "ApiResponse":
        if not name:
            return ApiFailResponse(message="name is required", status_code=400)
        try:
            states = await self.remove_dependency(name, asset=asset or None)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"dependencies": self._states(states), **self._context_payload()})

    @action.post(action_name="update-dependency")
    async def update_dependency_action(
        self,
        name: str = "",
        source: str | None = None,
        optional: bool | None = None,
        label: str | None = None,
        description: str | None = None,
    ) -> "ApiResponse":
        if not name:
            return ApiFailResponse(message="name is required", status_code=400)
        try:
            states = await self.update_dependency(
                name, source=source, optional=optional, label=label, description=description
            )
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return ApiSuccessResponse(data={"dependencies": self._states(states), **self._context_payload()})

    @action.post(action_name="resolve-dependencies")
    async def resolve_dependencies_action(self, update: bool = False, only: str = "") -> "ApiResponse":
        states = await self.resolve_dependencies(update=update, only=only)
        return ApiSuccessResponse(data={"dependencies": self._states(states), **self._context_payload()})

    @action.post(action_name="check-dependency-updates")
    async def check_dependency_updates_action(self) -> "ApiResponse":
        states = await self.check_dependency_updates()
        return ApiSuccessResponse(data={"dependencies": self._states(states), **self._context_payload()})

    @action.post(action_name="install-dependency")
    async def install_dependency_action(self, name: str = "") -> "ApiResponse":
        try:
            state = await self.install_dependency(name)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=404)
        return ApiSuccessResponse(data={"dependency": state.model_dump(mode="json"), **self._context_payload()})

    @action.post(action_name="turn-on-plugin")
    async def turn_on_plugin_action(self, name: str = "") -> "ApiResponse":
        """`POST /project/<id>/turn-on-plugin {name}`: let the hooks and local servers of plugin package ``name``
        start by themselves on this machine. The person's choice, kept here and in no file of the project."""
        from flow_sdk.plugins import package  # noqa: PLC0415

        found = (await asyncio.to_thread(package.packages_of, self)).get(name)
        if found is None:
            return ApiFailResponse(message=f"{name!r} is not a plugin of this project", status_code=404)
        package.turn_on(str(self.id), name, found[1].runs)
        return ApiSuccessResponse(data={"dependencies": self._states(await self.dependencies())})

    @action.post(action_name="dismiss-dependency-warning")
    async def dismiss_dependency_warning_action(self, name: str = "") -> "ApiResponse":
        if not name:
            return ApiFailResponse(message="name is required", status_code=400)
        self.dismiss_dependency_warning(name)
        return ApiSuccessResponse(data={"dismissed": name})

    def _context_payload(self) -> dict:
        """The context fields a caller refreshes after a dependency change."""
        return {
            "include_dirs": self.include_dirs,
            "context_roots": self.context_roots,
            "context_dir_infos": self.context_dir_infos,
        }

    @action.post(action_name="adopt-helpdesk-from-git")
    async def adopt_helpdesk_from_git(
        self,
        url: str,
        branch: str = "",
        optional: bool = True,
    ) -> "ApiResponse":
        """Add a repo as a dependency and report the help desk it carries.

        Optional by default: a help desk portal is an ``addon`` (``ProjectSubkind``) — the
        host works without it, so a clone that cannot fetch it must not fail.

        This does NOT attach differently from ``add_dependency`` — it delegates to
        it verbatim and adds only a REPORT. That distinction is the
        whole design: a repo becomes a desk by shipping a manifest and being
        indexed, so forking the attach would create a second way for a folder to
        arrive and a second thing to keep correct. What the UI actually lacked
        was an answer to "did I just get a desk, and which one?", which needs
        path→entity resolution and therefore belongs on this side.

        ``outcome`` is a closed set rather than a handful of booleans, because
        each value is a different sentence to a person:

        * ``adopted`` — a desk was found and it is the one that will serve this
          project.
        * ``already_adopted`` — same, but the folder was already linked.
        * ``shadowed`` — a desk was found, but ANOTHER desk resolves first and
          keeps the tickets. See below; this is the dangerous one.
        * ``no_manifest`` — the repo carries no desk. The dependency stays (it is
          still a perfectly good dependency) and the caller is told.
        * ``invalid_desk_project_id`` — a desk IS here but names no usable queue,
          so tickets would fall through to somebody else's desk.
        * ``no_portal_project`` — a desk IS here but its checkout has no Project
          row, so the portal cannot be opened.

        **Why the shadowing check exists.** ``resolve_adopted_helpdesk`` walks
        ``direct_context_roots()`` — this project's own mount first, then its
        dependencies in declaration order — and stops at the first root holding a desk.
        "The desk under the root I just attached" is a DIFFERENT question. Report
        the second one and a project that already had a desk gets a success
        dialog naming the new vendor while every ticket keeps going to the old
        one, with nothing anywhere saying so. Routing a customer's support
        request to a company they did not choose is the worst failure this area
        has (see ``helpdesk_resolver``), so it is named, not smoothed over.
        """
        from flow_sdk.app.helpdesk_resolver import resolve_adopted_helpdesk  # noqa: PLC0415
        from flow_sdk.builtin.helpdesk import Helpdesk  # noqa: PLC0415

        before = {s.name for s in await self.dependencies() if s.state == "ready" and s.via is None}
        source = f"git+{url.strip()}" + (f"#{branch.strip()}" if branch and branch.strip() else "")
        try:
            dep = await self.add_dependency(source, optional=optional)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        if dep.state != "ready" or not dep.local_path:
            # The resolver's reason names the actual failure (auth, unreachable host).
            return ApiFailResponse(message=dep.reason or "Could not fetch the repository", status_code=502)

        root = mount_key(dep.local_path)
        base = {
            "dependency": dep.name,
            "path": root,
            "already_linked": dep.name in before,
            "helpdesk_id": None,
            "display_name": None,
            "welcome_message": None,
            "avatar_url": None,
            "desk_project_id": None,
            "portal_project_id": None,
            "shadowed_by": None,
        }

        all_desks = await Helpdesk.get_all({})
        desks = assets_under_roots(all_desks, [root]) if root else []
        if not desks:
            return ApiSuccessResponse(data={**base, "outcome": "no_manifest"})
        desk = desks[0]

        queue_id = desk.desk_project_id
        queue_id = queue_id.strip() if isinstance(queue_id, str) else ""
        found = {
            **base,
            "helpdesk_id": str(desk.id),
            "display_name": desk.display_name,
            "welcome_message": desk.welcome_message,
            "avatar_url": desk.avatar_url,
            "desk_project_id": queue_id or None,
        }
        if not is_valid_entity_id(queue_id):
            return ApiSuccessResponse(data={**found, "outcome": "invalid_desk_project_id"})

        # The portal's Project row is minted as a side effect of the git driver's
        # materialize; recover_by_path is the same belt-and-braces reconcile_bootstrap
        # carries, and for the same reason — index_by_mount never mints.
        projects_by_mount = await Project.index_by_mount()
        portal = projects_by_mount.get(root) or await Project.recover_by_path(root)
        if portal is None:
            # Not cosmetic: without a Project row `helpdesk-ensure` skips its
            # adopted branch and silently opens the hub's DEFAULT desk instead.
            return ApiSuccessResponse(data={**found, "outcome": "no_portal_project"})
        found["portal_project_id"] = str(portal.id)

        serving = await resolve_adopted_helpdesk(str(self.id))
        if serving is not None and mount_key(serving.mount_path) != root:
            # Same helper, same first-wins rule the resolver itself used, so the
            # desk we NAME as the shadow is the desk that actually serves.
            shadowing = assets_under_roots(all_desks, [mount_key(serving.mount_path)])
            shadow = shadowing[0] if shadowing else None
            return ApiSuccessResponse(
                data={
                    **found,
                    "outcome": "shadowed",
                    "shadowed_by": {
                        "path": mount_key(serving.mount_path),
                        "display_name": shadow.display_name if shadow is not None else None,
                        "desk_project_id": serving.queue_project_id,
                    },
                }
            )

        return ApiSuccessResponse(
            data={**found, "outcome": "already_adopted" if found["already_linked"] else "adopted"}
        )

    @action.post(action_name="folder-for-path")
    async def folder_for_path(self, path: str) -> "ApiResponse":
        """Get-or-create the ``Folder`` entity for a directory, without linking it.

        The share gate needs an entity to preflight, but only CONTEXT folders are
        linked — a directory the user is merely browsing inside the project's own
        tree has no ``Folder`` yet. Minting is idempotent (a Folder's id IS its
        origin key), so this is a safe get-or-create: it never attaches a context
        folder, never indexes, and returns the same id for the same directory
        forever. Deliberately NOT ``add-context-dir``: clicking Share must not
        silently restructure the project.
        """
        if not path:
            return ApiFailResponse(message="path is required")
        from pathlib import Path

        from flow_sdk.builtin.folder import Folder

        canonical = canonical_posix_path(path)
        if not Path(canonical).is_dir():
            return ApiFailResponse(message=f"not a directory: {canonical}", status_code=404)
        folder = await Folder.mint_for_path(canonical)
        return ApiSuccessResponse(
            data={
                "typeid": str(folder.typeid),
                "path": canonical,
                "origin_kind": folder.origin.kind if folder.origin else None,
            }
        )

    @action.post(action_name="setup-for-desktop")
    async def setup_for_desktop(self):
        """Connect project to desktop entities (workspace, agent, compute node).

        This action links the project to the @local workspace, @local agent, and @local compute node
        that were created during desktop bootstrap. Should be called after creating/opening a project
        in desktop mode.

        Returns:
            ApiSuccessResponse with workspace, agent, and compute_node entities
        """
        from flow_sdk.builtin.workspace import Workspace

        # Get the @local workspace
        local_workspace = await Workspace.get_by_uname("local")
        if local_workspace:
            # Add project as child of workspace
            await local_workspace.attach_child(self.typeid)
            logging.info(f"Connected project {self.id} to @local workspace {local_workspace.id}")

        # Get (self-healing) the @local compute node. It is a shared singleton
        # resolved via ComputeNode.get_local(), NOT a project-owned resource —
        # so we deliberately do NOT attach_child it to the project. Making it a
        # child created an `is_child` edge that deleteWithChildren's cascading
        # delete would follow, destroying the global @local compute node and
        # breaking every PTY/agentic session on the instance. Per-project cloud
        # compute nodes (cloud mode) are a different path and remain legitimate
        # project children.
        local_compute_node = await ComputeNode.get_local()

        return ApiSuccessResponse(
            data={
                "workspace": local_workspace.model_dump() if local_workspace else None,
                "agent": None,
                "compute_node": local_compute_node.model_dump() if local_compute_node else None,
            }
        )

    # ── Collaboration helpers (merged from CollaborationSpace) ──────────────

    async def _upsert_member(self, member_id: str, name: str) -> dict:
        now = _now_iso()
        presence = list(self.presence or [])
        for m in presence:
            if m.get("member_id") == member_id:
                m["name"] = name
                m["last_seen_at"] = now
                if not m.get("joined_at"):
                    m["joined_at"] = now
                self.presence = presence
                await self.save()
                return m
        entry = {
            "member_id": member_id,
            "name": name,
            "joined_at": now,
            "last_seen_at": now,
        }
        presence.append(entry)
        self.presence = presence
        await self.save()
        return entry

    async def _touch_member(self, member_id: str) -> bool:
        presence = list(self.presence or [])
        now = _now_iso()
        for m in presence:
            if m.get("member_id") == member_id:
                m["last_seen_at"] = now
                self.presence = presence
                await self.save()
                return True
        return False

    @classmethod
    async def get_by_session_code(cls, code: str) -> "Project | None":
        """Find a Project whose session_code matches (case-insensitive)."""
        normalized = (code or "").upper().strip()
        if not normalized:
            return None
        all_projects = await cls.get_all()
        for proj in all_projects:
            if (proj.session_code or "").upper() == normalized:
                return proj
        return None

    @action.post(action_name="ensure-collaboration-code")
    async def _http_ensure_collaboration_code(self) -> ApiResponse:
        """Ensure this project has a session_code + host. Idempotent."""
        request_info = get_current_request_info()
        body: dict[str, Any] = await request_info.get_post_data() if request_info else {}
        host_name = body.get("host_name")
        host_member_id = body.get("host_member_id")
        changed = False
        if not self.session_code:
            self.session_code = _generate_session_code()
            changed = True
        if host_member_id and not self.host_member_id:
            self.host_member_id = host_member_id
            changed = True
        if changed:
            await self.save()
        # Seed the host as the first member on first call.
        if host_name and host_member_id:
            existing = next(
                (m for m in (self.presence or []) if m.get("member_id") == host_member_id),
                None,
            )
            if existing is None:
                await self._upsert_member(host_member_id, host_name)
        return ApiSuccessResponse(data=self.model_dump(mode="json"))

    @action.post(action_name="join-collaboration")
    async def _http_join_collaboration(self) -> ApiResponse:
        """POST body: {member_id, name} → add the caller to project.presence."""
        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        member_id = body.get("member_id")
        name = body.get("name")
        if not member_id or not name:
            return ApiFailResponse(message="member_id and name are required")
        await self._upsert_member(member_id=member_id, name=name)
        return ApiSuccessResponse(data=self.model_dump(mode="json"))

    @action.post(action_name="heartbeat-collaboration")
    async def _http_heartbeat_collaboration(self) -> ApiResponse:
        """POST body: {member_id} → bump last_seen_at for that member."""
        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        member_id = body.get("member_id")
        if not member_id:
            return ApiFailResponse(message="member_id is required")
        updated = await self._touch_member(member_id)
        return ApiSuccessResponse(data={"ok": updated, "presence": self.presence})

    # -- Move to another workspace -------------------------------------------

    @action.post(action_name="switch-workspace")
    async def switch_workspace_action(self, workspace: str = "") -> "ApiResponse":
        """`POST /project/<id>/switch-workspace {workspace}` — move this project into a
        workspace (empty: the default one). Answers ``{project, indexed}``; a refused move
        answers with the status its ``ProjectMoveError`` names."""
        try:
            indexed = await self.move_to_workspace(workspace.strip() or None)
        except ProjectMoveError as exc:
            return ApiFailResponse(message=str(exc), status_code=exc.status_code)
        except OSError as exc:
            return ApiFailResponse(message=f"could not move the project folder: {exc}", status_code=500)
        return ApiSuccessResponse(data={"project": self.model_dump(mode="json"), "indexed": indexed})

    async def move_to_workspace(self, workspace_id: str | None) -> bool:
        """Move this project's folder into a workspace and keep the SAME row.

        A workspace is a folder, and membership is where a project's folder is
        (``config.workspace_id_for_path``) — so a move IS a folder move, plus the
        bookkeeping that keeps this row the project: everything open in it is closed, the
        rows indexed from the old folder are dropped, the row is re-pointed (its record
        mirrors the path) and the new folder gets a full index. The id does not change, so
        tasks, conversations, processes and the wiki stay this project's.

        Returns whether that index ran; the move stands either way. Raises
        ``ProjectMoveError``: 404 the workspace is not on this node or the project has no
        folder, 400 it already lives there or is not a movable project, 409 the destination
        already holds a folder of that name — never auto-suffixed: a move must land where
        the user was told it would.
        """
        import shutil  # noqa: PLC0415

        from flow_sdk.builtin.faas.project_list import invalidate_project_list_cache  # noqa: PLC0415
        from flow_sdk.config import workspace_root_for_id  # noqa: PLC0415

        root = workspace_root_for_id(workspace_id)
        if root is None:
            raise ProjectMoveError(f"workspace {workspace_id} is not on this node", 404)
        src = self.fs_storage_mount_path or ""
        if not src or not os.path.isdir(src):
            raise ProjectMoveError("the project has no folder on this node", 404)
        if self.remote or self.system or self.protected_path or not self._visible():
            raise ProjectMoveError(f"project {self.name!r} cannot be moved", 400)
        src = canonical_posix_path(src)
        workspace_root = canonical_posix_path(root)
        if is_path_under(src, workspace_root):
            raise ProjectMoveError("the project is already in that workspace", 400)
        leaf = os.path.basename(src.rstrip("/"))
        target_dir = os.path.join(workspace_root, leaf)
        if os.path.exists(target_dir):
            raise ProjectMoveError(f"'{leaf}' already exists in that workspace", 409)

        await self.close_all_open()
        os.makedirs(workspace_root, exist_ok=True)
        await asyncio.to_thread(shutil.move, src, target_dir)
        path_keyed: dict[str, tuple[str, str]] = {}
        await self.unindex_folder(src, path_keyed=path_keyed)
        self.fs_storage_mount_path = target_dir
        await self.save()
        await self._reroot_paths(src, canonical_posix_path(target_dir))
        invalidate_projects_cache()
        invalidate_project_list_cache()
        indexed = await self._index_after_move()
        if indexed:
            await self._repoint_path_keyed(path_keyed, canonical_posix_path(target_dir))
        return indexed

    async def _repoint_path_keyed(self, moved: dict[str, tuple[str, str]], new_root: str) -> None:
        """What names a moved asset by id follows it to its new id.

        An asset that cannot hold an id in its own file (a document, a spreadsheet) is
        keyed on its path, so the move gave it a new one. ``moved`` is
        ``{path inside the project: (type, old id)}``, taken before the old rows were
        dropped; each is found again by its new path, and the favorites and message
        attachments installed as the old id are given the new one."""
        from flow_sdk.builtin.bookmark import Bookmark, BookmarkType  # noqa: PLC0415
        from flow_sdk.builtin.message_attachment import MessageAttachment  # noqa: PLC0415

        new_ids: dict[tuple[str, str], str] = {}
        for rel, (type_name, old_id) in moved.items():
            row = await Entity.get_by_asset_ref(f"{new_root}/{rel}", resolve_containing=False)
            if row is not None and row.get_type() == type_name and str(row.id) != old_id:
                new_ids[(type_name, old_id)] = str(row.id)
        if not new_ids:
            return
        try:
            for fav in await Bookmark.get_all({"bookmark_type": BookmarkType.FAVORITE.value}) or []:
                data = fav.data or {}
                new_id = new_ids.get((str(data.get("entity_type") or ""), str(data.get("entity_id") or "")))
                if new_id:
                    fav.data = {**data, "entity_id": new_id}
                    await fav.save()
            for (type_name, old_id), new_id in new_ids.items():
                for ma in (
                    await MessageAttachment.get_all({"asset_type": type_name, "installed_asset_id": old_id}) or []
                ):
                    ma.installed_asset_id = new_id
                    await ma.save()
        except Exception:  # noqa: BLE001 — a reference that will not save must not undo a finished move
            log.exception("[project-move] %s: re-pointing moved assets failed", self.id)

    async def _reroot_paths(self, old: str, new: str) -> None:
        """Rows that remember a path inside the old folder follow the project.

        A closed session keeps its ``workdir`` and a trigger its ``workdir`` /
        ``watch_path``. Left alone, resuming that session (or firing that trigger) would
        spawn in the OLD path — and a spawn creates its working directory, so the folder
        that was just moved would come back, empty, as a project of the old workspace.
        Dependency links need nothing: a link whose cached path is gone re-resolves.
        """
        from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
        from flow_sdk.builtin.artifact import Artifact  # noqa: PLC0415
        from flow_sdk.builtin.message_attachment import MessageAttachment  # noqa: PLC0415
        from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        # An installed attachment remembers where it was installed (uninstall removes from
        # there) and an artifact the file it delivers: neither is re-read from disk.
        for cls, field in (
            (AgenticProcess, "workdir"),
            (Trigger, "workdir"),
            (Trigger, "watch_path"),
            (MessageAttachment, "installed_root"),
            (Artifact, "asset_ref"),
        ):
            # LIKE narrows by prefix; ``is_path_under`` is the segment-safe check.
            rows = await cls.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.LIKE, operands=[field, f"{old}%"])))
            for row in rows:
                path = canonical_posix_path(getattr(row, field) or "")
                if not is_path_under(path, old):
                    continue
                try:
                    setattr(row, field, new + path[len(old) :])
                    await row.save()
                except Exception:  # noqa: BLE001 — one row that will not save must not undo a finished move
                    log.exception("[project-move] re-root %s %s.%s failed", cls.get_type(), row.id, field)

    async def _index_after_move(self) -> bool:
        """Full index of the new folder, queued behind any running one. False when it did
        not run (no node, a gated or unreadable root, an indexer failure) — the folder is
        already moved, so that is reported, never raised."""
        node = await ComputeNode.get_local(create=False)
        indexed = node is not None and await node._auto_index_project(
            str(self.id), force=True, trigger="switch-workspace", queue=True
        )
        if not indexed:
            log.warning("[project-move] %s: no index ran at %s", self.id, self.fs_storage_mount_path)
        return indexed

    async def close_all_open(self) -> None:
        """Close everything open in this project: its running agentic processes, the
        shells working inside its folder (background terminals included — a shell carries
        no reliable project id) and every remaining visible tab. Each goes through its own
        close path, one after the other; the tab strip is told once at the end. One that
        fails to close is logged and does not keep the rest open."""
        from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
        from flow_sdk.builtin.agentic_process.session_status import has_worker  # noqa: PLC0415
        from flow_sdk.builtin.shell import Shell, ShellStatus  # noqa: PLC0415
        from flow_sdk.builtin.tab import Tab, _resolve_tab_projects, broadcast_tabs_changed  # noqa: PLC0415
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        pid = str(self.id)
        folder = canonical_posix_path(self.fs_storage_mount_path or "")

        def in_folder(row) -> bool:
            return bool(folder and row.workdir and is_path_under(canonical_posix_path(row.workdir), folder))

        def live(proc) -> bool:
            return has_worker(str(proc.status), pty_mode=bool(proc.pty_mode))

        async def close_each(kind: str, rows) -> None:
            for row in rows:
                try:
                    await row.close()
                except Exception:  # noqa: BLE001 — one stuck row must not keep the rest open
                    log.exception("[project-move] close %s %s failed", kind, row.id)

        # LIKE narrows by prefix; ``in_folder`` is the segment-safe check (`/repo2` is not in `/repo`).
        by_workdir = QueryFilter(match=ExpressionNode(op=QueryOp.LIKE, operands=["workdir", f"{folder}%"]))
        processes = {p.id: p for p in await AgenticProcess.get_all({"project_id": pid})}
        if folder:
            processes.update({p.id: p for p in await AgenticProcess.get_all(by_workdir) if in_folder(p)})
        await close_each("process", [p for p in processes.values() if live(p)])
        if folder:
            closed = (ShellStatus.CLOSING, ShellStatus.CLOSED, ShellStatus.ERROR)
            shells = [s for s in await Shell.get_all(by_workdir) if s.status not in closed and in_folder(s)]
            await close_each("shell", shells)
        tabs = await Tab.get_all({"visible": True})
        await _resolve_tab_projects(tabs)
        await close_each("tab", [t for t in tabs if str(getattr(t, "project_id", None) or "") == pid])
        await broadcast_tabs_changed()

    @staticmethod
    def _record_metas_of(project_ids: set[str]) -> list[dict]:
        """The ``metadata.json`` of every on-disk record whose ``project_id`` is one of these
        projects, including shadow-only ones with no row (the delete reads rows from the
        DB and uses this only for those, and for a folder unindex). Malformed records and
        the projects' own are skipped. Blocking — it reads every record on the instance,
        once however many projects are asked about."""
        import json  # noqa: PLC0415

        from flow_sdk.fs_store import get_default_records_root  # noqa: PLC0415

        records_root = get_default_records_root()
        metas: list[dict] = []
        if not records_root.exists():
            return metas
        for type_dir in sorted(records_root.iterdir()):
            if not type_dir.is_dir():
                continue
            for rec_dir in type_dir.iterdir():
                meta_path = rec_dir / "metadata.json"
                if not meta_path.exists():
                    continue
                try:
                    data = json.loads(meta_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if data.get("project_id") not in project_ids:
                    continue
                if not data.get("type") or not data.get("id") or data.get("id") in project_ids:
                    continue
                metas.append(data)
        return metas

    @classmethod
    async def _sweep_shadow_orphans(cls, project_ids: set[str], done: set[str]) -> int:
        """Destroy the records of these deleted projects that exist only on disk — the ones
        the delete's DB query could not see. Reads every record, so it runs in a thread
        after the delete has answered. Returns how many were removed."""
        from flow_sdk.fs_store import FSRecord  # noqa: PLC0415

        removed = 0
        for meta in await asyncio.to_thread(cls._record_metas_of, project_ids):
            if meta["id"] in done:
                continue
            try:
                await FSRecord.from_dict(meta).destroy()
                removed += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("[project-delete] orphan %s:%s failed: %s", meta.get("type"), meta.get("id"), exc)
        return removed

    async def unindex_folder(self, root: str, *, path_keyed: dict[str, tuple[str, str]] | None = None) -> int:
        """Drop every record of this project that was indexed from a file under ``root``
        (DB row, FTS entry, wiki edges and the on-disk shadow) — the old folder after a
        move. Records with no file (processes, chats) stay. Returns how many were dropped.
        ``path_keyed`` is filled with ``{path under root: (type, id)}`` for the assets whose
        file cannot hold an id — the ones a move re-ids (``_repoint_path_keyed``)."""
        from flow_sdk.fs_store import FSRecord  # noqa: PLC0415
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        root = canonical_posix_path(root)
        dropped = 0
        for meta in await asyncio.to_thread(self._record_metas_of, {str(self.id)}):
            asset = meta.get("asset_ref")
            if not isinstance(asset, str) or not is_path_under(canonical_posix_path(asset), root):
                continue
            info = SchemaRegistry.get(str(meta.get("type") or ""))
            if path_keyed is not None and info is not None and not info.carrier.writable and meta.get("id"):
                path_keyed[canonical_posix_path(asset)[len(root) :].lstrip("/")] = (str(meta["type"]), str(meta["id"]))
            try:
                await FSRecord.from_dict(meta).destroy()
                dropped += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("[project-move] unindex %s:%s failed: %s", meta.get("type"), meta.get("id"), exc)
        return dropped

    async def _delete_with_children(
        self,
        *,
        folder: str = "rmtree",
        delete_chats: bool = True,
        harness_index: "HarnessIndex | None" = None,
        sweep_orphans: bool = True,
    ) -> dict:
        """Permanently delete this project and everything that belongs to it.

        ``folder`` says what happens to the user's own files at
        ``fs_storage_mount_path``: ``rmtree`` destroys them (the default here, for
        internal callers that own the folder; the HTTP route and the assets-page
        dialog pass ``keep`` unless the user asks), ``trash`` moves them to the
        desktop Trash so the deletion is recoverable, and ``keep`` leaves them
        alone. Everything else — the child records, their bundles, the ``@local``
        detach and the project's own record — is identical in all three, which
        is why the cleanup screen calls this rather than growing its own
        deletion: the cascade guards below are the part nobody should re-derive.

        ``delete_chats`` also removes native worker history and registrations
        for this cwd. When False, the chat files survive removal of their index
        rows and can be discovered again. ``harness_index`` lets bulk cleanup
        reuse its single scan of the native stores.
        ``sweep_orphans=False`` is for a caller deleting many projects, which runs
        ``_sweep_shadow_orphans`` once for all of them: the sweep reads every record.

        Irreversible. Removes, for the project and for every indexed record
        whose ``project_id`` is this project:
          * the DB row + FTS entry + wiki edges (via ``FSRecord.destroy``),
          * the on-disk record shadow under ``records/<type>/<type>-@<id>/``,
          * the ``records_data`` bundle (both the canonical ``<type>-@<id>``
            and the legacy ``<id>``-only shape used by index types),
        and finally the project's own source folder on disk when its dynamic
        ``protected_path`` policy permits that destructive operation
        (``fs_storage_mount_path`` — the user's real files).

        The children come from the DB (one ``project_id`` query); records that exist
        only as an on-disk shadow are swept afterwards in the background
        (``_sweep_shadow_orphans``), so the delete never reads every record on the
        instance while the person waits.
        """
        import logging  # noqa: PLC0415
        import shutil  # noqa: PLC0415

        from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
        from flow_sdk.fs_store import FSRecord, get_default_records_data_root  # noqa: PLC0415
        from flow_sdk.fs_store.operations.project_cleanup import HarnessIndex, clear_harness_state  # noqa: PLC0415

        log = logging.getLogger(__name__)
        pid = str(self.id)
        data_root = get_default_records_data_root()
        ap_type = AgenticProcess.get_type()

        def _purge_data(rtype: str, rid: str) -> None:
            # records_data has two on-disk shapes: the current bare <id>/ and the
            # legacy uname-sigil <type>-@<id>/ (pre-rename installs).
            for sub in (str(rid), f"{rtype}-@{rid}"):
                p = data_root / rtype / sub
                try:
                    shutil.rmtree(p)  # idempotent — FileNotFoundError when absent
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    log.warning("[project-delete] records_data rmtree failed %s: %s", p, exc)

        async def _destroy(meta: dict) -> None:
            rtype, rid = meta["type"], meta["id"]
            # Build the record from the row we already read — no read of
            # metadata.json. destroy() = DB row + FTS + wiki + shadow.
            try:
                if rtype == ap_type and not delete_chats:
                    proc = await AgenticProcess.get_by_id(rid)
                    if proc is not None:
                        await proc.delete(delete_chats=False)
                await FSRecord.from_dict(meta).destroy()
            except Exception as exc:  # noqa: BLE001
                log.warning("[project-delete] destroy %s:%s failed: %s", rtype, rid, exc)
            await asyncio.to_thread(_purge_data, rtype, rid)

        # 1. Every child row, from one DB query (materialized before any destroy).
        from flow_sdk.db import get_db_driver  # noqa: PLC0415

        targets = [m for m in await get_db_driver().entity_metas_for_project(pid) if m["id"] != pid]

        # 1b. Terminate live workers BEFORE destroying their rows. ``_destroy``
        #     only removes the DB row + shadow; it never touches the OS child.
        #     A deleted agentic_process whose codex/claude worker is still
        #     running leaks that process — and the orphan keeps holding its
        #     session's writer lock, so a later ``resume`` of the same session
        #     collides ("thread already has an active writer") and stalls. Reap
        #     the worker through the normal teardown (SIGTERM -> SIGKILL + PTY
        #     kill) first. Each ``exit()`` blocks on its own worker's reap
        #     (up to a few seconds), so run them concurrently — the reaps target
        #     distinct pids and don't share a lock. Failed teardown must abort
        #     deletion; a surviving writer could recreate the history.
        async def _reap_worker(meta: dict) -> None:
            proc = await AgenticProcess.get_by_id(meta["id"])
            if proc is not None:
                result = await proc.exit()
                if proc.shell_id and isinstance(result, ApiFailResponse):
                    raise RuntimeError(f"Could not stop chat {proc.id}: {result.message}")

        await asyncio.gather(*(_reap_worker(m) for m in targets if m.get("type") == ap_type))

        # Resolve native paths while the cwd and transcripts still exist. Stop
        # writers first; remove history before deleting rows can tombstone it.
        chat_cleanup = None
        if delete_chats and self.fs_storage_mount_path:
            index = harness_index or await asyncio.to_thread(HarnessIndex.build)
            chat_cleanup = await asyncio.to_thread(
                clear_harness_state,
                {"cwd": self.fs_storage_mount_path},
                index,
            )

        # 2. Destroy each child record.
        for meta in targets:
            await _destroy(meta)

        # 3. Delete the project's own source folder on disk (the user's files),
        #    unless the dynamic path policy marks it as protected. That policy
        #    also covers SDK-shipped system projects, so deleting the Flowpad
        #    Assistant cannot rmtree the shipped docs/skills/agents out of the
        #    install. Portal checkouts live under the workspace and stay
        #    deletable.
        mount = self.fs_storage_mount_path
        folder_mechanism: str | None = None
        if mount and folder == "keep":
            log.info("[project-delete] keeping source folder %s", mount)
        elif mount and not self.protected_path:
            try:
                if folder == "trash":
                    from flow_sdk.fs_store.path_utils import trash_path  # noqa: PLC0415

                    folder_mechanism = trash_path(mount)
                else:
                    from flow_sdk.claude_env import _rmtree_safe  # noqa: PLC0415

                    # git writes pack files read-only; on Windows a bare rmtree stops on them.
                    await asyncio.to_thread(_rmtree_safe, mount)  # idempotent — FileNotFoundError when absent
            except FileNotFoundError:
                pass
            except OSError as exc:
                log.warning("[project-delete] source folder %s failed %s: %s", folder, mount, exc)
        elif mount:
            log.warning("[project-delete] preserved protected source path %s", mount)

        # 4. Sever the shared @local compute node from EVERY parent before
        #    deleting the project record. Destroying the project record cascades
        #    down `is_child` edges (sqlite delete walks get_children_sub_tree),
        #    and older projects were set up with the @local compute node
        #    mistakenly attached as a child (see setup_for_desktop). A
        #    ``self.detach_child`` only cut the edge on THIS project — so when a
        #    nested/descendant project in the subtree carried the legacy edge,
        #    the cascade still walked into @local and destroyed the global
        #    compute node, breaking every PTY/agentic session (the 9007
        #    incident). Detach @local from all its parents so no delete subtree
        #    can reach it, regardless of which project holds the edge.
        #    Idempotent: a no-op when @local has no parents.
        try:
            # Read-only resolve: do NOT mint a node just to detach it.
            local_compute_node = await ComputeNode.get_local(create=False)
            if local_compute_node:
                await local_compute_node.detach_from_all_parents()
        except Exception as exc:  # noqa: BLE001
            log.warning("[project-delete] detach @local compute node failed: %s", exc)

        # 5. Delete the project's own record (DB row + FTS + wiki + shadow + data).
        await _destroy({"type": self.type, "id": pid})

        # 6. The picker's cached disk scan may still list the removed folder.
        from flow_sdk.builtin.faas.project_list import invalidate_project_list_cache  # noqa: PLC0415

        invalidate_project_list_cache()

        # 7. Shadow-only records (a metadata.json with no row) are invisible to the
        #    query above; sweep them off the request path.
        from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

        if sweep_orphans:
            create_detached_task(
                self._sweep_shadow_orphans({pid}, {m["id"] for m in targets}), name=f"project-orphans-{pid}"
            )

        return {
            "project_id": pid,
            "deleted_children": len(targets),
            "delete_chats": delete_chats,
            "chat_cleanup": chat_cleanup,
            "folder": folder,
            "folder_mechanism": folder_mechanism,
        }

    async def _folder_delete_refusal(self) -> str | None:
        """Why this project's folder must not be removed from disk, or None.

        A folder delete may only ever reach this project's own files: never a
        protected path (root, home, a workspace root), and never a folder another
        project lives in, sits inside, or shares. The mount is stored canonical
        (links resolved), so it is the very path the dialog showed, and ``rmtree``
        does not follow links below it."""
        mount = self.fs_storage_mount_path
        if not mount:
            return "this project has no folder on disk"
        if self.protected_path:
            return f"{mount} is a protected folder and is never deleted"
        from flow_sdk.db.drivers.query import QueryFilter  # noqa: PLC0415

        # Any row on or below the folder blocks it, hidden or not: its files would go
        # too. An enclosing row blocks only when visible, the rule nesting uses:
        # hidden rows (the workspace root, shipped assets) enclose every project.
        others = [p for p in await self._mount_owners(mount) if str(p.id) != str(self.id)]
        others += [p for p in await self._enclosing_owners(mount) if p._visible()]
        others += await type(self).get_all(QueryFilter(match=self._mounted_under(mount)))
        if others:
            names = ", ".join(sorted({f"{p.name!r} ({p.fs_storage_mount_path})" for p in others}))
            return f"{mount} is shared with other projects: {names}"
        return None

    @action.post(action_name="delete-with-children")
    async def _http_delete_with_children(self) -> ApiResponse:
        """Permanently delete this project and all of its children. Irreversible.

        The project folder on disk is the user's own work: it is removed only when
        the body says ``delete_folder: true``, and kept otherwise."""
        request_info = get_current_request_info()
        body = await request_info.get_post_data() if request_info else {}
        if not isinstance(body, dict):
            return ApiFailResponse(message="body must be an object", status_code=400)
        for key, default in (("delete_chats", True), ("delete_folder", False)):
            if not isinstance(body.get(key, default), bool):
                return ApiFailResponse(message=f"{key} must be a boolean", status_code=400)
        if body.get("delete_folder", False):
            refusal = await self._folder_delete_refusal()
            if refusal:
                # Refuse the whole request: removing the row and silently keeping the
                # folder would answer a different question than the user asked.
                return ApiFailResponse(message=refusal, status_code=409)
        result = await self._delete_with_children(
            folder="rmtree" if body.get("delete_folder", False) else "keep",
            delete_chats=body.get("delete_chats", True),
        )
        return ApiSuccessResponse(data=result)
