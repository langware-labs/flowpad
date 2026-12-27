"""Tag — OPTIONAL enrichment of a dot-taxonomy tag name ("blessing").

A tag is fundamentally just a validated string (``flow_sdk/tags/grammar``);
the whole system works with anonymous tags — the bus routes them, kind
fields carry them, nothing requires a row. A Tag entity exists only where a
name deserves documentation, display, namespace ownership, or hub sync.

Identity is the name: ``id = mint_uuid("tag:<canonical name>")`` (uuid5), so
blessing the same name on any instance — or long after the name was first used
anonymously — always converges on the same entity (hub sync dedupes for free).
The taxonomy graph is DERIVED from dot-paths (``grammar.tag_tree``); no
edges are ever stored.

Resolution is wiki-link-style (``resolve_tag`` → entity or None) and NEVER
mints: blessing is a deliberate act (author, UI, seeder) — an event storm on
the bus must not become an entity storm.

CRUD is generic. Stream Inbox management adds explicit rename/delete actions so the
message bindings and their automations change together, on the backend.
"""

import asyncio
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

from pydantic import field_validator

from flow_sdk.api.api_types.api_field import APIField
from flow_sdk.core import Entity, action
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.lw_spec import TagDropSpec, TagPutSpec, TagWriteResultSpec
from flow_sdk.schema.types import EntityType
from flow_sdk.tags.grammar import normalize_tag

if TYPE_CHECKING:
    from flow_sdk.lw.collection import ProjectWrite


def _find_answered_revision(doc: Path, written: bytes) -> str:
    """The revision a write answers once its doc is indexed. Indexing may stamp the doc's id into it: then it is
    the revision of the stamped doc. Any other difference is someone else's write, which the caller has not seen,
    so it gets the revision of its own and its next write is refused. So does a doc that cannot be read back."""
    from flow_sdk.assets.document import content_revision, read_document_bytes
    from flow_sdk.assets.frontmatter import merge_frontmatter
    from flow_sdk.capsules.errors import CapsuleError

    ours = written
    try:
        now = doc.read_bytes()
        doc_id = read_document_bytes(now).fields.get("id")
        if doc_id and merge_frontmatter(written.decode("utf-8"), {"id": doc_id}, prepend=True).encode("utf-8") == now:
            ours = now
    except (OSError, ValueError, CapsuleError):
        pass  # the write itself landed: its own revision is the answer
    return content_revision(ours)


