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

Looking a name up (``tags/definitions.py``) never defines it, and neither does the
bus: an event storm must not become an entity storm. A person or an agent that puts
a new name on a thing does define it (``_define_attached``).

This is also THE interface to tags: ``tree``, ``usage``, ``define``, ``edit``, ``rename`` and ``remove``, each in one
ontology (``tags/ontology.py``: a project's, or the person's own). ``app/actions/tag_action.py`` serves the same
calls over HTTP and ``ts_sdk/src/entities/tag.ts`` mirrors them; both are held to
``tests/fixtures/tag_ops_contract.json``.
"""

import asyncio
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

from pydantic import ValidationError, field_validator

from flow_sdk.api.api_types.api_field import APIField
from flow_sdk.core import Entity, action
from flow_sdk.core.entity.entity_model import on_tags_attached
from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp
from flow_sdk.request_context.calling_process import calling_process
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.lw_spec import TagDropSpec, TagPutSpec, TagWriteResultSpec
from flow_sdk.schema.data_spec.tag_ops_spec import (
    TagFailureSpec,
    TagNodeSpec,
    TagRenameSpec,
    TagStatus,
    TagTreeSpec,
    TagUsageSpec,
)
from flow_sdk.schema.types import EntityType
from flow_sdk.tags import definitions as stored
from flow_sdk.tags.definitions import bare
from flow_sdk.tags.grammar import normalize_tag, split_namespace, tag_is_within
from flow_sdk.tags.ontology import OWN, TagMove, TagOntology

if TYPE_CHECKING:
    from flow_sdk.tags.carriers import TagPlace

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
    icon_key: Optional[str] = APIField(default=None, description="Icon tag of the badge shown on the tag icon")
    stream_inbox: bool = APIField(default=False, description="Shown in Stream Inbox tags management; not a classifier eligibility gate")

    @field_validator("color")
    @classmethod
    def _color(cls, value):
        import re

        if value is not None and not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ValueError("color must be #RRGGBB or null")
        return value

    @field_validator("icon_key")
    @classmethod
    def _icon_key(cls, value):
        """A name the icon system can hold: ``Rocket``, ``brands.slack``. Raises on anything else."""
        from flow_sdk.icons.registry import icon_tag  # noqa: PLC0415

        if value is not None:
            icon_tag(value)
        return value

    status: Optional[TagStatus] = APIField(
        default=None, description="Who stands behind it, like a statement's basis: proposed, stated or agreed; None = nobody said")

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
        await self._check_status()
        return await super().save(owner=owner, notify=notify)

    async def _check_status(self) -> None:
        """Only a person says a tag is ``stated``, and nobody says ``agreed`` here: that is across people."""
        if self.status not in ("stated", "agreed"):
            return
        held = await stored.rows_of("SELECT json_extract(data, '$.status') FROM entities WHERE id = :id", id=str(self.id))
        if held and held[0][0] == self.status:
            return
        if self.status == "agreed":
            raise ValueError("A tag is agreed on across people, not on one computer.")
        if calling_process():
            raise ValueError("Only a person can mark a tag stated.")

    # ── the interface: every call is made from one ontology ─────────────────
    #
    # ``project`` is a project's id (or the Project); None is the person's own ontology: their messages, and
    # everything in no project. A name is read as that ontology writes it: ``--acme--.x`` is acme's from anywhere.

    @classmethod
    async def tree(cls, *, project: Any = None) -> TagTreeSpec:
        """Every tag of the ontology, defined or in use, with how many things carry it."""
        world = await stored.ontologies()
        here = _asking(project, world)
        known, used = await stored.definitions(), await stored.uses(world)
        counts = {here.written(full): n for full, n in stored.in_ontology(used, here, world).items()}
        # Another ontology's tag used here is written with its marker, and counted here only.
        counts |= {name: n for name, n in used.get(here.project_id, {}).items() if not here.owns(here.full(name))}
        names = {*counts, *(here.written(full) for full in _defined(known, here))}
        was: dict[str, list[str]] = {}
        for old in sorted(here.written(full) for full in known.rows if here.owns(full)):
            if (now := known.canonical(old, here)) != old:
                was.setdefault(now, []).append(old)
        return TagTreeSpec(project=here.project_id, tags=[
            TagNodeSpec(name=name, count=counts.get(name, 0), was=was.get(name, []), **_shown(known.of(here.full(name)))) for name in sorted(names)])

    @classmethod
    async def usage(cls, name: str, *, project: Any = None) -> TagUsageSpec:
        """Where ``name`` and the tags under it are kept: what a rename would change."""
        name, world = normalize_tag(name), await stored.ontologies()
        full = _asking(project, world).full(name)
        kinds = [place.kind for place, _carrier in await _places(TagMove(full, full), world) if place.counted]
        return TagUsageSpec(name=name, count=len(kinds), places={kind: kinds.count(kind) for kind in sorted(set(kinds))})

    @classmethod
    async def define(cls, name: str, *, project: Any = None, **fields: Any) -> "Tag":
        """The definition of ``name``, made when there is none. An existing one is returned as it is."""
        full = _asking(project, await stored.ontologies()).full(normalize_tag(name))
        return await _define(full, await stored.definitions(), _checked(fields))

    async def edit(self, **fields: Any) -> "Tag":
        """Change this definition: its title, description, color, icon or status. The name changes by ``rename``."""
        _changeable({"system": self.system, "status": self.status})
        return await _put(self.name, **_checked(fields))

    @classmethod
    async def rename(cls, name: str, new: Optional[str] = None, *, project: Any = None) -> Optional[TagRenameSpec]:
        """``name`` and every tag under it become ``new``, everywhere this ontology's tag is kept.

        Everything is checked before the first write. The rows change together, then the files one by one; the old
        name stays as a pointer to the new one. A file that could not be changed is in ``failed``, and the same
        call again finishes it.

        With no ``new`` this is ``Entity.rename``: a tab's label, which is not the tag's name. Nothing changes."""
        if new is None:
            return None
        world = await stored.ontologies()
        here = _asking(project, world)
        move, known, used = TagMove.of(name, new, here), await stored.definitions(), await stored.uses(world)
        owner = _owner(move.old, world)
        finishing = _check_move(move, owner, known, {*stored.in_ontology(used, owner, world), *_defined(known, owner)})
        places = await _places(move, world)
        if locked := next((place.locked for place, _carrier in places if place.locked), ""):
            raise ValueError(locked)

        from flow_sdk.db import get_db_driver  # noqa: PLC0415
        from flow_sdk.tags.carriers import reindex  # noqa: PLC0415

        async with get_db_driver().write_transaction():
            if not finishing:
                await _move_definitions(move, owner, known, used)
            for place, carrier in places:
                if not place.path:
                    await carrier.rewrite(place, move)
        failed = []
        for place, carrier in places:
            if place.path:
                try:
                    await carrier.rewrite(place, move)
                except (OSError, ValueError) as exc:
                    failed.append(TagFailureSpec(path=place.path, reason=getattr(exc, "strerror", None) or str(exc)))
        lost = {failure.path for failure in failed}
        done = [place for place, _carrier in places if place.path not in lost]
        await reindex(done)
        return TagRenameSpec(name=here.written(move.new), was=here.written(move.old),
                             changed=sum(place.counted for place in done), failed=failed)

    @classmethod
    async def remove(cls, name: str, *, project: Any = None, detach: bool = False) -> None:
        """Remove the definition; what carries the tag keeps it. ``detach`` also takes it off every message and
        turns off the automations it starts."""
        world = await stored.ontologies()
        full = _asking(project, world).full(normalize_tag(name))
        _check_root(full)
        row = (await stored.definitions()).of(full)
        if row is None:
            raise ValueError(f"{name} is not defined.")
        _changeable(row)
        if row["name"] != full and _shared(row, _owner(full, world), await stored.uses(world)):
            raise ValueError(f"{name} is defined for other projects too, so it cannot be removed here.")

        from flow_sdk.db import get_db_driver  # noqa: PLC0415

        async with get_db_driver().write_transaction():
            if detach:
                from flow_sdk.stream_inbox.tag_carriers import detach as take_off  # noqa: PLC0415

                await take_off(full)
            await (await cls.get_by_id(row["id"])).delete()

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
        return stored.tag_id(name) if name else mint_uuid()


#: What ``define`` and ``edit`` take.
_FIELDS = ("title", "description", "color", "icon_key", "status", "stream_inbox")


def _checked(fields: dict[str, Any]) -> dict[str, Any]:
    if unknown := sorted(set(fields) - set(_FIELDS)):
        raise ValueError(f"A tag has no {', '.join(unknown)}.")
    try:
        valid = Tag(name="any", **fields)
    except ValidationError as exc:
        raise ValueError(exc.errors()[0]["msg"].removeprefix("Value error, ")) from exc
    return {key: getattr(valid, key) for key in fields}


def _said(row: Optional[dict[str, Any]]) -> dict[str, Any]:
    """What a stored definition says about its tag."""
    return {key: row[key] for key in _FIELDS if row.get(key) is not None} if row else {}


def _shown(row: Optional[dict[str, Any]]) -> dict[str, Any]:
    return {**_said(row), "id": row["id"], "system": bool(row.get("system"))} if row else {}


def _asking(project: Any, world: "stored.Ontologies") -> TagOntology:
    """The ontology of ``project``, which a name is written in."""
    project_id = str(getattr(project, "id", project)) if project else None
    if project_id not in world:
        raise ValueError(f"There is no project {project_id}.")
    return world[project_id]


def _owner(full: str, world: "stored.Ontologies") -> TagOntology:
    """The ontology ``full`` belongs to; one no project here has can still be named."""
    return next((at for at in world.values() if at.owns(full)), None) or TagOntology(split_namespace(full)[0])


def _defined(known: "stored.Definitions", at: TagOntology) -> set[str]:
    """The tags defined for ``at``, by full name: its own, and the shared ones it has none of its own for."""
    live = {full for full, row in known.rows.items() if not row.get("deprecated")}
    shared = {at.full(name) for name in live if not split_namespace(name)[0]}
    return {full for full in live if at.owns(full)} | (shared - set(known.rows))


async def _places(move: TagMove, world: "stored.Ontologies") -> "list[tuple[TagPlace, Any]]":
    """Every place ``move`` reaches, each with the carrier that can change it."""
    import asyncio  # noqa: PLC0415

    from flow_sdk.stream_inbox.tag_carriers import AutomationTags, ClassifierTags, MessageTags  # noqa: PLC0415
    from flow_sdk.tags.carriers import CodeNotes, DocText, ItemTags  # noqa: PLC0415

    async def found(*carriers: Any) -> list:
        return [(place, carrier) for carrier in carriers for place in await carrier.find(move, world)]

    # The reads of the database share one session, so they run in turn; the source code is read beside them.
    rows, notes = await asyncio.gather(
        found(MessageTags(), AutomationTags(), ItemTags(), DocText(), ClassifierTags()), found(CodeNotes()))
    return rows + notes


def _changeable(row: dict[str, Any]) -> None:
    if row.get("system"):
        raise ValueError("Flowpad's own tags cannot be changed.")
    if row.get("status") == "agreed":
        raise ValueError("An agreed tag changes together with everyone who uses it, not here.")


def _check_root(full: str) -> None:
    root = split_namespace(full)[1].split(".", 1)[0]
    if root in RESERVED_ROOTS:
        raise ValueError(f'"{root}" is Flowpad\'s own. Choose a name outside it.')


def _check_move(move: TagMove, owner: TagOntology, known: "stored.Definitions", exists: set[str]) -> bool:
    """Refuses a move that must not happen. True = it happened before, and a file was left behind: finish it."""
    if move.new == move.old:
        raise ValueError("Choose a different name.")
    if tag_is_within(move.new, move.old):
        raise ValueError("A tag cannot move under itself. To add a tag under it, add a new one.")
    if not owner.owns(move.new):
        raise ValueError("A tag stays in its own project.")
    _check_root(move.old)
    _check_root(move.new)
    _changeable(known.of(move.old) or {})
    if (known.rows.get(move.old) or {}).get("alias_of") == move.new:
        return True
    if taken := sorted(full for full in exists if tag_is_within(full, move.new)):
        raise ValueError(f"{owner.written(taken[0])} already exists. A rename never merges two tags.")
    return False


def _status_from_caller() -> TagStatus:
    return "proposed" if calling_process() else "stated"


async def _put(full: str, **fields: Any) -> Tag:
    """``fields`` on the definition of ``full``, made when there is none."""
    tag = await Tag.get_by_id(stored.tag_id(full)) or Tag(name=full)
    for key, value in fields.items():
        setattr(tag, key, value)
    return await tag.save()


async def _define(full: str, known: "stored.Definitions", fields: dict[str, Any]) -> Tag:
    """The definition of exactly ``full``. A project's own one starts as the shared one it was read from."""
    row, shared = known.own(full), known.rows.get(bare(full))
    if row is None and shared and shared.get("system"):
        row = shared
    if row is not None:
        return await Tag.get_by_id(row["id"])
    _check_root(full)
    start = _said(shared) if full not in known.rows else {}
    return await _put(full, **{"status": _status_from_caller(), **start, **fields, "alias_of": None, "deprecated": False})


def _shared(row: dict[str, Any], owner: TagOntology, used: dict) -> bool:
    """Whether ``row``, a definition with no namespace, is someone else's too: a message tag, or a name another
    project, or a thing in none, writes."""
    return bool(row.get("stream_inbox")) or any(
        row["name"] in names for project_id, names in used.items() if project_id != owner.project_id)


async def _move_definitions(move: TagMove, owner: TagOntology, known: "stored.Definitions", used: dict) -> None:
    """The definitions ``move`` reaches, under their new names; each old name points at its new one."""
    for full in sorted({move.old, *(full for full in _defined(known, owner) if tag_is_within(full, move.old))}):
        row = known.of(full)
        status = row.get("status") if row else _status_from_caller()
        if status == "stated" and calling_process():
            status = "proposed"  # an agent's new name is an offer, whoever approved the old one
        await _put(move.full(full), **{**_said(row), "status": status, "alias_of": None, "deprecated": False})
        await _put(full, alias_of=move.full(full), deprecated=True)
        if row and row["name"] != full and not _shared(row, owner, used):
            await _put(row["name"], deprecated=True)  # nobody else's: it would stay in every list, used by nothing


@on_tags_attached
async def _define_attached(item: Entity, names: list[str]) -> None:
    """A tag is defined where it is first used. Flowpad's own names are left as they are."""
    known, world = await stored.definitions(), await stored.ontologies()
    here = world.get(stored.home_of(item), OWN)
    for full in map(here.full, names):
        if known.of(full) is None and bare(full).split(".", 1)[0] not in RESERVED_ROOTS:
            await _define(full, known, {})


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
    ("application.web.viewer", "Value viewer", "A web app that shows a value of a kind inside another view"),
    ("application.web.conversation", "Conversation app", "A web app a conversation is shown through"),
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
    from flow_sdk.db import get_db_driver  # noqa: PLC0415

    written = 0
    token = _seeding.set(True)
    try:
        shipped = [
            Tag(name=name, title=title, description=description, system=True, stream_inbox=name.startswith("message."))
            for name, title, description in SYSTEM_TAG_SEED
        ]
        same_ids = QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["id", [tag.id for tag in shipped]]))
        existing_by_id = {tag.id: tag for tag in await Tag.get_all(same_ids) or []}
        to_write: list[Tag] = []
        for expected in shipped:
            existing = existing_by_id.get(expected.id)
            # A newly shipped vocabulary name may already be user-authored.
            # Never replace that user's ontology with a system definition.
            if existing is not None and not existing.system:
                continue
            if existing is not None and (
                existing.title == expected.title
                and existing.description == expected.description
                and existing.system
                and existing.stream_inbox == expected.stream_inbox
            ):
                continue
            to_write.append(expected)
        if to_write:
            async with get_db_driver().write_transaction():
                for tag in to_write:
                    await tag.save(notify=False)
                    written += 1
    finally:
        _seeding.reset(token)
    return written