class Tag(Entity):
    """A blessed dot-taxonomy tag whose canonical ``name`` is its natural key."""

    type: str = APIField(default=EntityType.TAG.value)
    name: str = APIField(description="Canonical dot-separated tag name")
    title: Optional[str] = APIField(default=None, description="UX display label")
    description: Optional[str] = APIField(default=None, description="What events/things under this tag mean")
    color: Optional[str] = APIField(default=None, description="Optional #RRGGBB chip colour")
    icon_key: Optional[str] = APIField(
        default=None, pattern=r"^[A-Za-z][A-Za-z0-9]*$", description="Lucide badge shown on the tag icon"
    )
    stream_inbox: bool = APIField(default=False, description="Shown in Stream Inbox tags management; not a classifier eligibility gate")

    @field_validator("color")
    @classmethod
    def _color(cls, value):
        import re

        if value is not None and not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ValueError("color must be #RRGGBB or null")
        return value
    # Rename seam: renames never mutate identity (name IS identity) — the old
    # tag stays, deprecated, pointing at its successor.
    alias_of: Optional[str] = APIField(default=None, description="Canonical successor name when this tag was renamed")
    deprecated: bool = APIField(default=False, description="Hidden from authoring surfaces")
    # NOTE: the `system` display flag is the BASE Entity field (entity_model
    # `system: bool` APIField). Because every APIField is client-writable via
    # generic CRUD, that flag carries NO authority — the reserved-root gate
    # below keys on in-process seeding provenance (`_seeding`), never on the
    # field. `save()` also re-derives the flag on new rows so a client cannot
    # even display-spoof it.

    def __init__(self, **data: Any) -> None:
        # allocate_id normalizes the name it mints from; the field validator
        # canonicalizes the stored field on every path (incl. model_validate,
        # which bypasses this __init__). No third normalize needed here.
        data["id"] = self.allocate_id(data)
        super().__init__(**data)

    @field_validator("name", mode="before")
    @classmethod
    def _canonical_name(cls, value: Any) -> str:
        # Strict gate on EVERY construction path (direct init, model_validate,
        # from_record): entities adopt only canonical names — the bus stays
        # permissive and anonymous tags are never validated there.
        return normalize_tag(value)

    async def save(self, owner=None, notify: bool = True) -> "Tag":
        """Reserved-root gate on NEW rows: only in-process seeding may create a
        tag under a system-owned first segment. Provenance is the `_seeding`
        contextvar — never a model field, since every API field is
        client-writable through generic CRUD. Existing rows (created_by set,
        e.g. hub-synced updates) pass through. The BUS never checks — this
        guards entity adoption only, routing stays taxonomy-free."""
        if not self.created_by:  # new row
            seeding = _seeding.get()
            root = self.name.split(".", 1)[0]
            if root in RESERVED_ROOTS and not seeding:
                raise ValueError(
                    f'"{root}" is a reserved system root — user tags belong under '
                    f"a --<namespace>-- prefix or a non-reserved root"
                )
            # Display flag derives from provenance on creation (no spoofing).
            self.system = seeding
        return await super().save(owner=owner, notify=notify)

    @action.get(action_name="message-tag-impact")
    async def message_tag_impact(self):
        from flow_sdk.responses.response import ApiSuccessResponse
        from flow_sdk.stream_inbox.tag_management import impact

        return ApiSuccessResponse(data=await impact(self))

    @action.post(action_name="rename-message-tag")
    async def rename_message_tag(self):
        from flow_sdk.request_context.methods import get_current_request_info
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse
        from flow_sdk.stream_inbox.tag_management import rename

        body = await get_current_request_info().get_post_data()
        try:
            return ApiSuccessResponse(data=await rename(self, body))
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)

    @action.post(action_name="delete-message-tag")
    async def delete_message_tag(self):
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse
        from flow_sdk.stream_inbox.tag_management import delete

        try:
            return ApiSuccessResponse(data=await delete(self))
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)

    @action.get(action_name="statements")
    async def statements_action(self, project_id: str) -> ApiResponse:
        """`GET /tag/<id>/statements?project_id=` — the tag's block in a project and the doc it is in."""
        from flow_sdk.builtin.remote_worker_session import project_folder
        from flow_sdk.lw.collection import read_in_project

        folder = await project_folder(project_id)
        if folder is None:
            return ApiFailResponse(message=f"Project {project_id} has no folder on this computer", status_code=404)
        return ApiSuccessResponse(data=await asyncio.to_thread(read_in_project, Path(folder), self.name))

    # ``body`` is built by the action dispatcher from this annotation, so this module has no ``annotations`` future.
    @action.post(action_name="put")
    async def put_action(self, body: TagPutSpec) -> ApiResponse:
        """`POST /tag/<id>/put` — `flow tag put` for this tag in a project (``docs/lw.md``). A project whose docs
        do not carry the tag gets a new doc. 400 with the command's ``problems`` when the block is refused, 409
        when the doc is not at ``expected_revision``; nothing is written in either case."""
        from flow_sdk.lw.collection import put_in_project

        return await self._write_statements(body.project_id, lambda folder: put_in_project(
            folder, body.kind, self.name, body.block, self.title or self.name, body.expected_revision))

    @action.post(action_name="drop")
    async def drop_action(self, body: TagDropSpec) -> ApiResponse:
        """`POST /tag/<id>/drop` — `flow tag drop` for this tag in a project. Refused as ``put`` is."""
        from flow_sdk.lw.collection import drop_in_project

        return await self._write_statements(
            body.project_id, lambda folder: drop_in_project(folder, self.name, body.expected_revision))

    async def _write_statements(self, project_id: str, write: "Callable[[Path], ProjectWrite]") -> ApiResponse:
        """Run ``write`` on the project's folder, index the doc it wrote, and answer."""
        from flow_sdk.assets.document import DocumentConflict
        from flow_sdk.builtin.remote_worker_session import project_folder
        from flow_sdk.fs_store.reindex import reindex_paths

        folder = await project_folder(project_id)
        if folder is None:
            return ApiFailResponse(message=f"Project {project_id} has no folder on this computer", status_code=404)
        try:
            done = await asyncio.to_thread(write, Path(folder))
        except DocumentConflict as exc:
            return ApiFailResponse(message=str(exc), status_code=409,
                                   data={"code": "stale_document", "path": str(exc.path), "current_revision": exc.current_revision})
        if done.problems:
            problems = [str(problem) for problem in done.problems]
            return ApiFailResponse(message="\n".join(problems), status_code=400, data={"problems": problems})
        indexed = await reindex_paths([str(done.doc)])
        warnings = [{"error_code": "not_indexed", "message": f"{path} is written but not indexed"} for path in indexed.skipped]
        revision = await asyncio.to_thread(_find_answered_revision, done.doc, done.written)
        removed = [exception for _statement, exception in done.removed]
        result = TagWriteResultSpec(path=str(done.doc), revision=revision, removed_exceptions=removed)
        return ApiSuccessResponse(data=result, warnings=warnings or None)

    @classmethod
    def _row_id_policy(cls, data: dict) -> str:
        """Name-derived uuid5 — the same name always mints the same id.

        A caller-supplied id never overrides the natural key. Hub/materialized
        copies converge on the same deterministic id; a nameless construction
        falls back to uuid4 (and is rejected later by field validation).
        """
        from flow_sdk.api.api_types.identifier import mint_uuid

        name = data.get("name") or ""
        if name:
            return mint_uuid(f"tag:{normalize_tag(name)}", namespace=uuid.NAMESPACE_DNS)
        return mint_uuid()


# The shipped system vocabulary — (name, title, description) tuples, seeded as
# ordinary Tag entities at boot (the catalog IS the entities; there is no
# separate registry). Idempotent by construction: ids are uuid5(name), so
# re-seeding upserts in place and never touches user tags. Intermediate
# nodes (e.g. ``flow.step``) are derived by ``grammar.tag_tree`` — only
# roots and real leaves are blessed here. Dynamic vocabularies (``gcp.*``
# provider kinds, ``app.ui.<kind>.clicked``) stay anonymous by design.
SYSTEM_TAG_SEED: tuple[tuple[str, str, str], ...] = (
    ("message.action-required", "Action required", "The message asks the recipient to take action."),
    ("message.information", "Information", "Informational message requiring no action."),
    ("message.receipt", "Receipt", "A receipt or confirmation of a completed transaction."),
    # ── event families ──
    ("entity", "Entity events", "Local entity lifecycle events (data ops)"),
    ("entity.created", "Entity created", "An entity row was created"),
    ("entity.updated", "Entity updated", "An entity row was updated"),
    ("entity.deleted", "Entity deleted", "An entity row was deleted"),
    ("hub", "Hub events", "Events originating from the hub connection"),
    ("hub.entity.created", "Hub entity created", "A hub-synced entity was created"),
    ("hub.entity.updated", "Hub entity updated", "A hub-synced entity was updated"),
    ("hub.entity.deleted", "Hub entity deleted", "A hub-synced entity was deleted"),
    ("node", "Node connection", "Cloud/compute node connection transitions"),
    ("node.connected", "Node connected", "The cloud connection came up"),
    ("node.connecting", "Node connecting", "The cloud connection is being established"),
    ("node.disconnected", "Node disconnected", "The cloud connection dropped"),
    ("agent", "Agent events", "Agentic-process lifecycle events"),
    ("agent.status", "Agent status", "An agentic process changed status"),
    ("agent.run", "Agent run", "Lifecycle of one agent run, targeted at its compute node"),
    ("agent.run.requested", "Agent run requested", "A run was asked for on a compute node"),
    ("agent.run.started", "Agent run started", "The run's process was spawned"),
    ("agent.run.failed", "Agent run failed", "The run could not be dispatched or spawned"),
    (
        "agent.launch_failed",
        "Agent launch failed",
        "A worker could not be spawned (code names why; health says whether to retry)",
    ),
    (
        "agent.no_token_source",
        "No token source",
        "Nothing can fund an agentic process's harness (code names why: budget_used = the hub budget is spent)",
    ),
    ("graph_workflow", "Graph workflow lifecycle", "Graph-workflow run boundary events"),
    ("graph_workflow.started", "Graph workflow started", "A graph-workflow run started"),
    ("graph_workflow.step.done", "Graph workflow step done", "A graph-workflow node finished"),
    ("graph_workflow.output", "Graph workflow output", "A graph workflow produced an output"),
    ("graph_workflow.waiting", "Graph workflow waiting", "A graph-workflow run is waiting (guided step)"),
    ("graph_workflow.done", "Graph workflow done", "A graph-workflow run completed"),
    ("graph_workflow.failed", "Graph workflow failed", "A graph-workflow run failed"),
    (
        "graph_workflow.run.event",
        "Graph workflow run event",
        "One beat of a run's internal stream (kind: run_start | event | run_end)",
    ),
    (
        "graph_workflow.node.status",
        "Graph workflow node status",
        "A scheduler transition for one node (queued | merged | started | finished | failed | waiting)",
    ),
    (
        "app",
        "App events",
        "App-tier events — frontend-emitted, plus the backend lifecycle signals addressed to the app",
    ),
    (
        "app.ready",
        "App ready",
        "The backend finished starting, the first bootstrap was served, and the system content "
        "index has landed. Emitted once per boot; a subscriber that wants it only the first time "
        "ever says so with a fire_once trigger.",
    ),
    (
        "app.tab.ready",
        "UI tab ready",
        "A UI tab mounted and finished a route load — its first browser_context frame — and the "
        "system content index has landed. Emitted once per tab connection, so a reload, a new window "
        "or an app restart each emit it again: a subscriber that must run on every load subscribes "
        "here; one that wants it only the first time ever says so with a fire_once trigger.",
    ),
    ("app.ui", "UI interactions", "Clicks on tag-tagged UI elements"),
    ("app.route.loaded", "Route loaded", "A dock navigation completed"),
    ("app.page.signal", "Page signal", "A sandboxed page posted a journey signal"),
    ("app.entity.created", "Entity created (app)", "App-tier mirror of entity.created"),
    ("app.entity.updated", "Entity updated (app)", "App-tier mirror of entity.updated"),
    ("app.entity.deleted", "Entity deleted (app)", "App-tier mirror of entity.deleted"),
    ("app.journey.act.done", "Journey act done", "A journey act completed"),
    ("app.journey.act.failed", "Journey act failed", "A journey act failed"),
    ("ingest", "Ingestion events", "Data-source ingestion (ingest.<provider>.<layer>.<verb>)"),
    # ── kind ontology ──
    ("application", "Applications", "Deployable application compositions"),
    ("application.web", "Web application", "A web app (folder or checkout that serves)"),
    ("application.web.editor", "Asset editor", "A web app nested in an asset, which edits that asset"),
    ("workload", "Workloads", "Running compute shapes"),
    ("workload.service", "Service", "A long-running service"),
    ("workload.service.http", "HTTP service", "A long-running HTTP service"),
    ("workload.job", "Job", "A run-to-completion workload"),
    ("workload.function", "Function", "A function-as-a-service workload"),
    ("resource", "Resources", "Provisioned infrastructure resources"),
    ("resource.infrastructure", "Infrastructure", "General cloud infrastructure"),
    ("resource.database.postgresql", "PostgreSQL", "A PostgreSQL database"),
    ("resource.queue", "Queue", "A message queue"),
    ("resource.storage.object", "Object storage", "An object-storage bucket"),
    ("content", "Content", "Files and data artifacts"),
    ("content.file", "File", "A generic file artifact"),
    ("content.file.text", "Text file", "A text file artifact"),
    ("content.data", "Data", "A structured-data artifact"),
    ("content.web.page", "Web page", "A static web page artifact"),
    ("content.feed.item", "Feed item", "One entry ingested from a feed or API data source"),
    ("datasource", "Data sources", "External systems of record synced from (datasource.<modality>.<provider>)"),
    ("datasource.feed.rss", "RSS/Atom feed", "A syndication feed polled on a schedule"),
    ("datasource.api.hackernews", "Hacker News", "The Hacker News Firebase API"),
    ("gcp", "GCP", "Provider-minted GCP resource kinds (gcp.<service>.<resource>)"),
)

# System-owned first segments — the our-world / user-world boundary, DERIVED
# from the seed so adding a system family automatically reserves its root.
# A non-system actor may not create (or rename to) a tag under one of these.
# Policy lives here with the entity; the grammar stays policy-free and the BUS
# never checks (routing stays taxonomy-free). TS mirror:
# ts_sdk/src/entities/tag.ts RESERVED_TAG_ROOTS, pinned by the
# ``reserved_roots`` section of tests/fixtures/flow_event_contract.json.
RESERVED_ROOTS = frozenset(name.split(".", 1)[0] for name, _t, _d in SYSTEM_TAG_SEED)

# In-process seeding provenance: True only inside seed_system_tags. The
# reserved-root gate reads THIS, never a model field (fields are
# client-writable via generic CRUD).
_seeding: ContextVar[bool] = ContextVar("tag_seeding", default=False)


async def seed_system_tags() -> int:
    """Upsert the shipped vocabulary as system Tag entities. Idempotent:
    uuid5 ids make re-runs converge; only changed title/description rows are
    rewritten; user tags are never touched. Returns rows written."""
    written = 0
    token = _seeding.set(True)
    try:
        for name, title, description in SYSTEM_TAG_SEED:
            expected = Tag(name=name, title=title, description=description, system=True,
                           stream_inbox=name.startswith("message."))
            existing = await Tag.get_by_id(expected.id)
            # A newly shipped vocabulary name may already be user-authored.
            # Never replace that user's ontology with a system definition.
            if existing is not None and not existing.system:
                continue
            if existing is not None and (
                existing.title == title and existing.description == description and existing.system
                and existing.stream_inbox == expected.stream_inbox
            ):
                continue
            await expected.save(notify=False)
            written += 1
    finally:
        _seeding.reset(token)
    return written


async def resolve_tag(name: str) -> Optional[Tag]:
    """Wiki-link-style resolution: the blessed Tag for ``name``, or None.

    None is a fully supported state (anonymous tag), not an error. NEVER
    mints — callers wanting to bless a tag create the entity deliberately.
    """
    try:
        canonical = normalize_tag(name)
    except (TypeError, ValueError):
        return None
    visited = set()
    while canonical not in visited:
        visited.add(canonical)
        row = await Tag.get_by_id(Tag.allocate_id({"name": canonical}))
        if row is None or not row.alias_of:
            return row
        canonical = normalize_tag(row.alias_of)
    return None  # malformed alias cycle has no canonical successor
