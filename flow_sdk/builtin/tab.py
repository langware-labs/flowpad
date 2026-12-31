"""Tab entity — a DB-only placement record for one content-panel tab.

A "tab" is no longer piggy-backed onto whatever entity it shows (the old
base-Entity ``tabbed`` flag). It is a first-class row keyed by a **hash of the
DockPointer it opens** (docs/tab-management.md). Every ``openDock`` get-or-creates
a visible Tab; closing flips ``visible=false`` (soft — rides the non-null wire
rule); the strip is one live query of ``visible=true`` Tabs.

Identity is deterministic (uuid5 via ``mint_uuid``) over the canonical pointer
string. Canonicalization — *which* pointers collapse to one tab — is the single
knob, and it lives in exactly one place: the frontend ``DockPointer.tabHash``.
The backend treats that string as an opaque natural key, so there is no
cross-language canonicalizer to keep in agreement. ``target_type``/``target_id``
are denormalized off the pointer by the caller for fast reverse lookup (e.g.
close-on-target-delete); they are never an independent source of truth.

Like ``File``, this type is DB-only: no asset_ref, no FSRecord, never walked and
never orphan-swept. It is a SQLite row, so it survives a normal restart; only an
explicit rebuild-from-disk drops it (``tab_order`` is ``Persist.FALSE`` and is
expected to reset on such a rebuild anyway).
"""

from __future__ import annotations

import asyncio
import contextlib
import json as _json
import logging
import uuid
from typing import Any, Callable, ClassVar, FrozenSet, Literal

from pydantic import field_validator

from flow_sdk import toplog
from flow_sdk.actions.action_registry import action as _action_registry
from flow_sdk.api.api_types.api_field import APIField, EntityField, NoDBAPIField, Persist
from flow_sdk.api.api_types.identifier import is_valid_uuid, mint_uuid, parse_named_id
from flow_sdk.api.api_types.vfs_path import VFSPath
from flow_sdk.builtin.tab_order import (
    compute_insert_new,
    compute_reorder,
    filter_for_project,
)
from flow_sdk.core import Entity
from flow_sdk.core.dock_address import VIEW_META, PageId, ViewType, parse_view_type
from flow_sdk.core.entity.projected_fields import ProjectedFields
from flow_sdk.fs_store.type_id import is_named_id
from flow_sdk.request_context.navigation_cause import caused_by, current_cause, read_as
from flow_sdk.schema.data_spec.navigation_cause_spec import NavigationCause, TabEvent
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.schema.types import EntityType
from flow_sdk.values import title_of

logger = logging.getLogger(__name__)

# Sentinel for ``ensure_tab(project_id=...)``: distinguishes "caller didn't pass
# a project hint" (keep the existing value on reopen) from an EXPLICIT ``None``
# (the target is now projectless → clear the stale snapshot). A plain ``None``
# default could only mean the former, which is why a re-derived projectless tab
# never cleared.
_UNSET: object = object()


def _pointer_to_hash(pointer: str) -> str:
    """Extract the canonical identity string from either format:
    - new: JSON {"viewType": ..., "pointer": ..., ["tabHash": ...]}
    - old: legacy "viewType|sub" string (backward compat during migration)

    A scope-keyed dock (assets/explorer) normalizes its sub-pointer to '' and
    carries its real identity in the frontend-computed ``tabHash`` field
    ("assets|project:<id>") — without honoring it here, EVERY scope of such a
    view derives the SAME uuid5 and each scope switch steals the one row. Prefer
    ``tabHash`` when present; pointers without it hash exactly as before, so all
    existing ids stay stable.
    """
    if pointer.startswith("{"):
        try:
            data = _json.loads(pointer)
            tab_hash = data.get("tabHash")
            if tab_hash:
                return str(tab_hash)
            vt = data.get("viewType", "")
            sub = data.get("pointer", "")
            return f"{vt}|{sub}"
        except (ValueError, TypeError):
            return pointer
    return pointer


def _is_page_id(segment: str) -> bool:
    """Is this hash segment a `PageId` (i.e. a page prefix, not a viewType)?"""
    try:
        PageId(segment)
    except ValueError:
        return False
    return True


def _pointer_target(pointer: str | None, *, fold: bool = True) -> tuple[str, str]:
    """The (viewType, inner pointer) a stored pointer addresses — what it SHOWS, as
    opposed to ``_pointer_to_hash``, which answers which tab it IS.

    The two diverge only for rows whose identity is deliberately coarser than their
    target: a scope-keyed Assets tab, and the vibe workspace's active display. That
    gap is exactly what makes "did this row re-point?" a question worth asking, and
    answering it structurally keeps the backend from having to recognise particular
    identity namespaces by name.
    """
    if not pointer:
        return ("", "")
    if pointer.startswith("{"):
        try:
            data = _json.loads(pointer)
        except (ValueError, TypeError):
            return (pointer, "")
        vt, sub = str(data.get("viewType") or ""), str(data.get("pointer") or "")
    else:
        vt, _, sub = pointer.partition("|")
    # A process shown as the Vibe host and as a shell is ONE target shown two ways
    # (the Vibe dock folds onto the shell identity): switching between them is not
    # a re-point, so it must not refresh the tab's label or icon. ``fold=False``
    # reads the presentation as written.
    if fold and vt == ViewType.VIBE:
        vt = ViewType.SHELL.value
    return (vt, sub)


def _pointer_view_type(pointer: str | None) -> str | None:
    """The dock viewType a stored pointer addresses.

    Derived from ``_pointer_to_hash`` — the one owner of the pointer-format
    grammar. Its canonical hash leads with the viewType (``vt|sub``, and the
    scope-keyed form too) EXCEPT on a non-desk page, where the page namespaces
    the identity and the hash is ``page|vt|sub``. Strip that prefix first, or a
    hub tab reports its view as ``hub``.

    Returns a raw string, deliberately NOT a
    :class:`~flow_sdk.core.dock_address.ViewType`: the reaper below matches
    ``display``, a view type that was REMOVED when the vibe display collapsed
    back onto the shell dock. Coercing through the live enum would map those
    legacy rows to ``None`` and silently stop reaping them. ``ViewType`` is a
    ``StrEnum``, so callers can still compare against a member directly.

    A malformed pointer yields a string no real viewType equals, so equality
    checks fail closed.
    """
    if not pointer:
        return None
    segments = _pointer_to_hash(pointer).split("|")
    # `desk` is never emitted, so a leading page segment is always non-desk.
    if len(segments) > 2 and _is_page_id(segments[0]):
        segments = segments[1:]
    return segments[0] or None


#: The viewType of the retired `/dock/display/<proc>` URL family. It is NOT a
#: member of `ViewType` — the family was collapsed back onto the shell dock —
#: but rows minted under it persist and are reaped by `list_all` below. Kept as
#: a literal here precisely because the live enum can no longer express it.
_LEGACY_DISPLAY_VIEW = "display"


# Target types that can never be workspace CHILDREN. A vibe workspace groups the
# content it opens under its process tab (``parent_tab_id``): assets/files, and a
# plain terminal — a shell opened from inside the workspace is content in its
# display, the same as a file. What is never a child is a workspace ANCHOR: the
# agentic process whose tab the workspace is mounted over, or a whole project.
# Adopting one of those was how nested-display / shell-under-display corruption
# arose, so they stay denied. Mirrors the FE allow-list
# (``isAdoptableChildDock``); this deny-list is the backend belt. ``ensure_tab``
# drops a forbidden hint silently (an old client may still send it) and
# null-heals legacy corrupt rows on touch.
_PARENT_FORBIDDEN_TARGET_TYPES = frozenset(
    {
        EntityType.AGENTIC_PROCESS.value,
        EntityType.PROJECT.value,
    }
)


def _pointer_is_adoptable_child(pointer: str | None) -> bool:
    """Only workspace CONTENT may be a workspace CHILD — the pointer-shape
    mirror of the FE allow-list (``isAdoptableChildDock``): an assets
    ``editor/...`` pointer (typeid- or vfs-addressed), plain or project-rebased
    (``<project-id>/editor/...``), a raw ``editor`` file pointer, or a PLAIN
    shell (a terminal). Workspace anchors are never children.

    **A plain SCREEN is also adoptable** (``events``, ``preferences``,
    ``capabilities``, …): ``flow show view`` presents one into the session that
    asked for it, and the frontend keeps the narrower test for a dock the USER
    navigated to (``isAdoptableChildDock``'s ``shown`` flag — a distinction this
    belt cannot see, since only a ``parent_tab_id`` hint reaches it).

    The four view types above keep their bespoke rules rather than falling into
    that clause, and ``assets`` is the reason: it is SCOPE-KEYED, so every
    sub-pointer of a scope folds into ONE tab. Blanket-adopting an
    ``assets/list/...`` pointer would drag the user's existing Assets tab for
    that scope into the workspace instead of minting a new child.

    Complements ``_PARENT_FORBIDDEN_TARGET_TYPES``, which keys on the declared
    ``target_type`` — NULL for list surfaces, so only a pointer-shape check can
    catch a stale parent edge on e.g. a project-assets tab (RCA 2026-07-16).
    Parses the RAW inner pointer itself: ``_pointer_to_hash`` deliberately
    collapses it to the scope-keyed ``tabHash`` form (``project:<id>``)."""
    if not pointer:
        return False
    if pointer.startswith("{"):
        try:
            data = _json.loads(pointer)
        except (ValueError, TypeError):
            return False
        vt = str(data.get("viewType") or "")
        sub = str(data.get("pointer") or "")
        workspace_content = data.get("workspaceContent") is True
    else:
        vt, _, sub = pointer.partition("|")
        workspace_content = False
    if vt == "editor":
        # The generic source viewer is a first-class content surface too. Empty
        # pointers are the editor landing shell, not an addressable child.
        return bool(sub.strip())
    if vt == "assets":
        # Scope-keyed Assets tabs deliberately fold their sub-pointer to ''.
        # DockPointer preserves this one URL-owned bit so an editor/wiki opened
        # inside Vibe remains a child without changing one-tab-per-scope identity.
        return workspace_content or sub.startswith("editor/")
    if vt == "project":
        # Project-rebased asset dock: ``<project-id>/<assetSubPointer>``.
        _, _, asset_sub = sub.partition("/")
        # The vibe workspace HOST is spelled in the URL as
        # ``<project-id>/process/<typeid>/display/<tail>`` but is carried to us in
        # the client's URL options, never inside the stored pointer — that is what
        # keeps tab identity (and this very check) unchanged. If one ever reaches
        # here the client failed to lift it, and the row would be refused as a
        # child SILENTLY: no error, the document just stops being part of its
        # workspace on the next list read. Name it instead of swallowing it.
        if asset_sub.startswith("process/"):
            logger.error(
                "Tab pointer carries a workspace host; the client should keep it in URL options: %s",
                pointer,
            )
        # The Deployments page is the one project PAGE that stays beside a chat.
        return asset_sub.startswith("editor/") or asset_sub == "project-deployments"
    if vt == "shell":
        # A PLAIN terminal is workspace content. The process's own dock is the
        # workspace ANCHOR — same viewType, ``agentic_process-<id>`` pointer —
        # and adopting it would nest a workspace inside itself. ``new_terminal``
        # is the launcher landing, never a materialized session.
        s = sub.strip()
        return bool(s) and s != "new_terminal" and not s.startswith("agentic_process-")
    if _view_hosts_tabs(vt):
        # A HOST tab is never a child: nesting is one level deep.
        return False
    # Any other ADDRESSABLE screen. Unknown/retired view types are refused, so a
    # malformed pointer still fails closed.
    meta = VIEW_META.get(parse_view_type(vt))  # type: ignore[arg-type]
    return bool(meta and meta.addressable)


# HOST tabs: views that draw their own nested strip of child tabs, one level
# deep. Each maps to the rule for which pointers it accepts as children. The
# frontend twin is ``ui/src/navigation/tab-hosts.ts``; both are pinned by
# ``tests/fixtures/tab_host_children.json``. Vibe is the first host, and its rule
# is the workspace-content rule the vibe workspace always used.
_HOST_CHILD_RULES: dict[str, Callable[[str | None], bool]] = {
    ViewType.VIBE.value: _pointer_is_adoptable_child,
}


def _view_hosts_tabs(view_type: str) -> bool:
    return view_type in _HOST_CHILD_RULES


def _pointer_is_host(pointer: str | None) -> bool:
    """Is this stored pointer shown as a HOST tab? Read UNFOLDED: a Vibe host
    folds onto its shell identity, so the folded view type would always say shell."""
    return _view_hosts_tabs(_pointer_target(pointer, fold=False)[0])


def tab_id_for(pointer: str) -> str:
    """Deterministic Tab id (uuid5) for a canonical pointer string.

    The ``tab:`` scheme prefix keeps the Tab keyspace disjoint from every other
    ``mint_uuid`` caller that uses ``NAMESPACE_URL``. The pointer can be in either
    new JSON format or legacy "viewType|sub" format — UUID5 is keyed on the
    canonical hash extracted from it, so it remains stable across migration.
    """
    hash_str = _pointer_to_hash(pointer)
    return mint_uuid(key=f"tab:{hash_str}", namespace=uuid.NAMESPACE_URL)


VIBE_AUTO, VIBE_ON, VIBE_OFF = "auto", "on", "off"


class WorkspaceTransition(DataSpec):
    mode: Literal["standard", "advanced", "vibe"]
    intent: Literal["switch", "auto"]
    expected_revision: int


class Tab(ProjectedFields, Entity):
    type: str = APIField(default=EntityType.TAB.value)

    # Canonical serialized DockPointer (frontend ``DockPointer.tabHash``). The
    # natural key — Tab.id == uuid5("tab:"+pointer). Opaque to the backend.
    pointer: str = APIField(default="")
    # Denormalized target identity, derived from the pointer by the caller for
    # fast reverse lookup. Null for target-less surfaces (settings/search/diff).
    target_type: str | None = APIField(default=None)
    target_id: str | None = APIField(default=None)
    # Derived: the client computes them from the pointer (it owns the pointer
    # grammar), and only ``ensure_tab_created`` writes them onto a row.
    derived_fields: ClassVar[FrozenSet[str]] = frozenset({"target_type", "target_id"})
    derived_writer: ClassVar[str] = "ensure_tab_created"

    # Advisory grouping edge to the opener tab (the vibe display tab is the first
    # consumer). Never affects ordering/close/recency; children stay ordinary
    # global tabs. Nulled only on hard reap (see ``_clear_parent_refs``) — a
    # soft-closed parent leaves it dangling-but-inert, and the deterministic
    # uuid5 id regroups children when the parent's pointer reopens.
    parent_tab_id: str | None = APIField(default=None)
    # Set on a child hidden BECAUSE its host closed (the close cascade), cleared
    # when a tab is closed on its own. Reopening the host brings back exactly the
    # children that went with it — never one the user closed individually.
    closed_with_parent: bool = APIField(default=False)
    # A session tab's Vibe mode (``docs/modes/vibe_mode.md``): ``on`` — it is a Vibe tab;
    # ``off`` — the user left Vibe, what it opens is a tab beside it; ``auto`` — a plain tab
    # that becomes Vibe by itself on its first child (``show_placement``), once. Written only
    # at creation and through the session's revision-checked transition action.
    vibe_mode: str = APIField(default=VIBE_AUTO)
    workspace_revision: int = APIField(default=0)
    session_mode: str | None = NoDBAPIField(default=None)
    # The workspace copy is hidden while another top-level tab represents the same document.
    folded_into_tab_id: str | None = APIField(default=None)
    # That row was created solely by re-addressing this carried document (path ↔ id).
    # It has no independent membership to leave behind when the document returns.
    folded_into_alias: bool = APIField(default=False)

    # Display primitives the strip draws straight off the Tab, so the chip never
    # has to fetch its backing Shell/AgenticProcess (docs/tab-management.md). Both
    # are CREATE-only and static for a tab's life:
    #   ``icon_key`` — resolved provider/display kind ('shell'|'claude'|'codex'|
    #                  'copilot'), set at creation from the target's worker_type.
    #                  (Named ``icon_key`` not ``icon`` — the latter is the base
    #                  Entity's type-icon accessor.)
    #   ``worktree`` — whether the backing process runs in a git worktree (badge).
    icon_key: str | None = APIField(default=None)
    worktree: bool = APIField(default=False)

    # Strip ordering (0 = unassigned). DB-only — intentionally does not survive
    # a rebuild-from-disk (tab-management.md Part 1, decision 3).
    tab_order: int = APIField(default=0, persist=Persist.FALSE)
    # Epoch-ms of last activation, stamped server-side by the generic
    # ``activate`` action. Resolver recency seed only (resolveActive case 3) —
    # never read to highlight the active tab; the URL is active truth.
    last_active_at: int | None = APIField(default=None)

    # Visibility = tab membership. Non-null by design: a close must broadcast as
    # ``visible=false`` — the wire encoder strips nulled fields (exclude_none)
    # and the receiver merge never clears absent keys, so a null signal cannot
    # propagate cross-client. Never model close as delete or ``visible=None``.
    visible: bool = APIField(default=True)

    # Runtime-computed fields: populated at query time from the backing entity.
    # Never persisted — re-resolved on every list/close/rename action.
    status: str | None = APIField(default=None, persist=Persist.FALSE)
    is_disabled: bool = APIField(default=False, persist=Persist.FALSE)
    target_remote: bool = NoDBAPIField(default=False)
    # The CONTENT target's own project. Differs from ``project_id`` on a guest
    # tab — an asset of another project shown inside this one.
    target_project_id: str | None = NoDBAPIField(default=None)

    # Why this tab is here: what opened it, and the last ``MAX_TAB_EVENTS`` times it was reopened or moved
    # (``load_timeline.py --tab``). Stored, never sent with the tab. Only ``_place_tab``'s create and
    # ``_event_fields`` write them. ``None``: opened before this was kept.
    opened_by: NavigationCause | None = EntityField(default=None)
    tab_events: list[TabEvent] = EntityField(default_factory=list)

    # ``name`` and ``project_id`` are inherited from the base Entity. ``name`` is
    # the generic source of truth for the tab label; ``rename`` reflects it onto
    # the backing entity via the generic ``Entity.rename`` (shell/AP override to
    # also pin ``auto_rename``).
    #
    # No ``allocate_id`` override: it is only consulted by ``from_record`` (the
    # disk→DB re-index path), which a DB-only entity never takes. Identity is
    # owned by ``ensure_tab`` below, which mints ``tab_id_for(pointer)`` and
    # passes it as the explicit ``id`` — exactly the ``File`` pattern.

    @field_validator("opened_by", mode="before")
    @classmethod
    def _readable_cause(cls, raw: Any) -> NavigationCause | None:
        """A record another version wrote must never keep a tab from loading."""
        return read_as(NavigationCause, raw)

    @field_validator("tab_events", mode="before")
    @classmethod
    def _readable_events(cls, raw: Any) -> list[TabEvent]:
        return [event for item in raw or [] if (event := read_as(TabEvent, item))]

    async def close(self, *, stop_target: bool = False) -> None:
        """Hide this group. An explicit target deletion stops only its own runtime."""
        async with Tab._db.write_transaction():
            await _hide_group(await _closing_tabs([self.id]))
        self.visible = False
        if stop_target:
            await self._dispatch_teardown()

    async def _soft_hide(self) -> None:
        """Membership-only change during a workspace move."""
        self.visible = False
        await self.save()

    async def _dispatch_teardown(self, generation: str | None = None) -> None:
        target = await self._target_entity()
        teardown = getattr(target, "teardown_for_tab", None)
        if callable(teardown):
            # Check again at dispatch. A process may have restarted after confirmation.
            if generation is not None and await _runtime_generation(self, target) != generation:
                logger.warning("Skipped stop for replaced runtime on tab %s", self.id)
                return
            await teardown()

    @classmethod
    def preserved_fields_on_save(cls, current_data: dict) -> tuple[str, ...]:
        from flow_sdk.schema.types import EntityType

        # An unreadable record (another version's) is dropped, not kept: it would fail the save.
        kept = ("opened_by",) if read_as(NavigationCause, current_data.get("opened_by")) else ()
        if (events := current_data.get("tab_events")) and all(read_as(TabEvent, e) for e in events):
            kept += ("tab_events",)
        if current_data.get("target_type") == EntityType.AGENTIC_PROCESS:
            return (*kept, "name", "pointer", "workspace_revision", "vibe_mode")
        return kept

    async def reconcile_target_name(self, target=None) -> None:
        """Process tab names project durable naming state, even on reopen."""
        if target is None:
            target = await self._target_entity()
        reconcile = getattr(target, "reconcile_name", None)
        if callable(reconcile):
            current = await reconcile()
            if current is not None and current.name and self.name != current.name:
                self.name = current.name
                if self.exist_in_db:
                    await self.save()

    async def set_label(self, name: str) -> None:
        """Set an ordinary label; worker labels always project their target."""
        target = await self._target_entity()
        if callable(getattr(target, "reconcile_name", None)):
            await self.reconcile_target_name(target)
            return
        if name and self.name != name:
            self.name = name
            await self.save()

    async def rename(self, name: str) -> None:
        """A process target owns the transaction that names it and its tabs."""
        target = await self._target_entity()
        if callable(getattr(target, "reconcile_name", None)):
            await target.rename(name)
            self.name = target.name
            return
        self.name = name
        await self.save()
        if target is not None:
            await target.rename(name)

    async def _target_entity(self):
        return await _load_target_entity(self.target_type, self.target_id)


async def _visible_tabs_sorted_with_targets() -> "tuple[list[Tab], dict[tuple[str, str], object]]":
    """``_visible_tabs_sorted`` plus the batched SHELL/AGENTIC_PROCESS target map
    it already loaded to reap. The hot read paths (``_build_tab_list`` /
    ``list_all``) thread that map into ``_populate_tab_statuses`` so the status
    fill reuses it instead of re-running the same ``id IN (…)`` loads — one set
    of target queries per request, not two."""
    tabs = await Tab.get_all({"visible": True})
    target_map, verified_types = await _load_status_targets(tabs)
    tabs = await _reap_orphans(tabs, target_map, verified_types)
    tabs.sort(key=lambda t: (getattr(t, "tab_order", 0) or 0, t.id))
    return tabs, target_map


async def _visible_tabs_sorted() -> list[Tab]:
    """Every visible Tab in canonical GLOBAL order (``tab_order`` asc, ``id`` as
    the deterministic tiebreak so legacy ``tab_order==0`` rows never reshuffle)."""
    tabs, _ = await _visible_tabs_sorted_with_targets()
    return tabs


async def _project_exists(project_id: str | None) -> bool:
    if not project_id:
        return True
    # NO shape gate. A ``project_id`` that is not UUID-shaped cannot ever name a
    # Project: every Project id is allocated as a uuid (``allocate_id``), and even
    # a path-recovered one is an "opaque uuid4" (``Project.recover_by_path``). The
    # old gate exempted non-UUID ids as "legacy/test identifiers" — which made a
    # TEST id the one thing the reaper could never collect, so a UI fixture that
    # reached a real backend (``project_id="proj-123"``) pinned an undeletable
    # phantom project in the projects chip forever: unrecoverable (the recover
    # endpoint reads a ``workdir`` off shell/agentic_process dependents, and a
    # conversation tab has none) and unreachable (the chip's row routes to recover,
    # never to navigation). Absence is decided by the lookup below, for every id
    # shape alike; the ``except`` remains the only fail-open.
    try:
        from flow_sdk.builtin.project import Project  # noqa: PLC0415

        return await Project.get_by_id(str(project_id)) is not None
    except Exception:
        # Fail open: a transient project lookup problem must not hard-delete tabs.
        return True


async def delete_tabs_for_missing_project(project_id: str | None) -> int:
    """Hard-delete stale Tab rows whose owning project no longer exists.

    This is intentionally different from user-initiated tab close. Close remains
    a soft membership change and may dispatch target teardown; stale project
    cleanup removes only dangling Tab rows via ``Tab.delete()`` and never calls
    ``Tab.close()``.
    """
    if await _project_exists(project_id):
        return 0
    try:
        tabs = await Tab.get_all({"project_id": str(project_id)})
    except Exception:
        return 0
    deleted = 0
    for tab in tabs:
        try:
            await tab.delete()
        except Exception:
            continue
        deleted += 1
    if deleted:
        await broadcast_tabs_changed()
    return deleted


def _target_is_gone(tab: Tab, target_map: dict, verified_types: "set[str]") -> bool:
    """``tab`` shows a session or terminal that no longer exists. Only for a type ``_load_status_targets``
    could read (``verified_types``): a failed read hides nothing."""
    return bool(
        tab.target_id
        and tab.target_type in verified_types
        and (tab.target_type, str(tab.target_id)) not in target_map
    )


async def _load_status_targets(
    tabs: list[Tab],
) -> "tuple[dict[tuple[str, str], object], set[str]]":
    """Batch-load the SHELL and AGENTIC_PROCESS target entities referenced by
    ``tabs`` — ONE ``id IN (…)`` query per type, vs a ``get_one`` per tab.

    These are the only target types that carry a chip ``status`` and the only
    ones the orphan-target reaper validates, so a single load serves both the
    status fill (``_populate_tab_statuses``) and the missing-target reap
    (``_reap_orphans``) — killing the previous double-read of every
    agentic_process row.

    Returns ``(by_type_id, verified_types)``. ``verified_types`` lists the types
    whose query actually ran (or had nothing to load) — a type whose load raised
    is omitted so the reaper treats its tabs as "could not determine" and leaves
    them alone, exactly like the old per-tab ``except: continue`` fail-open.
    """
    from flow_sdk.db.drivers.query import (  # noqa: PLC0415
        ExpressionNode,
        QueryFilter,
        QueryOp,
    )
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    by_type_id: dict[tuple[str, str], object] = {}
    verified: set[str] = set()
    for t in _DB_BACKED_TARGET_TYPES:
        ids = sorted({str(tab.target_id) for tab in tabs if tab.target_type == t and tab.target_id})
        if not ids:
            verified.add(t)  # nothing referenced == fully known
            continue
        cls = SchemaRegistry.get_entity_cls(t)
        if cls is None:
            continue
        try:
            rows = await cls.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["id", ids])))
        except Exception:
            logger.debug("tab status-target batch load failed for %s", t, exc_info=True)
            continue
        for r in rows:
            by_type_id[(t, str(r.id))] = r
        verified.add(t)
    return by_type_id, verified


def _pointer_project_id(pointer: str | None) -> str | None:
    """The project id NAMED by a project-scoped dock pointer — pure parse, no
    existence check (``viewType:"project"`` → leading ``<project_id>/`` segment).

    The UUID check here is a PARSE guard, deliberately NOT the reap-eligibility
    rule ``_existing_project_ids`` uses — those two once agreed, and no longer do.
    This one asks "does this pointer segment name an id at all", the address
    question every URL/VFS matcher asks, which is why it goes through the
    version-agnostic ``is_valid_uuid`` (CLAUDE.md forbids tightening it).
    ``_existing_project_ids`` asks the different question "is this ref dangling",
    and answers it from the DB for every id shape.

    Consequence worth knowing: a pointer naming a NON-id (``proj-123``) parses to
    ``None`` and so escapes the pointer-orphan reap, even though its ``project_id``
    twin is now collected. Such a tab navigates to ``/dock/project/<junk>`` →
    "Project not found" forever (RCA 2026-07-08). Closing that gap means reaping
    on un-parseable pointers too, which is a separate behaviour change."""
    if not pointer:
        return None
    try:
        data = _json.loads(pointer)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("viewType") == "project":
        candidate = str(data.get("pointer") or "").split("/", 1)[0].strip()
    else:  # a dock presented in a project other than its target's own (``flow show``)
        candidate = str(data.get("presentedIn") or "").strip()
    return candidate if is_valid_uuid(candidate) else None


async def _existing_project_ids(
    tabs: list[Tab], pointer_pids: "dict[str, str | None]"
) -> "tuple[set[str], set[str], bool]":
    """Resolve which of the tabs' project ids still exist, via ONE ``id IN (…)``
    query (vs a ``get_by_id`` per distinct project).

    ``pointer_pids`` is the caller's per-tab ``_pointer_project_id`` parse
    (tab id → pointer-named project id), computed once and shared with the
    pointer-orphan reap so each pointer is parsed a single time per list call.

    Returns ``(existing_ids, candidate_ids, ok)`` where ``candidate_ids`` is the
    set of distinct non-empty ``project_id``s — EVERY shape, matching
    ``_project_exists``: a non-UUID id can never be a Project key, so it is the
    most certainly-dangling ref there is, not an exempt one — and ``existing_ids``
    is the subset of those that exist.
    The caller reaps ``candidate_ids - existing_ids`` without re-validating shape.
    ``ok`` is ``False`` if the lookup raised, so the caller fails open and reaps
    nothing.
    """
    candidates = {str(t.project_id) for t in tabs if getattr(t, "project_id", None)}
    # Also validate the project id NAMED BY a project-scoped dock pointer: a tab
    # can carry a live (target-healed) ``project_id`` while its URL still names a
    # deleted project — that fossil must be detected here to be reapable at all.
    candidates |= {pid for pid in pointer_pids.values() if pid is not None}
    existing = await _existing_projects(candidates)
    if existing is None:
        return set(), candidates, False
    return existing, candidates, True


async def _reap_orphans(
    tabs: list[Tab],
    target_map: "dict[tuple[str, str], object] | None" = None,
    verified_types: "set[str] | None" = None,
) -> list[Tab]:
    """Drop — and hard-delete the rows for — tabs orphaned by a missing project
    or a missing shell/agentic_process target. Replaces the old pair of per-row
    reapers (``_delete_tabs_for_missing_projects`` / ``…_targets``).

    Orphan detection is in-memory off two batched ``id IN (…)`` loads (projects
    and the shell/agentic_process targets — the latter shared with the status fill
    via ``target_map``), so the list READ costs O(1) queries instead of
    O(distinct-projects + live-session-tabs) ``get_one``s. Writes fire ONLY
    when something is genuinely orphaned (rare), so the steady-state read writes
    nothing.

    Fail-open preserved: a project lookup that raised reaps no project orphans;
    a target type whose batch load raised (absent from ``verified_types``) reaps
    no orphans of that type — never mass-delete on a transient read error.

    The reaped target types are exactly ``_DB_BACKED_TARGET_TYPES`` (shell +
    agentic_process): those rows are always DB-backed, so absence == orphan,
    whereas a missing ``markdown``/asset target is a valid unindexed-but-on-disk
    row (see ``_resolve_tab_projects``) and is left alone.
    """
    if not tabs:
        return tabs
    if target_map is None or verified_types is None:
        target_map, verified_types = await _load_status_targets(tabs)
    pointer_pids = {t.id: _pointer_project_id(t.pointer) for t in tabs}
    existing_projects, candidate_projects, projects_ok = await _existing_project_ids(tabs, pointer_pids)

    deleted_ids: set[str] = set()

    # Missing PROJECT: reap every tab (visible AND hidden) of each absent project
    # via the shared per-project reaper, so a deleted project leaves no dangling
    # rows behind — not just the ones currently visible. Fires only for a
    # genuinely missing project, so the steady-state read does no extra work.
    if projects_ok:
        for pid in sorted(candidate_projects - existing_projects):
            await delete_tabs_for_missing_project(pid)
            deleted_ids.update(t.id for t in tabs if str(getattr(t, "project_id", None)) == pid)

    # Dead-URL POINTER: a project-scoped tab whose dock URL names a project that
    # no longer exists. ``_resolve_tab_projects`` may still heal such a tab's
    # ``project_id`` from its TARGET — so the projects chip advertises a live
    # project — but opening the tab, or entering that project via the chip
    # (``dockForProjectEntry`` resolves the tab's stored pointer VERBATIM), can
    # only ever land on ``/dock/project/<dead>/…`` → "Project not found", forever
    # (RCA 2026-07-08). A tab addressing a dead project is removed, not healed
    # half-way. Same fail-open as the project reap above: only when the batched
    # existence lookup succeeded.
    reaped_pointer = False
    if projects_ok:
        pointer_orphans = [
            t
            for t in tabs
            if t.id not in deleted_ids and (pid := pointer_pids.get(t.id)) is not None and pid not in existing_projects
        ]
        reaped_pointer = await _delete_rows(pointer_orphans, deleted_ids)

    # Missing TARGET: a shell/agentic_process tab whose entity row is absent.
    # BOTH live-session target types (``_DB_BACKED_TARGET_TYPES``) are ALWAYS
    # DB-backed, so a missing row means the session is genuinely gone — never a
    # valid unindexed-on-disk state (unlike a markdown/asset target, which is why
    # those are NOT reaped). A ``close``d shell soft-hides its Tab via the generic
    # orphan-close, but a reload whose active URL points at that now-deleted shell
    # re-mints the row through ``ensure_tab`` (visible again); reaping shell here —
    # not just agentic_process — is what finally drops that resurrected chip.
    # Per-type gate on ``verified_types`` keeps the fail-open: a type whose batch
    # load raised is omitted, so its tabs are left alone rather than mass-deleted.
    target_orphans = [t for t in tabs if t.id not in deleted_ids and _target_is_gone(t, target_map, verified_types)]
    reaped_target = await _delete_rows(target_orphans, deleted_ids)

    # Legacy DISPLAY rows: the display surface is no longer a Tab identity —
    # a process has exactly ONE tab (its shell pointer) and vibe is a rendering
    # mode of it. Any row still carrying a display pointer predates that model,
    # so the pointer SHAPE alone condemns it (target liveness is irrelevant —
    # ``Tab.delete`` is row-only and never touches the target). Children grouped
    # under it re-anchor to the same target's shell tab (the process tab that
    # replaced it) so workspace membership survives the heal; with no shell row
    # the ``_reparent_children`` pass below nulls them instead. The cheap
    # substring pre-filter keeps the steady state (no display rows anywhere)
    # from paying a JSON parse per tab per list read.
    display_rows = [
        t
        for t in tabs
        if t.id not in deleted_ids
        and "display" in (t.pointer or "")
        and _pointer_view_type(t.pointer) == _LEGACY_DISPLAY_VIEW
    ]
    # Same-target shell siblings are live visible rows, so resolve them from the
    # already-loaded list — no extra query.
    reparent: dict[str, str | None] = {}
    for tab in display_rows:
        shell_row = next(
            (
                s
                for s in tabs
                if s.id != tab.id
                and tab.target_type
                and s.target_type == tab.target_type
                and str(s.target_id) == str(tab.target_id)
                and _pointer_view_type(s.pointer) == ViewType.SHELL
            ),
            None,
        )
        if shell_row is not None:
            reparent[tab.id] = shell_row.id
    reaped_display = await _delete_rows(display_rows, deleted_ids)
    # Retired active-display rows (``workspaceActive|<host>``): dropped, not migrated.
    reaped_retired = await _delete_rows(
        [t for t in tabs if t.id not in deleted_ids and _is_retired_active_display(t.pointer)], deleted_ids
    )

    # Every hard-deleted row's children heal in ONE pass: display children
    # re-anchor to their process's shell tab; everything else nulls (soft-close
    # leaves edges intact by design — the deterministic id regroups on reopen;
    # only a real delete is terminal). Mappings for rows whose delete failed are
    # dropped so their children keep pointing at the still-existing row.
    for pid in deleted_ids:
        reparent.setdefault(pid, None)
    reparent = {pid: nid for pid, nid in reparent.items() if pid in deleted_ids}
    healed_children = await _reparent_children(reparent)

    # Non-adoptable children: a row whose POINTER is a navigation surface
    # (assets list / project-home, explorer, …) can never be a workspace child,
    # whatever wrote the edge (the display-tab model stamped these before the
    # adoptable invariant existed). ``ensure_tab`` heals such a row on touch;
    # this sweep is the authoritative bulk heal — in-memory over the already-
    # loaded list, so rows heal on any list read without ever being opened.
    healed_nonadoptable = False
    for child in tabs:
        if child.id in deleted_ids or not child.parent_tab_id:
            continue
        if _pointer_is_adoptable_child(child.pointer):
            continue
        child.parent_tab_id = None
        try:
            await child.save()
            healed_nonadoptable = True
        except Exception:
            continue

    # Dangling parent edges: a visible child whose parent row no longer EXISTS —
    # e.g. an old client minted it under a row another reap cycle had already
    # deleted, so no reap ever saw the pair together. A soft-closed parent is
    # legitimate (regroups on reopen); only a genuinely missing row is terminal.
    # Parents outside the visible list resolve in ONE batched ``id IN`` query
    # (deduped set) — zero queries when every visible child's parent is visible,
    # and hidden-but-live parents cost one query per cycle, not one per child.
    healed_dangling = False
    loaded_ids = {t.id for t in tabs}
    unresolved = {
        t.parent_tab_id
        for t in tabs
        if t.parent_tab_id
        and t.id not in deleted_ids
        and t.parent_tab_id not in loaded_ids
        and t.parent_tab_id not in reparent  # healed above
    }
    if unresolved:
        from flow_sdk.db.drivers.query import (  # noqa: PLC0415
            ExpressionNode,
            QueryFilter,
            QueryOp,
        )

        try:
            rows = await Tab.get_all(
                QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["id", sorted(unresolved)]))
            )
            gone = unresolved - {str(r.id) for r in rows}
        except Exception:
            gone = set()  # fail-open: never null edges on a transient read error
        for child in tabs:
            if child.id in deleted_ids or child.parent_tab_id not in gone:
                continue
            child.parent_tab_id = None
            try:
                await child.save()
                healed_dangling = True
            except Exception:
                continue

    if (
        reaped_target
        or reaped_pointer
        or reaped_display
        or reaped_retired
        or healed_children
        or healed_nonadoptable
        or healed_dangling
    ):
        # Background reap (no user navigation) — ONE ping per cycle so clients
        # refetch once and the dangling chips drop live.
        await broadcast_tabs_changed()
    return [t for t in tabs if t.id not in deleted_ids]


async def _delete_rows(rows: "list[Tab]", deleted_ids: "set[str]") -> bool:
    """Fail-open hard-delete shared by every reap pass: a row whose delete
    raises is skipped (never blocks the list read), successes land in
    ``deleted_ids``. Returns whether anything was deleted."""
    reaped = False
    for tab in rows:
        try:
            await tab.delete()
        except Exception:
            continue
        deleted_ids.add(tab.id)
        reaped = True
    return reaped


async def _reparent_children(mapping: "dict[str, str | None]") -> bool:
    """Move every child of each hard-deleted parent id onto its replacement
    (``None`` = detach). Rare path (only on genuine reap); best-effort, one
    query per gone parent. Broadcast is owned by the caller (coalesced into
    ``_reap_orphans``'s single ping per cycle). Returns whether anything moved."""
    changed = False
    for pid, new_parent in mapping.items():
        try:
            children = await Tab.get_all({"parent_tab_id": pid})
        except Exception:
            continue
        for child in children:
            try:
                fields: dict[str, object] = {"parent_tab_id": new_parent}
                if new_parent is None and child.visible:
                    with caused_by(NavigationCause(actor="system", trigger="parent_deleted", source=f"tab-{pid}")):
                        fields = await _event_fields(child, "moved_out", parent_tab_id=None)
                changed |= await _patch_child(child, fields)
            except Exception:
                continue
    return changed


#: A tab that keeps going in and out of a workspace keeps its latest moves.
MAX_TAB_EVENTS = 10


async def _event_fields(tab: Tab, event: str, **fields: object) -> dict[str, object]:
    """THE writer of ``tab_events``: ``fields``, the write being made, plus what it does to ``tab`` and why
    (``current_cause``). The same cause is recorded once: three windows that answer one show are one event."""
    cause = current_cause()
    if any(e.event == event and e.cause.id == cause.id for e in tab.tab_events):
        return fields
    tab.tab_events = [*tab.tab_events, TabEvent(event=event, cause=cause)][-MAX_TAB_EVENTS:]
    await _log_tab(event, tab, cause, fields.get("parent_tab_id", tab.parent_tab_id))
    return {**fields, "tab_events": [e.model_dump(mode="json") for e in tab.tab_events]}


async def _log_tab(event: str, tab: Tab, cause: NavigationCause, parent: object) -> None:
    if not toplog.is_on("navigation"):
        return
    line = f"tab {event} {cause.label()} tab={tab.id} parent={parent or '-'} pointer={_pointer_to_hash(tab.pointer)}"

    async def log() -> None:
        toplog.log("navigation", line)

    await Tab._db.after_commit(log)


async def _patch_child(child: Tab, fields: dict[str, object]) -> bool:
    """Write and announce fields of another tab than the one being opened. Never ``save`` it: that
    takes its guard, which the opening of that tab holds while it waits for the writer held here."""
    row, patched = await Tab._db.update_existing_data_fields(child.id, child.type, fields)
    if patched:
        await Tab._db.after_commit(row.notify_updated)
    return patched


async def _persist_global_order(new_order: list[str], by_id: dict[str, Tab]) -> bool:
    """Assign ``tab_order = contiguous index`` over ``new_order``; save only rows
    whose index changed (no-op order ⇒ no write). Returns whether anything wrote.

    ``by_id`` is a snapshot taken before the status/reap pass of
    ``_visible_tabs_sorted``, so a ``close_many`` can commit ``visible=False``
    between that read and this write. Saving the snapshot row would write its
    stale ``visible=True`` back and resurrect the closed tab — so the order is
    applied to the LIVE row, and a row hidden or gone meanwhile is skipped."""
    moved: dict[str, int] = {}
    for idx, tid in enumerate(new_order):
        tab = by_id.get(tid)
        if tab is None or getattr(tab, "tab_order", 0) == idx:
            continue
        tab.tab_order = idx
        moved[tid] = idx
    # Field-scoped stamp: the earlier live-read-then-save() still lost a
    # `close_many` that committed between the read and the save (the whole
    # row went back, visible=True included). The driver reads the
    # authoritative rows INSIDE the writer transaction, skips hidden ones,
    # and json_sets only tab_order — all moved rows in one statement.
    # Callers broadcast tabs_changed.
    return bool(await Tab._db.stamp_tab_orders(moved))


# The two live-session target types: their rows are ALWAYS DB-backed, so absence
# == the session is gone (never a valid unindexed-on-disk state). They are also
# the only status-bearing tab targets, and (because absence is unambiguous) the
# exact set ``_reap_orphans`` reaps a missing target for.
_DB_BACKED_TARGET_TYPES = (EntityType.SHELL.value, EntityType.AGENTIC_PROCESS.value)


def _is_synthetic_name(name: str | None, target_type: str | None, target_id: str | None) -> bool:
    """True when ``name`` is the frontend's ``<type>-<id>`` synthetic fallback for
    this target rather than a real name — the label ``APIEntity.defaultDisplayName``
    fabricates for an entity with no name/uname/title (e.g. an un-stamped
    AgenticProcess). Backstop so a stale/legacy client can never freeze the
    synthetic into the durable ``Tab.name`` (the FE guard in ``getTabName`` is the
    primary fix; this is belt-and-suspenders). Anchored to the exact synthetic
    shape — the literal id or the ``<first4>…<last4>`` ellipsis form — so it never
    eats a legitimate user name that merely starts with the type token."""
    if not name or not target_type:
        return False
    prefix = f"{target_type}-"
    if not name.startswith(prefix):
        return False
    tail = name[len(prefix) :]
    tid = str(target_id or "")
    if not tid:
        return False
    if tail == tid:
        return True
    return len(tid) >= 8 and tail == f"{tid[:4]}…{tid[-4:]}"


async def _load_target_entity(target_type: str | None, target_id: str | None):
    """Resolve the backing entity row for a tab target (None if unresolvable)."""
    if not (target_type and target_id):
        return None
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    entity_cls = SchemaRegistry.get_entity_cls(target_type)
    if entity_cls is None:
        return None
    raw_id = str(target_id)
    if is_named_id(raw_id):
        return await entity_cls.get_by_uname(parse_named_id(raw_id))
    return await entity_cls.get_one({"id": raw_id})


async def ensure_tab(pointer: str, **options: Any) -> Tab:
    """Deterministic get-or-create for a tab — ``ensure_tab_created`` without the flag."""
    tab, _created = await ensure_tab_created(pointer, **options)
    return tab


#: Most top-level tabs the Desktop strip (tabs with no project) keeps open.
MAX_DESKTOP_TABS = 7

#: Keep process and terminal tabs visible even when opening past the desktop cap.
_CAP_PROTECTED_TARGET_TYPES = frozenset({EntityType.SHELL, EntityType.AGENTIC_PROCESS})


async def _enforce_desktop_cap(keep: Tab) -> None:
    """Keep the Desktop strip at ``MAX_DESKTOP_TABS``: close its least recently used
    tabs, never ``keep`` (the one just opened) and never a terminal/agent session."""
    if keep.project_id is not None or keep.parent_tab_id is not None:
        return
    # A plain read: ``_visible_tabs_sorted`` also reaps orphans, which would take ``keep`` itself when
    # its target has no row yet.
    visible = await Tab.get_all({"visible": True})
    desktop = [t for t in visible if t.project_id is None and t.parent_tab_id is None]
    excess = len(desktop) - MAX_DESKTOP_TABS
    if excess <= 0:
        return
    closable = [t for t in desktop if t.id != keep.id and t.target_type not in _CAP_PROTECTED_TARGET_TYPES]
    for tab in sorted(closable, key=lambda t: t.last_active_at or 0)[:excess]:
        await tab.close()


class WorkspaceClosedError(Exception):
    """The workspace a nested tab was addressed to is closed, or left Vibe."""


async def _require_open_host(parent_tab_id: str | None, pointer: str) -> None:
    host = await Tab.get_one({"id": parent_tab_id})
    origin = _pointer_to_hash(pointer).partition(_HOST_KEY_SEP)[2]
    if not host or not host.visible or not _pointer_is_host(host.pointer) or (
        origin and _pointer_target(host.pointer)[1] != origin
    ):
        raise WorkspaceClosedError


async def ensure_tab_created(
    pointer: str,
    *,
    target_type: str | None = None,
    target_id: str | None = None,
    project_id: "str | None" = _UNSET,  # type: ignore[assignment]
    name: str | None = None,
    icon_key: str | None = None,
    worktree: bool | None = None,
    after_tab_id: str | None = None,
    parent_tab_id: str | None = None,
    host_must_be_open: bool = False,
    session_mode: str | None = None,
) -> tuple[Tab, bool]:
    """Deterministic get-or-create for a tab, keyed by the canonical pointer.
    Returns the tab and whether this call minted its row (a hidden row re-shown
    is a reopen, not a create).

    On reopen (same pointer) the existing row is reused and re-shown
    (``visible=True``); the denormalized target/project/name hints are refreshed
    but identity never changes and the tab keeps its slot — unless an opener
    (``after_tab_id``) is given, which moves it right after the opener. On a
    fresh create the new tab is placed **immediately after ``after_tab_id``** (the
    opener / current active tab) in the global order, else appended last. Models
    ``ensure_file_entity``.

    What the tab shows is read here, without the writer: the target, its project, its
    name (from the provider's files) and which open tabs are dead. ``_place_tab`` then
    decides and writes under the writer. Raises ``WorkspaceClosedError`` when
    ``host_must_be_open`` and ``parent_tab_id`` no longer is an open workspace.
    """
    from flow_sdk.fs_store.fs_record import record_sync_guard  # noqa: PLC0415

    tid = tab_id_for(pointer)
    # Reopen-race guard: a just-closed tab's background teardown may still be
    # killing the shell/worker this pointer re-materializes. Wait for it so the
    # reopen can't be reaped as a target orphan mid-teardown (awaits in-flight
    # work only — a settled or absent task costs nothing).
    await _teardown_done(tid)
    if host_must_be_open:
        await _require_open_host(parent_tab_id, pointer)
    # Never adopt the FE `<type>-<id>` synthetic as a durable name (backstop to the
    # `getTabName` guard): drop it to None so the null-name backfill / fresh create
    # below leave the label empty until a real name is stamped onto the target.
    if _is_synthetic_name(name, target_type, target_id):
        name = None
    # The backend owns the chip's project (``resolve_tab_project`` — one rule
    # order shared with the frontend). The client's value is only a hint for a
    # target-less dock (a web page opened in the active project). Stamping it at
    # rest — not only on the read path — is what keeps ``_reap_orphans`` and
    # ``reconcile_tab_project``, which read the PERSISTED value, honest.
    target = await Entity.load_by_type(target_type, target_id)
    if target is not None and is_named_id(target_id):
        target_id = str(target.id)
    known = await Tab.get_one({"id": tid})
    # No hint (``None``) keeps the row in the session it is already nested in.
    parent_id = parent_tab_id if parent_tab_id is not None or known is None else known.parent_tab_id
    host_project = await _host_project(parent_id, target_type, pointer)
    owner = None if host_project else await tab_owner_project(pointer, target_type, target_id, target=target)
    is_session = known is not None and known.target_type == EntityType.AGENTIC_PROCESS
    resolved_project = await resolve_tab_project(
        _session_pointer(known, pointer, owner) if is_session else pointer,
        target_type,
        target_id,
        owner=owner,
        target_exists=target is not None,
        opened_in=None if project_id is _UNSET else project_id,
        host_project=host_project,
    )
    # No client hint and nothing resolved: keep the row's stamp (``_UNSET``) rather
    # than clearing it — only an explicit hint or a resolved answer overwrites.
    if resolved_project is not None or project_id is not _UNSET:
        project_id = resolved_project
    # A loader label is presentation, never naming evidence for a worker.
    # Initialize legacy authority before inserting a new tab with a UI hint.
    if target_type == "agentic_process":
        name = None
    # A nano-app or a value is called by its own title: its file's name says nothing of what it shows.
    if target is None and name and (path := _pointer_machine_path(*_pointer_target(pointer, fold=False))):
        name = await asyncio.to_thread(title_of, path) or name
    if known is None:
        await _visible_tabs_sorted()  # reaps, so the new tab's slot is counted among live tabs
    named = target if target is not None or known is None else await known._target_entity()
    reconcile = getattr(named, "reconcile_name", None)
    current = await reconcile() if callable(reconcile) else None
    # A row minted under the old client-side scheme carries a random uuid4 id that
    # never equals ``tab_id_for(pointer)`` (uuid5): a second visible chip for one
    # pointer. Such strays are soft-hidden, so the duplicate self-heals on next open.
    strays = {t.id for t in await Tab.get_all({"pointer": pointer}) if t.id != tid and t.visible}

    def place(*, look: bool = False):
        return _place_tab(
            pointer,
            owner=owner,
            target=target,
            target_type=target_type,
            target_id=target_id,
            project_id=project_id,
            name=name,
            target_name=current.name if current is not None else None,
            icon_key=icon_key,
            worktree=worktree,
            after_tab_id=after_tab_id,
            parent_tab_id=parent_tab_id,
            host_must_be_open=host_must_be_open,
            session_mode=session_mode,
            strays=strays,
            look=look,
        )

    with caused_by():
        placed = await place(look=True)
        while placed is None:
            await _teardown_done(tid)
            # The row's guard before the writer, the order of every save: the other way round, this and
            # a save of the same tab wait for each other.
            async with record_sync_guard(Tab.get_type(), tid), Tab._db.write_transaction():
                placed = await place()
    return placed


def _session_pointer(row: Tab, visited: str, owner: str | None) -> str:
    """The pointer a session's row keeps when its address is opened: the saved one, whose layout only
    the transition action changes. An open tab also stays in the strip it was shown in, until it is
    presented in its own project (``owner``: "Open in <project>"); a closed one reopens where it is
    opened now."""
    shown_in = _pointer_project_id(visited)
    goes_home = shown_in is not None and shown_in == owner
    if not row.pointer.startswith("{") or (row.visible and not goes_home):
        return row.pointer
    saved = _json.loads(row.pointer)
    kept = {k: v for k, v in saved.items() if k != "presentedIn"}
    if shown_in and not goes_home:
        kept["presentedIn"] = shown_in
    return row.pointer if kept == saved else _json.dumps(kept, separators=(",", ":"))


async def _place_tab(
    pointer: str,
    *,
    owner: str | None,
    target: "Entity | None",
    target_type: str | None,
    target_id: str | None,
    project_id: "str | None",
    name: str | None,
    target_name: str | None,
    icon_key: str | None,
    worktree: bool | None,
    after_tab_id: str | None,
    parent_tab_id: str | None,
    host_must_be_open: bool,
    session_mode: str | None,
    strays: set[str],
    look: bool,
) -> "tuple[Tab, bool] | None":
    """The half of ``ensure_tab_created`` that holds the writer: every other write of the app
    waits for it, so it only reads the rows it decides on, as they are now, and writes.

    ``look`` is the same without the writer: an open tab that needs no change is answered, any
    other gets ``None``. ``None`` also when a close got in between and its teardown is running:
    that needs the writer too, so it is waited for without it.
    """
    tid = tab_id_for(pointer)
    # The first statement takes the writer: only what is checked after it still holds at the commit.
    existing = await Tab.get_one({"id": tid})
    if tid in _PENDING_TEARDOWNS:
        return None
    if look and (existing is None or not existing.visible or strays or after_tab_id or "editor/" in pointer):
        return None
    if host_must_be_open:
        await _require_open_host(parent_tab_id, pointer)
    for stray_id in strays:
        await Tab._db.update_existing_data_fields(stray_id, Tab.get_type(), {"visible": False})
    resolved_project = None if project_id is _UNSET else project_id
    session = await _load_target_entity(target_type, target_id) if target_type == EntityType.AGENTIC_PROCESS else None
    if session is not None:
        target_name = session.name  # a rename may have come in since the name was read
    # Resolve aliases against actual membership. A carried-out row retains its old
    # host suffix in storage, but is now visible in the top-level strip.
    reopening = existing is None or not existing.visible
    if reopening or "editor/" in pointer:
        visible = await _visible_in_order()
        if reopening:
            carried = _carried_out_tab(pointer, visible)
            if carried is not None:
                return carried, False
        if "editor/" in pointer:
            parent = existing.parent_tab_id if existing and existing.visible else parent_tab_id or None
            slot = await _fold_document_tabs(pointer, target, visible, parent, resolved_project)
            if reopening:
                after_tab_id = after_tab_id or slot
    if existing is not None:
        dirty = False
        # A row whose IDENTITY is stable while its TARGET moves — the vibe
        # workspace's active display, and the scope-keyed Assets variant. Record
        # whether the target actually changed; the label refresh below needs it,
        # and after this assignment the fact is no longer readable.
        repointed_target = _pointer_target(existing.pointer) != _pointer_target(pointer)
        # A session address is a visit, including stale history entries. Only the
        # transition action changes the saved layout or moves the session's children.
        if existing.target_type == EntityType.AGENTIC_PROCESS:
            pointer = _session_pointer(existing, pointer, owner)
            if pointer != existing.pointer:
                if look:
                    return None
                # A save keeps the stored pointer (``preserved_fields_on_save``).
                await Tab._db.update_existing_data_fields(tid, Tab.get_type(), {"pointer": pointer})
                existing.pointer = pointer
            target_type, target_id = existing.target_type, existing.target_id
            if existing.visible:
                after_tab_id = None
        if existing.pointer != pointer and _pointer_to_hash(existing.pointer) == _pointer_to_hash(pointer):
            existing.pointer = pointer
            dirty = True
        # Heal legacy "viewType|sub" pointers on access — migrate to JSON format
        if existing.pointer and not existing.pointer.startswith("{"):
            parts = existing.pointer.split("|", 1)
            vt = parts[0] if parts else ""
            sub = parts[1] if len(parts) > 1 else ""
            existing.pointer = _json.dumps({"viewType": vt, "pointer": sub})
            dirty = True
        reopened = not existing.visible
        was_child_of = existing.parent_tab_id
        # A closed row reopened for DIFFERENT content (Project home landing on the
        # scoped-Assets pointer a closed credential tab used) is a new tab in an old
        # slot: it must not come back carrying the closed content's target and label.
        reused_for_other_content = reopened and (existing.target_type != target_type or existing.target_id != target_id)
        if reopened:
            existing.visible = True
            existing.closed_with_parent = False
            existing.folded_into_tab_id = None
            existing.folded_into_alias = False
            dirty = True
        for attr, val in (
            ("target_type", target_type),
            ("target_id", target_id),
        ):
            if (val is not None or reused_for_other_content) and getattr(existing, attr) != val:
                existing._write_derived(**{attr: val})
                dirty = True
        # ``project_id`` is re-derived from the target on every (re)open, so an
        # EXPLICIT value — including ``None`` when the target is now projectless —
        # must overwrite the stale snapshot. Only ``_UNSET`` (no hint passed)
        # preserves it. Without the null-clearing case the tab kept its old
        # project color forever.
        if project_id is not _UNSET and existing.project_id != project_id:
            existing.project_id = project_id
            dirty = True
        # Backfill display primitives ONLY when the row has none — a null name
        # was never a user rename, and a null icon_key/worktree predates the
        # field, so filling heals legacy rows on next open without clobbering a
        # user-chosen name.
        #
        # A row that RE-POINTED is the documented exception. The vibe workspace's
        # active display keeps one identity (the hosting workspace) while the agent
        # moves its target on every ``flow show``; under the backfill-only rule its
        # chip would keep the FIRST target's label and icon forever, which reads as a
        # stuck display. Keyed on the target having actually changed rather than on
        # who the row belongs to: a user cannot have renamed a chip whose content
        # they do not choose, and the scope-keyed Assets variant re-points only its
        # presentation metadata (same viewType, same inner pointer) so it keeps the
        # never-clobber rule.
        refresh_label = repointed_target or reused_for_other_content
        if (name or reused_for_other_content) and (refresh_label or not existing.name) and existing.name != name:
            existing.name = name
            dirty = True
        if (
            (icon_key or reused_for_other_content)
            and (refresh_label or not existing.icon_key)
            and existing.icon_key != icon_key
        ):
            existing.icon_key = icon_key
            dirty = True
        if not existing.worktree and worktree:
            existing.worktree = True
            dirty = True
        # Adopt into a group on (re)open: opening an already-open tab from inside
        # a workspace must pull it into that workspace's subset. Last-writer-wins
        # (a tab belongs to at most one group). ``None`` = no hint → preserve
        # (matches the name/icon_key hint convention). Never self-parent, and
        # never a process/project tab (``_PARENT_FORBIDDEN_TARGET_TYPES``) or a
        # non-content pointer (``_pointer_is_adoptable_child``) — those are
        # workspace ANCHORS or top-level navigation surfaces, not children; a
        # legacy row that carries a parent from the pre-invariant era is
        # null-healed on touch. The outer guard skips the pointer parse on the
        # dominant case (no edge on the row, no hint from the client).
        if existing.parent_tab_id is not None or parent_tab_id:
            if existing.target_type in _PARENT_FORBIDDEN_TARGET_TYPES or not _pointer_is_adoptable_child(
                existing.pointer
            ):
                if existing.parent_tab_id is not None:
                    existing.parent_tab_id = None
                    dirty = True
            elif parent_tab_id and parent_tab_id != tid and existing.parent_tab_id != parent_tab_id:
                existing.parent_tab_id = parent_tab_id
                dirty = True
            elif parent_tab_id == "" and existing.parent_tab_id is not None:
                # ``""`` = opened as its OWN tab, outside any workspace: it leaves its group.
                existing.parent_tab_id = None
                dirty = True
            elif not parent_tab_id and existing.parent_tab_id is not None:
                # Reopened from outside any workspace while its group is closed: no
                # strip can show a child of a closed parent, so it comes back top-level.
                parent = await Tab.get_one({"id": existing.parent_tab_id})
                if parent is None or not parent.visible:
                    existing.parent_tab_id = None
                    dirty = True
        if target_name and existing.name != target_name:
            existing.name = target_name
            dirty = True
        if dirty and look:
            return None
        if dirty:
            await existing.save()
        moved = existing.parent_tab_id != was_child_of
        if reopened or moved:
            event = "reopened" if reopened else "moved_in" if existing.parent_tab_id else "moved_out"
            await Tab._db.update_existing_data_fields(tid, Tab.get_type(), await _event_fields(existing, event))
        # An explicit opener also moves an already-open tab: a show from another
        # session lands beside that session. User opens never pass an opener.
        if reopened or after_tab_id:
            await _place_reopened(existing, after_tab_id, revive=reopened)
        if reopened and _pointer_is_host(existing.pointer):
            await _adopt_children_back(existing)
        if reopened:
            await _enforce_desktop_cap(existing)
        return existing, False
    # Fresh create: place the new tab in the GLOBAL order — immediately after the
    # opener. ``after_tab_id`` is the explicit opener when given; otherwise the
    # opener defaults to the most-recently-active visible tab (browser-style: a
    # tab opened from within a tab lands right after the one you were on). No tabs
    # yet ⇒ append. tab_order is the contiguous index; only shifted rows re-save.
    visible = [t for t in visible if t.visible]
    existing_ids = [t.id for t in visible]
    if after_tab_id is None:
        # Only an ACTIVATED tab is a real opener; with none (cold open / restore)
        # we append rather than wedge after an arbitrary first row.
        activated = [t for t in visible if t.last_active_at]
        if activated:
            after_tab_id = max(activated, key=lambda t: t.last_active_at or 0).id
    # Same parent invariant as the reopen path: a process/project tab or a
    # non-content pointer is never minted as a workspace child, whatever hint
    # the client sent. (Checked only when a hint arrived — no hint, no parse.)
    if parent_tab_id and (target_type in _PARENT_FORBIDDEN_TARGET_TYPES or not _pointer_is_adoptable_child(pointer)):
        parent_tab_id = None
    tab = Tab(
        id=tid,
        pointer=pointer,
        target_type=target_type,
        target_id=target_id,
        project_id=resolved_project,
        name=target_name or name,
        icon_key=icon_key,
        worktree=bool(worktree),
        visible=True,
        parent_tab_id=parent_tab_id if parent_tab_id and parent_tab_id != tid else None,
        vibe_mode=VIBE_ON if _pointer_is_host(pointer) else VIBE_AUTO,
        opened_by=current_cause(),
    )
    new_order = compute_insert_new(existing_ids, tid, after_tab_id)
    # Shift the existing rows whose index moved (reuses the reorder persister); the
    # new row isn't in ``by_id`` so it's set + saved once here, covering append (its
    # index never "changed" from 0) and insert alike.
    tab.tab_order = new_order.index(tid)
    await _persist_global_order(new_order, {t.id: t for t in visible})
    await tab.save()
    await _log_tab("created", tab, tab.opened_by, tab.parent_tab_id)
    if session is not None:
        # Initial creation is the only navigation allowed to seed session memory.
        mode = "vibe" if _pointer_is_host(pointer) else (
            session_mode if session_mode in ("standard", "advanced") else _session_mode(tab, session)
        )
        await Tab._db.update_existing_data_fields(str(session.id), target_type, {"last_mode": mode})
    if _pointer_is_host(pointer):
        await _adopt_children_back(tab)
    await _enforce_desktop_cap(tab)
    return tab, True


#: The hash namespace of the RETIRED active-display row (``workspaceActive|<host>``): one
#: re-pointed row per Vibe workspace. A shown thing is now an ordinary child tab, so such
#: rows are dropped on read (``_reap_orphans``) and rebuilt as children on the next show.
_RETIRED_ACTIVE_DISPLAY_NS = "workspaceActive"


def _is_retired_active_display(pointer: str | None) -> bool:
    return (
        _RETIRED_ACTIVE_DISPLAY_NS in (pointer or "")
        and _pointer_to_hash(pointer).split("|", 1)[0] == _RETIRED_ACTIVE_DISPLAY_NS
    )


#: A tab nested in a workspace is keyed ``<content hash>|@<host>``. The row keeps that
#: key when it comes out (``_carry_children_out``): top-level, it is the content's own
#: tab (``_carried_out_tab``), and its host takes it back (``_adopt_children_back``).
_HOST_KEY_SEP = "|@"


def _content_hash(pointer: str | None) -> str:
    """Which content a tab shows, whichever workspace it is (or was) nested in."""
    return _pointer_to_hash(pointer or "").split(_HOST_KEY_SEP, 1)[0]


def _document_key(pointer: str, target: object | None) -> tuple[str, str, str] | None:
    """An editor's file, independent of path vs entity addressing and of former hosts."""
    view, sub = _pointer_target(pointer)
    prefix, marker, _ = sub.partition("/typeid/")
    if marker:
        path = getattr(target, "asset_ref", None)
    else:
        prefix, marker, _ = sub.partition("/vfs/")
        path = _pointer_machine_path(view, sub) if marker else None
    if not path or "editor/" not in prefix:
        return None
    return view, prefix, str(path)


async def _tabs_matching_ids(field: str, tab_ids: set[str]) -> list[Tab]:
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp

    if not tab_ids:
        return []
    refs = QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=[field, sorted(tab_ids)]))
    return await Tab.get_all(refs)


async def _forget_folded_children(tab_ids: set[str]) -> None:
    """A deliberate close of the shared copy also removes the pending pairing."""
    for child in await _tabs_matching_ids("folded_into_tab_id", tab_ids):
        await Tab._db.update_existing_data_fields(child.id, child.type, {
            "folded_into_tab_id": None, "folded_into_alias": False,
        })


async def _carry_children_out(tab: Tab) -> None:
    """``tab`` stopped being a host (its Vibe tab became a terminal): its visible
    nested tabs become top-level tabs, right after it, in their order. One document
    is one tab: a child whose content already has a top-level tab closes into it."""
    visible = await _visible_in_order()
    children = [t for t in visible if t.parent_tab_id == tab.id]
    if not children:
        return
    targets = await _load_remote_targets([t for t in visible if "/typeid/" in t.pointer])

    def identity(row: Tab):
        target = targets.get((row.target_type, row.target_id))
        return row.project_id, _document_key(row.pointer, target) or _content_hash(row.pointer)

    open_already = {identity(t): t for t in visible if not t.parent_tab_id}
    carried = []
    for child in children:
        copy = open_already.get(identity(child))
        if copy:
            child.visible = False
            await Tab._db.update_existing_data_fields(child.id, child.type, {
                "visible": False, "folded_into_tab_id": copy.id, "folded_into_alias": False,
            })
            continue
        fields = await _event_fields(child, "moved_out", parent_tab_id=None)
        await Tab._db.update_existing_data_fields(child.id, child.type, fields)
        carried.append(child.id)
    if carried:
        await _move_block([t for t in visible if t.visible], carried, tab.id)


async def _move_out(child: Tab, after_tab_id: str | None) -> Tab:
    """One nested tab dragged out of its workspace: its content's OWN top-level tab, which
    stays out when the session leaves and re-enters Vibe. The nested row hides without a
    teardown — a terminal moved out keeps running."""
    data = _json.loads(child.pointer)
    if data.get("tabHash"):
        data["tabHash"] = _content_hash(child.pointer)
    own = await ensure_tab(
        _json.dumps(data),
        target_type=child.target_type,
        target_id=child.target_id,
        project_id=child.project_id,
        name=child.name,
        icon_key=child.icon_key,
        worktree=child.worktree,
        after_tab_id=after_tab_id,
        parent_tab_id="",
    )
    if own.id != child.id:
        await child._soft_hide()
    return own


def _carried_out_tab(pointer: str, visible: list[Tab]) -> "Tab | None":
    """The top-level tab that came out of a workspace showing ``pointer``'s content —
    the tab an un-nested open of that content lands on, instead of a second row."""
    tab_hash = _pointer_to_hash(pointer)
    if _HOST_KEY_SEP in tab_hash:
        return None
    prefix = tab_hash + _HOST_KEY_SEP
    for tab in visible:
        if not tab.parent_tab_id and _pointer_to_hash(tab.pointer or "").startswith(prefix):
            return tab
    return None


async def _adopt_children_back(tab: Tab) -> None:
    """``tab`` became a host again: the tabs that came out of it — still open, still
    keyed to it — are its nested tabs again. One the user closed meanwhile stays closed."""
    host = _pointer_target(tab.pointer, fold=False)[1]
    if not host:
        return
    suffix = _HOST_KEY_SEP + host
    visible = await _visible_in_order()
    independent = {row.id for row in visible if not row.parent_tab_id}
    removed: set[str] = set()
    for child in await Tab.get_all({"parent_tab_id": tab.id, "visible": False}):
        if child.folded_into_tab_id and child.folded_into_tab_id in independent:
            if child.folded_into_alias:
                await Tab._db.update_existing_data_fields(child.folded_into_tab_id, tab.type, {"visible": False})
                removed.add(child.folded_into_tab_id)
            fields = await _event_fields(child, "reopened", visible=True, folded_into_tab_id=None, folded_into_alias=False)
            await Tab._db.update_existing_data_fields(child.id, child.type, fields)
    returning = [
        row for row in visible
        if not row.parent_tab_id and row.id != tab.id and _pointer_to_hash(row.pointer).endswith(suffix)
    ]
    for child in returning:
        fields = await _event_fields(child, "moved_in", parent_tab_id=tab.id)
        await Tab._db.update_existing_data_fields(child.id, child.type, fields)
    # Two sessions can both leave Vibe with the same file. When the first
    # takes its row back, another still needs a top-level representative.
    representatives: dict[str, str] = {}
    moved = removed | {child.id for child in returning}
    for other in _in_tab_order(await _tabs_matching_ids("folded_into_tab_id", moved)):
        if not other.folded_into_tab_id:
            continue
        replacement = representatives.setdefault(other.folded_into_tab_id, other.id)
        fields = {"folded_into_tab_id": replacement}
        if replacement == other.id:
            fields = await _event_fields(
                other, "reopened", visible=True, folded_into_tab_id=None, folded_into_alias=False, parent_tab_id=None,
            )
        await Tab._db.update_existing_data_fields(other.id, other.type, fields)


def _in_tab_order(tabs: list[Tab]) -> list[Tab]:
    return sorted(tabs, key=lambda t: (t.tab_order or 0, t.id))


async def _visible_in_order() -> list[Tab]:
    """The visible tabs in global order — for REORDERING only: unlike
    ``_visible_tabs_sorted`` it loads no status targets and reaps nothing."""
    return _in_tab_order(await Tab.get_all({"visible": True}))


async def _move_block(visible: list[Tab], moving: list[str], after_id: str | None) -> None:
    """Persist ``moving`` as one contiguous block right after ``after_id`` in the
    global order (first when ``after_id`` is None or not visible)."""
    order = [t.id for t in visible if t.id not in moving]
    at = order.index(after_id) + 1 if after_id in order else 0
    await _persist_global_order(order[:at] + moving + order[at:], {t.id: t for t in visible})


async def _fold_document_tabs(
    pointer: str, target: "Entity | None", visible: list[Tab], parent: str | None, project: str | None,
) -> str | None:
    """Replace path ↔ id aliases in the same strip, retaining pending workspace returns."""
    key = _document_key(pointer, target)
    if not key:
        return None
    tid = tab_id_for(pointer)
    candidates = [
        row for row in visible if row.id != tid and row.project_id == project and row.parent_tab_id == parent
        and "editor/" in row.pointer and ("/typeid/" in row.pointer or key[2] in row.pointer)
    ]
    targets = await _load_remote_targets([row for row in candidates if "/typeid/" in row.pointer])
    aliases = [
        row for row in candidates
        if _document_key(row.pointer, targets.get((row.target_type, row.target_id))) == key
    ]
    if not aliases:
        return None
    first = visible.index(aliases[0])
    was_independent = any(row.id == tid and not row.parent_tab_id for row in visible)
    for row in aliases:
        row.visible = False
        fields: dict[str, object] = {"visible": False}
        # Replacing a carried-out document must retain its workspace pairing even
        # when the tab's new identity has no host suffix.
        origin = _pointer_to_hash(row.pointer).partition(_HOST_KEY_SEP)[2]
        if not parent and origin:
            owner = next((t for t in visible if _pointer_target(t.pointer)[1] == origin), None)
            if owner:
                fields.update(parent_tab_id=owner.id, folded_into_tab_id=tid, folded_into_alias=not was_independent)
        await Tab._db.update_existing_data_fields(row.id, row.type, fields)
    replacements = {row.id: tid for row in aliases}
    for child in await _tabs_matching_ids("folded_into_tab_id", set(replacements)):
        await Tab._db.update_existing_data_fields(child.id, child.type, {
            "folded_into_tab_id": tid, "folded_into_alias": child.folded_into_alias and not was_independent,
        })
    await _reparent_children(replacements)
    return visible[first - 1].id if first else None


async def _place_reopened(tab: Tab, after_tab_id: str | None, *, revive: bool = True) -> None:
    """Place a tab that was just reopened (``revive``) or asked for again with an
    explicit opener. With an opener it lands right after it (a session shown from
    inside a tab opens beside that tab); on a reopen the children that closed WITH
    it (``closed_with_parent``) come back, placed right after it. Without an opener
    and with no children it keeps its old slot."""
    revived = (
        _in_tab_order(await Tab.get_all({"parent_tab_id": tab.id, "visible": False, "closed_with_parent": True}))
        if revive
        else []
    )
    for child in revived:
        await _patch_child(child, await _event_fields(child, "reopened", visible=True, closed_with_parent=False))
    if not revived and not after_tab_id:
        return
    visible = await _visible_in_order()
    moving = [tab.id, *(child.id for child in revived)]
    anchor = after_tab_id
    if not anchor:
        # No opener: the host keeps its slot — after the row that preceded it.
        ids = [t.id for t in visible]
        preceding = [tid for tid in ids[: ids.index(tab.id)] if tid not in moving]
        anchor = preceding[-1] if preceding else None
    await _move_block(visible, moving, anchor)


async def _tabs_for_target(target_type: str, target_id: str) -> list["Tab"]:
    """All Tabs denormalized onto a target entity (the reverse lookup shared by
    every target-driven tab maintenance hook). Best-effort: returns [] if the Tab
    type is absent (e.g. a pytest env without ``register_all``), so callers never
    have to guard the query themselves."""
    try:
        return await Tab.get_all({"target_type": target_type, "target_id": str(target_id)})
    except Exception:
        return []


async def process_tab(process_id: str) -> "Tab | None":
    """The open Tab row of an agentic process — its terminal, chat and Vibe
    presentations all fold onto one row, found by its target like every other
    target-driven tab lookup (``_tabs_for_target``)."""
    rows = await _tabs_for_target("agentic_process", process_id)
    return next((t for t in rows if t.visible), None)


async def reopen_process_tab(process: Any) -> bool:
    """Bring a session's closed tab back, in its old slot and without selecting it. True when a
    tab was re-shown; False when one is already open or the session never had a tab."""
    rows = await _tabs_for_target(process.get_type(), str(process.id))
    if not rows or any(t.visible for t in rows):
        return False
    row = max(rows, key=lambda t: t.last_active_at or 0)
    await ensure_tab(
        row.pointer, target_type=row.target_type, target_id=row.target_id, project_id=row.project_id, name=row.name
    )
    await broadcast_tabs_changed()
    return True


async def show_placement(process_id: str) -> dict[str, Any]:
    """Where a ``flow show`` from *process_id* is presented — decided ONCE, here,
    so every client (browser tabs, ``/win`` popouts, the desktop shell) agrees.

    ``host`` is true when the process is open as a HOST tab (Vibe): its own Display
    pane pins the target, and a screen nests as that tab's child. Otherwise the
    target becomes a tab beside ``tab_id`` (or at the end, with no open tab — a
    background agent). ``enter`` is true when that tab is still on ``vibe_mode`` auto:
    the client makes it a Vibe tab and presents the target inside it. The decision
    used to be the frontend's, read from the one app-wide view mode, which two
    sessions shown two ways cannot share.

    ``project_id`` comes from the calling tab, falling back to the process's
    project when no tab is open. A shown file keeps this presentation project
    even when the file itself belongs to another project.
    """
    tab = await process_tab(process_id)
    pointer = tab.pointer if tab is not None else None
    process = await Entity.load_by_type("agentic_process", process_id)
    project_id = await resolve_tab_project(
        pointer,
        "agentic_process",
        process_id,
        owner=await tab_owner_project(pointer, "agentic_process", process_id, target=process),
        target_exists=process is not None,
        opened_in=tab.project_id if tab is not None else None,
    )
    if tab is None:
        return {"tab_id": None, "host": False, "project_id": project_id}
    host = _pointer_is_host(tab.pointer)
    placement = {"tab_id": tab.id, "host": host, "project_id": project_id}
    return placement if host or tab.vibe_mode != VIBE_AUTO else {**placement, "enter": True}


async def hide_tabs_for_target(target_type: str, target_id: str) -> None:
    """Membership-only soft-close of every visible Tab denormalized onto a
    target entity (``target_type`` + ``target_id``): flip ``visible=False`` and
    save, WITHOUT dispatching ``Tab.close``'s per-target-type teardown.

    Use this from a target's OWN lifecycle teardown that does not delete the
    entity — e.g. ``AgenticProcess.close`` stops the worker but the process row
    persists as ``stopped``, so the generic delete → orphan-Tab cleanup in
    ``Entity.delete`` never fires and the chip would linger. Teardown is already
    underway at the call site, so routing through ``Tab.close`` here would
    re-enter that teardown — hence the direct flag flip.
    """
    hid = False
    for tab in await _tabs_for_target(target_type, target_id):
        if getattr(tab, "visible", False):
            tab.visible = False
            await tab.save()
            hid = True
    if hid:
        # Background death (worker stop / orphan cleanup) — ping clients to refetch
        # so the chip drops without waiting for the next navigation.
        await broadcast_tabs_changed()


async def reconcile_tab_project(target_type: str, target_id: str, project_id: str | None) -> int:
    """Re-derive the denormalized ``project_id`` of every Tab pointing at a target
    entity after that entity's project changes, and ping clients. Returns the
    number of tabs updated.

    ``tab.project_id`` is a snapshot of the target's project taken at tab
    creation; nothing else re-derives it, so a (re)assignment — e.g. a
    conversation moved into a project — would otherwise leave the tab rendering
    its stale project color ("stays blue"). This is the project-change sibling of
    the orphan-close hook in ``Entity.delete``; it is driven generically from
    ``Entity.save``.
    """
    changed = 0
    tabs = await _tabs_for_target(target_type, target_id)
    if not tabs:
        return 0
    from flow_sdk.fs_store.indexer.roots import load_project_mounts  # noqa: PLC0415

    existing = await _existing_projects(_pointer_project_candidates(tabs))
    # A projectless target falls back to its path (step 6): one mount snapshot.
    mounts = None if project_id else await load_project_mounts()
    parents = await _tabs_matching_ids("id", {t.parent_tab_id for t in tabs if t.parent_tab_id})
    host_projects = {t.id: t.project_id for t in parents}
    for tab in tabs:
        # The one rule order: a scope-keyed / dependency-home / presenting row keeps
        # the project its pointer names; others follow the target's new project.
        owner = project_id or await tab_owner_project(tab.pointer, target_type, target_id, target=None, mounts=mounts)
        resolved_project = await resolve_tab_project(
            tab.pointer,
            target_type,
            target_id,
            owner=owner,
            target_exists=True,
            opened_in=tab.project_id,
            existing_projects=existing,
            host_project=host_projects.get(tab.parent_tab_id),
        )
        if tab.project_id != resolved_project:
            tab.project_id = resolved_project
            await tab.save()
            changed += 1
    if changed:
        await broadcast_tabs_changed()
    return changed


# ── Backend-owned tab list (the single render source) ──────────────────────────
#
# The frontend strip no longer derives order or overlays live entity state from a
# reactive query: it renders exactly the rows this module returns. So every list
# row is fully resolved here (label + display primitives + live status), already
# in global order, optionally filtered to one project's view.


async def _resolve_status(tab: Tab, target: "object" = _UNSET) -> str | None:
    """Best-effort live status for the chip (``closing`` ⇒ disabled affordance).
    Duck-typed: a Shell carries ``status``; an AgenticProcess defers to its linked
    shell (``shell_id``). Absent/unknown ⇒ ``None`` (enabled).

    Only terminal targets carry a status, so content/target-less tabs short-circuit
    BEFORE any DB read — the list path resolves no entity for the ~majority of rows
    (markdown/asset/settings/search/diff).

    ``target`` may be passed pre-loaded — the entity ``_populate_tab_statuses``
    already batch-fetched (or ``None`` when the batch didn't find it) — to skip the
    per-tab ``get_one``. ``_UNSET`` (the default, for callers without a batch) falls
    back to a direct ``_target_entity`` read."""
    if tab.target_type not in _DB_BACKED_TARGET_TYPES:
        return None
    if target is _UNSET:
        target = await tab._target_entity()
    if target is None:
        return None
    status = getattr(target, "status", None)
    if status is None:
        shell_id = getattr(target, "shell_id", None)
        if shell_id:
            from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

            shell_cls = SchemaRegistry.get_entity_cls("shell")
            if shell_cls is not None:
                shell = await shell_cls.get_one({"id": shell_id})
                status = getattr(shell, "status", None)
    return str(status) if status is not None else None


def _normalize_project(project: str | None) -> str | None:
    """Treat empty/``"null"`` as the no-active-project (projectless) view."""
    if project in (None, "", "null"):
        return None
    return project


def _session_mode(tab: Tab, process: object) -> str:
    if _pointer_is_host(tab.pointer):
        return "vibe"
    mode = getattr(process, "last_mode", None)
    if mode in ("advanced", "standard"):
        return mode
    return "advanced" if getattr(process, "pty_mode", True) else "standard"


async def _populate_tab_statuses(
    tabs: list[Tab],
    target_map: "dict[tuple[str, str], object] | None" = None,
) -> None:
    """Populate ``status`` and ``is_disabled`` on a list of Tabs (in-place).

    Resolves the backing SHELL/AGENTIC_PROCESS entities in ONE batched
    ``id IN (…)`` load per type (``_load_status_targets``) instead of a
    ``get_one`` per tab, then derives each chip's status from the pre-loaded map.
    Content/target-less tabs (markdown/asset/settings/…) carry no status and
    never touch the DB. ``target_map`` may be supplied by a caller that already
    loaded it, to avoid re-querying."""
    status_types = _DB_BACKED_TARGET_TYPES
    if target_map is None:
        target_map, _ = await _load_status_targets(tabs)
    for tab in tabs:
        if tab.target_type in status_types and tab.target_id:
            target = target_map.get((tab.target_type, str(tab.target_id)))
            tab.status = await _resolve_status(tab, target)
            if tab.target_type == EntityType.AGENTIC_PROCESS:
                tab.session_mode = _session_mode(tab, target)
        else:
            tab.status = None
        # Only a shell being closed disables its tab. A session's own "closing" (its worker
        # stopping) leaves the session open to read, so its tab stays live.
        tab.is_disabled = tab.status == "closing" and tab.target_type == EntityType.SHELL.value


async def _load_remote_targets(
    tabs: list[Tab],
    seed: "dict[tuple[str, str], object] | None" = None,
) -> "dict[tuple[str, str], object]":
    """Batch-load content targets needed by the tab cloud-state projection."""
    from flow_sdk.db.drivers.query import (  # noqa: PLC0415
        ExpressionNode,
        QueryFilter,
        QueryOp,
    )
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    by_type_id = dict(seed or {})
    ids_by_type: dict[str, set[str]] = {}
    for tab in tabs:
        if (
            not tab.target_type
            or not tab.target_id
            or tab.target_type in _DB_BACKED_TARGET_TYPES
            or (tab.target_type, str(tab.target_id)) in by_type_id
        ):
            continue
        ids_by_type.setdefault(tab.target_type, set()).add(str(tab.target_id))

    for target_type, ids in ids_by_type.items():
        target_cls = SchemaRegistry.get_entity_cls(target_type)
        if target_cls is None:
            continue
        try:
            rows = await target_cls.get_all(
                QueryFilter(
                    match=ExpressionNode(
                        op=QueryOp.IN,
                        operands=["id", sorted(ids)],
                    )
                )
            )
        except Exception:
            logger.debug(
                "tab remote-target batch load failed for %s",
                target_type,
                exc_info=True,
            )
            continue
        for row in rows:
            by_type_id[(target_type, str(row.id))] = row
    return by_type_id


def _populate_tab_target_fields(
    tabs: list[Tab],
    target_map: "dict[tuple[str, str], object]",
) -> None:
    """Fill the API-only target fields (cloud state; no content project for a plain terminal) without persisting."""
    for tab in tabs:
        target = target_map.get((tab.target_type, str(tab.target_id))) if tab.target_type and tab.target_id else None
        tab.target_remote = bool(getattr(target, "remote", False))
        if tab.target_type == EntityType.SHELL:
            tab.target_project_id = None


async def _project_id_of_uname(ref: str) -> str | None:
    """The canonical id behind an ``@uname`` project ref, or None when it resolves to nothing."""
    project = await Entity.load_by_type(EntityType.PROJECT.value, ref)
    return str(project.id) if project is not None else None


async def _project_from_pointer(pointer: str | None, existing: "set[str] | None" = None) -> str | None:
    """The owning project NAMED by a project-scoped dock pointer
    (``viewType:"project"`` → ``<project_id>/...``). A tab opened under
    ``/dock/project/<id>/...`` belongs to that project even when its target row is
    missing/unindexed (an editor on a not-yet-indexed markdown) — the URL itself
    is the authority. Returns the id only when it's a valid entity id AND the
    project still exists, so a stale pointer to a deleted project never stamps a
    dangling id. Also resolves ``@<uname>`` project URLs to their canonical UUID."""
    candidate = _pointer_project_id(pointer)
    if candidate is None:
        if pointer and '"project"' in pointer and "@" in pointer:
            try:
                data = _json.loads(pointer)
            except (ValueError, TypeError):
                data = None
            if isinstance(data, dict) and data.get("viewType") == "project":
                raw = str(data.get("pointer") or "").split("/", 1)[0].strip()
                if is_named_id(raw):
                    return await _project_id_of_uname(raw)
        return None
    from flow_sdk.api.api_types.identifier import is_valid_entity_id  # noqa: PLC0415

    if not is_valid_entity_id(candidate):
        return None
    return candidate if await _project_known(candidate, existing) else None


def _pointer_scope_project(pointer: str | None) -> "tuple[bool, str | None]":
    """``(is_scope_keyed, the project the SCOPE names)`` for a stored pointer.

    A scope-keyed row (Assets, Explorer) is ONE tab per scope — its identity is
    the scope filter, not whatever it currently shows — so its project is a
    property of that scope: ``project:<id>`` owns a project, ``all`` / ``user`` /
    ``filter:…`` are Global. Deriving it from the row's denormalized TARGET
    instead pins the single ``assets|all`` row to whichever asset was opened in
    it first, and the strip (which filters by the active project) then hides the
    very chip the loader just activated — "no active tab" (RCA 2026-09-09).
    Read by both writers of ``project_id``: ``ensure_tab`` (at rest) and
    ``_resolve_tab_projects`` (the read path, for rows never re-minted).

    Discriminated on the scope-key grammar (``scopeFilterKey``,
    ts_sdk/src/utils/scope-filter.ts), not on "has a tabHash" (a dependency home
    carries an explicit hash too and is NOT scope-keyed). Reads the
    hash through ``_pointer_to_hash`` (the one owner of the pointer-format
    grammar), like ``_pointer_view_type``; the ``rsplit`` also tolerates the
    non-desk ``page|vt|scope`` form.
    """
    # Cheap substring pre-filter before any parse: only a scope-keyed row stores
    # an explicit ``tabHash``, so the steady state (shells, processes, editors)
    # never pays a JSON parse on this read path. Same idiom, same reason, as the
    # ``"display" in pointer`` guard in ``_reap_orphans``.
    if pointer and pointer.startswith("{") and '"tabHash"' not in pointer:
        return (False, None)
    # A workspace child appends its host (``assets|all|@agentic_process-<id>``):
    # that suffix is placement, not scope — strip it before reading the scope.
    tab_hash = _content_hash(pointer)
    if "|" not in tab_hash:
        return (False, None)
    scope = tab_hash.rsplit("|", 1)[1]
    if scope in ("all", "user") or scope.startswith("filter:"):
        return (True, None)
    if scope.startswith("project:"):
        return (True, scope.removeprefix("project:") or None)
    return (False, None)


def _takes_opened_in(target_type: str | None, target_exists: bool) -> bool:
    """May this tab take the project it was OPENED IN (step 7)? Only when nothing
    else can name one: a target-less dock (a web page, a settings screen), a target
    that no longer resolves, and a plain terminal (no reliable project of its own).
    An existing projectless target is Global. Mirrors the frontend's
    ``takesOpenedIn``."""
    return not target_type or not target_exists or target_type == EntityType.SHELL.value


def _is_content_sub_pointer(sub: str) -> bool:
    """A content sub-pointer (an editor or wiki page) names ONE document, never a
    browse scope. Mirrors the frontend's ``isContentSubPointer``."""
    return sub.startswith(("editor/", "wiki/"))


def _pointer_consumer_project(pointer: str | None) -> str | None:
    """The consumer project a DEPENDENCY HOME pointer names (``options.providerProject``
    + ``options.consumerProject``). The home executes in its provider, but the tab
    belongs to the project that consumes it."""
    if not pointer or not pointer.startswith("{") or '"consumerProject"' not in pointer:
        return None
    try:
        options = (_json.loads(pointer) or {}).get("options") or {}
    except (ValueError, TypeError, AttributeError):
        return None
    if not isinstance(options, dict) or not options.get("providerProject"):
        return None
    return str(options.get("consumerProject") or "") or None


def _pointer_machine_path(view_type: str, sub: str) -> str | None:
    """The local machine path a content pointer (``_pointer_target``) addresses, if
    any: an assets ``…/vfs/compute_node-<id>/<sub>`` sub-pointer (plain or
    project-rebased) or a raw ``editor`` file path. ``None`` for every other shape —
    a scope-keyed row stores no sub-pointer, a typeid-addressed editor names no path."""
    sub = sub.split("?", 1)[0]
    if view_type == ViewType.EDITOR.value and sub.startswith("/"):
        return sub
    parts = sub.split("/")
    if "vfs" not in parts:
        return None
    vfs = VFSPath("/".join(parts[parts.index("vfs") + 1 :]))
    typeid = vfs.typeid
    if typeid is None or typeid.type != EntityType.COMPUTE_NODE.value or not vfs.entity_subpath:
        return None
    return "/" + vfs.entity_subpath


async def _project_known(project_id: str | None, existing: "set[str] | None") -> bool:
    """Does ``project_id`` name a live Project? ``existing`` is a list read's one
    batched answer (``_existing_projects``); ``None`` looks it up here."""
    if not project_id:
        return False
    if existing is not None:
        return project_id in existing
    return await _project_exists(project_id)


async def _existing_projects(ids: "set[str]") -> "set[str] | None":
    """Which of ``ids`` are live Projects — ONE ``id IN (…)`` query. ``None`` when
    the lookup failed (callers then check one by one, failing open)."""
    if not ids:
        return set()
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    try:
        rows = await Project.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["id", sorted(ids)])))
    except Exception:
        logger.debug("tab project: batch project lookup failed", exc_info=True)
        return None
    return {str(r.id) for r in rows}


def _pointer_project_candidates(tabs: "list[Tab]") -> "set[str]":
    """Every project id the tabs' pointers name (dependency-home consumer,
    presenting project) — the ids one ``_existing_projects`` batch checks."""
    return {
        pid for tab in tabs for pid in (_pointer_consumer_project(tab.pointer), _pointer_project_id(tab.pointer)) if pid
    }


async def tab_owner_project(
    pointer: str | None,
    target_type: str | None,
    target_id: str | None,
    *,
    target: Any = _UNSET,
    mounts: "tuple[tuple[str, str], ...] | None" = None,
    existing_projects: "set[str] | None" = None,
) -> str | None:
    """The content's OWN project (the tab's ``target_project_id``; steps 2, 5, 6 of
    ``resolve_tab_project``): a Project target is its own; else the target's
    project (its stamp, else — only when it has a parent — its
    ``effective_project_id`` ancestor walk) when that project exists; else the
    deepest project mount holding its path (pointer vfs, then the target's
    cwd/workdir) — so an unminted file in a project folder still has an owner.

    A stamp naming no project falls through to the path: an asset indexed from a
    folder that is not a project carries that folder's derived id. The frontend's
    ``tabOwnerProject`` (``existingProject``) checks the same way.

    ``target`` is an already-loaded row (``None`` = known missing; ``_UNSET`` loads
    it here). ``mounts`` is a list read's one ``load_project_mounts()`` snapshot
    (``None`` loads it here, only when a path needs it). ``existing_projects`` is a
    list read's batched answer (``_existing_projects``): a stamp in it is live with
    no lookup; any other stamp is looked up here.
    """
    if target_type == EntityType.PROJECT.value and target_id:
        raw = str(target_id)
        if target is not _UNSET and target is not None and getattr(target, "id", None):
            return str(target.id)
        if is_named_id(raw):
            return await _project_id_of_uname(raw)
        return raw
    if target is _UNSET:
        target = await Entity.load_by_type(target_type, target_id)
    if target is not None:
        own = getattr(target, "project_id", None)
        if not own and getattr(target, "parent_type_id", None):
            try:
                own = await target.effective_project_id()
            except Exception:
                own = None
        if own and (str(own) in (existing_projects or ()) or await _project_exists(str(own))):
            return str(own)
    view_type, sub = _pointer_target(pointer, fold=False)
    paths = [
        p
        for p in (
            _pointer_machine_path(view_type, sub),
            getattr(target, "cwd", None) or getattr(target, "workdir", None),
        )
        if p
    ]
    if not paths:
        return None
    from flow_sdk.fs_store.indexer.roots import deepest_project_id_for_path, load_project_mounts  # noqa: PLC0415
    from flow_sdk.fs_store.path_utils import canonical_posix_path  # noqa: PLC0415

    if mounts is None:
        mounts = await load_project_mounts()
    for path in paths:
        try:
            by_path = deepest_project_id_for_path(canonical_posix_path(str(path)), mounts)
        except OSError:
            continue
        if by_path:
            return by_path
    return None


async def _host_project(parent_tab_id: str | None, target_type: str | None, pointer: str) -> str | None:
    """The project of the open session a tab is nested in; ``None`` for a top-level tab."""
    if not parent_tab_id or target_type in _PARENT_FORBIDDEN_TARGET_TYPES or not _pointer_is_adoptable_child(pointer):
        return None
    host = await Tab.get_one({"id": parent_tab_id})
    return host.project_id if host is not None and host.visible else None


async def resolve_tab_project(
    pointer: str | None,
    target_type: str | None,
    target_id: str | None,
    *,
    owner: str | None,
    target_exists: bool,
    opened_in: str | None = None,
    existing_projects: "set[str] | None" = None,
    host_project: str | None = None,
) -> str | None:
    """THE project a tab belongs to — one rule order, mirrored by the frontend's
    ``resolveTabProject`` (ts_sdk/src/entities/tab.ts; docs/tab-management.md):

      0. nested in a session's tab    → the session's project (``host_project``); a
                                        guest tab when ≠ the target's own project
      1. dependency home              → its consumer project
      2. Project target / landing     → that project
      3. presenting project in URL    → ``/dock/project/<P>/…`` (``flow show``; a
                                        guest tab when ≠ the target's own project)
      4. scope-keyed BROWSE row       → its scope's project (``all`` → Global); an
                                        editor/wiki sub-pointer is content, not browse
      5. target entity                → its effective project
      6. path (pointer vfs, then the target's cwd/workdir) → deepest project mount
      7. ``opened_in`` (the client's active project) — only for a tab that may take
         the project it was opened in (``_takes_opened_in``: target-less, target
         gone, or a plain shell); an existing projectless target is Global.

    Steps 2, 5, 6 are ``owner`` — ``tab_owner_project``, computed by the caller.
    ``target_exists`` says whether the target row resolved. ``existing_projects``
    is a batched project-existence answer (``_existing_projects``).
    """
    if host_project:
        return host_project
    consumer = _pointer_consumer_project(pointer)
    if consumer and await _project_known(consumer, existing_projects):
        return consumer
    if target_type == EntityType.PROJECT.value and target_id:
        if owner:
            return owner
        raw = str(target_id)
        if is_named_id(raw):
            return await _project_id_of_uname(raw)
        return raw
    presenting = await _project_from_pointer(pointer, existing_projects)
    if presenting:
        return presenting
    scope_keyed, scope_project = _pointer_scope_project(pointer)
    if scope_keyed and not _is_content_sub_pointer(_pointer_target(pointer, fold=False)[1]):
        return scope_project
    if owner:
        return owner
    return (opened_in or None) if _takes_opened_in(target_type, target_exists) else None


async def _resolve_tab_projects(
    tabs: list[Tab],
    target_map: "dict[tuple[str, str], object] | None" = None,
) -> None:
    """Resolve each chip's ``project_id`` server-side — a backfill for the null
    case, and a correction for a scope-keyed row — so the chip renders
    project-colored even for a row the FE re-shows WITHOUT re-minting.

    Every row goes through ``resolve_tab_project`` (the one rule order) on the
    batched ``target_map``: a target it lacks is known missing and the row keeps
    its persisted stamp (resolved at ``ensure_tab`` with on-disk recovery); only
    an UNSTAMPED missing content target pays one recovering lookup. The owner is
    computed once per row and kept on ``tab.target_project_id``; pointer-named
    projects are checked in ONE query and project mounts are loaded once. The
    durable persistence of a heal moves to the next ``ensure_tab``/open of the
    same pointer.
    """
    if not tabs:
        return
    from flow_sdk.fs_store.indexer.roots import load_project_mounts  # noqa: PLC0415

    target_map = target_map or {}
    # The targets' own stamps go into the same one query, so a live stamp costs no lookup.
    stamps = {str(pid) for t in target_map.values() if (pid := getattr(t, "project_id", None))}
    existing = await _existing_projects(_pointer_project_candidates(tabs) | stamps)
    mounts = await load_project_mounts()
    by_id = {t.id: t for t in tabs}
    # Top-level tabs first: a nested tab takes its host's resolved project.
    for tab in sorted(tabs, key=lambda t: bool(t.parent_tab_id)):
        host = by_id.get(tab.parent_tab_id)
        key = (tab.target_type, str(tab.target_id)) if tab.target_type and tab.target_id else None
        target = target_map.get(key) if key else None
        if target is None and key and not tab.project_id and tab.target_type not in _DB_BACKED_TARGET_TYPES:
            # Unstamped and absent from the batch: maybe merely unindexed — one
            # lookup with on-disk recovery (a stamped row keeps its stamp instead).
            target = await Entity.load_by_type(tab.target_type, tab.target_id)
        owner = await tab_owner_project(
            tab.pointer, tab.target_type, tab.target_id, target=target, mounts=mounts, existing_projects=existing
        )
        tab.target_project_id = owner
        tab.project_id = await resolve_tab_project(
            tab.pointer,
            tab.target_type,
            tab.target_id,
            owner=owner,
            target_exists=target is not None,
            opened_in=tab.project_id,
            existing_projects=existing,
            host_project=host.project_id if host is not None else None,
        )


async def _build_tab_list(project: str | None) -> list[Tab]:
    """The ordered, project-filtered list of Tabs with runtime status resolved.
    Global order filtered to the exact project (or Global) scope, each Tab
    fully populated with status/is_disabled. The Tab objects are serialized
    directly for API responses — no separate projection."""
    tabs, target_map = await _visible_tabs_sorted_with_targets()
    # Heal projectless chips BEFORE filtering, so a backfilled tab routes to its
    # real project's view rather than staying in the projectless bucket. One
    # batched target load serves both the project rule and the target fields.
    remote_target_map = await _load_remote_targets(tabs, target_map)
    await _resolve_tab_projects(tabs, remote_target_map)
    order_ids = [t.id for t in tabs]
    project_of: dict[str, str | None] = {t.id: t.project_id for t in tabs}
    filtered = filter_for_project(order_ids, project_of, _normalize_project(project))
    by_id = {t.id: t for t in tabs}
    result = [by_id[tab_id] for tab_id in filtered]
    await _populate_tab_statuses(result, target_map)
    _populate_tab_target_fields(result, remote_target_map)
    return result


def _serialize_row(tab: Tab) -> dict:
    """Serialize the strip-facing Tab projection without base Entity computed fields."""
    return {
        "id": tab.id,
        "type": tab.type,
        "pointer": tab.pointer,
        "target_type": tab.target_type,
        "target_id": tab.target_id,
        "parent_tab_id": tab.parent_tab_id,
        "project_id": tab.project_id,
        "name": tab.name,
        "icon_key": tab.icon_key,
        "vibe_mode": tab.vibe_mode,
        "workspace_revision": tab.workspace_revision,
        "session_mode": tab.session_mode,
        "worktree": tab.worktree,
        "tab_order": tab.tab_order,
        "last_active_at": tab.last_active_at,
        "visible": tab.visible,
        "status": tab.status,
        "is_disabled": tab.is_disabled,
        "target_remote": bool(tab.target_remote),
        "target_project_id": tab.target_project_id,
    }


async def _build_list(project: str | None) -> list[dict]:
    """Compatibility projection for older tests/callers.

    The canonical implementation returns ``Tab`` objects via ``_build_tab_list``;
    this helper preserves the previous dict-row contract without introducing a
    second ordering or filtering path.
    """
    tabs = await _build_tab_list(project)
    return [_serialize_row(t) for t in tabs]


# Stable sentinel TypeId for the global ping. ``flow_data_msg`` is dropped client-
# Broadcast signal moved to proper broadcast() function in websocket.py
# (was: creating synthetic tab ID = uuid5(__tabs_changed_signal__), which was horrible design)


# Bumped by every ``tabs_changed`` ping BEFORE it goes out: a ``list_all`` computation of an older generation
# never answers a refetch the ping caused (``_http_list_all``).
_TABS_GENERATION = 0
_LIST_ALL_INFLIGHT: "tuple[int, asyncio.Future] | None" = None


async def broadcast_tabs_changed(skip_connection_id: str = "") -> None:
    """Global ``tabs-changed`` ping so every client refetches the list — covers
    backend-originated changes (death/orphan-cleanup, rename, second window). Sends
    a proper broadcast message to all connected clients, except ``skip_connection_id``
    when given (``_connection_to_skip``)."""
    global _TABS_GENERATION
    _TABS_GENERATION += 1
    try:
        from flow_sdk.api.messages import BroadcastMessage  # noqa: PLC0415
        from flow_sdk.server.routes.websocket import broadcast  # noqa: PLC0415

        await broadcast(BroadcastMessage(broadcast_type="tabs_changed").model_dump_json(), skip_connection_id)
    except Exception as e:
        logger.debug(f"broadcast_tabs_changed failed: {e}")


def _connection_to_skip(ping_caller: bool) -> str:
    """The window a tab write's ping leaves out: the caller, when it said it re-reads the
    list itself (``ping_caller=False``) and named its connection. Empty pings everyone."""
    if ping_caller:
        return ""
    from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

    request_info = get_current_request_info()
    return request_info.initiator_connection_id if request_info else ""


async def _list_response(project: str | None, **extra: object):
    from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

    tabs = await _build_tab_list(project)
    return ApiSuccessResponse(data={"tabs": [_serialize_row(t) for t in tabs], **extra})


async def _http_transition(self: Tab, mode: str, intent: str, expected_revision: int, cause: Any = None):
    """Only this action changes a stored session layout. No runtime work under the writer."""
    from flow_sdk.responses.response import ApiFailResponse

    try:
        change = WorkspaceTransition(mode=mode, intent=intent, expected_revision=expected_revision)
    except ValueError:
        return ApiFailResponse(message="Invalid session transition.", status_code=400)

    db = Tab._db
    async with db.write_transaction():
        tab = await Tab.get_one({"id": self.id})
        if not tab or not tab.visible or tab.target_type != EntityType.AGENTIC_PROCESS or not tab.target_id:
            return ApiFailResponse(message="This session tab is no longer open.", status_code=409)
        if tab.workspace_revision != change.expected_revision or (
            change.intent == "auto" and (change.mode != "vibe" or tab.vibe_mode != VIBE_AUTO)
        ):
            return ApiFailResponse(message="The workspace changed. Refresh the session.", status_code=409)
        process, _ = await db.update_existing_data_fields(tab.target_id, tab.target_type, {"last_mode": change.mode})
        if process is None:
            return ApiFailResponse(message="This session no longer exists.", status_code=404)
        was_host = _pointer_is_host(tab.pointer)
        host = change.mode == "vibe"
        pointer = _json.loads(tab.pointer) if tab.pointer.startswith("{") else {"pointer": _pointer_target(tab.pointer)[1]}
        pointer["viewType"] = "vibe" if host else "shell"
        pointer["tabHash"] = _pointer_to_hash(tab.pointer)
        await db.update_existing_data_fields(tab.id, tab.type, {
            "pointer": _json.dumps(pointer, separators=(",", ":")),
            "workspace_revision": tab.workspace_revision + 1,
            "vibe_mode": VIBE_ON if host else VIBE_OFF if was_host else tab.vibe_mode,
        })
        if host != was_host:
            with caused_by(cause, trigger="view_mode"):
                await (_adopt_children_back if host else _carry_children_out)(tab)

        async def publish() -> None:
            await broadcast_tabs_changed()
            await process.notify_updated()

        await db.after_commit(publish)
    return await _list_response(tab.project_id)


_action_registry.register(
    action_name="transition",
    function_name="transition",
    handler=_http_transition,
    methods="post",
    types=["tab"],
)


async def _http_new_tab(
    cls,
    pointer: str,
    target_type: str | None = None,
    target_id: str | None = None,
    project_id: str | None = None,
    name: str | None = None,
    icon_key: str | None = None,
    worktree: bool = False,
    after_tab_id: str | None = None,
    parent_tab_id: str | None = None,
    session_mode: str | None = None,
    ping_caller: bool = True,
    cause: Any = None,
):
    """Get or open a tab. The address can seed a mode, never switch an existing session."""
    from flow_sdk.responses.response import ApiFailResponse

    try:
        # A delayed show must not attach a child to a tab whose user already left Vibe.
        with caused_by(cause):
            tab, created = await ensure_tab_created(
                pointer,
                target_type=target_type,
                target_id=target_id,
                project_id=project_id,
                name=name,
                icon_key=icon_key,
                worktree=worktree,
                after_tab_id=after_tab_id,
                parent_tab_id=parent_tab_id or None,
                host_must_be_open=bool(parent_tab_id),
                session_mode=session_mode,
            )
    except WorkspaceClosedError:
        return ApiFailResponse(message="The requested workspace is no longer open.", status_code=409)
    await broadcast_tabs_changed(_connection_to_skip(ping_caller))
    return await _list_response(tab.project_id, created=created)


_action_registry.register(
    action_name="new_tab",
    function_name="new_tab",
    handler=_http_new_tab,
    methods="post",
    types=["tab"],
)


async def _http_list(cls, project: str | None = None):
    """GET /graph/tab/list?project=<id> — the deterministic, fully-resolved,
    ordered render list for one exact project scope (empty project = Global)."""
    return await _list_response(project)


_action_registry.register(
    action_name="list",
    function_name="list",
    handler=_http_list,
    methods="get",
    types=["tab"],
)


async def _http_list_all(cls):
    """GET /graph/tab/list_all — EVERY visible Tab (any kind, ALL projects), fully
    resolved, in global order.

    A scoped ``list`` returns exactly one project or the Global scope, so neither
    gives the global picture that the developer
    sessions view (``/dev``) and the footer projects-chip need. This is the single
    unscoped projection (via the ``tab`` action, refreshed on the ``tabs_changed``
    ping) that replaces the old reactive ``tab?visible=true`` entity query.

    Every open page refetches it on the same ping, at the same moment: requests of one tab-change generation
    share ONE computation."""
    global _LIST_ALL_INFLIGHT
    from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

    inflight = _LIST_ALL_INFLIGHT
    if inflight is None or inflight[0] != _TABS_GENERATION or inflight[1].done():
        future = asyncio.ensure_future(_compute_list_all())
        inflight = _LIST_ALL_INFLIGHT = (_TABS_GENERATION, future)

        def _forget(done: asyncio.Future) -> None:
            global _LIST_ALL_INFLIGHT
            if _LIST_ALL_INFLIGHT is not None and _LIST_ALL_INFLIGHT[1] is done:
                _LIST_ALL_INFLIGHT = None

        future.add_done_callback(_forget)
    # Shielded: one page going away must not cancel the list the others wait for.
    return ApiSuccessResponse(data=await asyncio.shield(inflight[1]))


async def _resolved_rows(tabs: list[Tab], target_map: dict) -> dict:
    """``tabs`` as the client reads them: project, status and target fields filled in. A row the client
    already holds is overwritten by this answer, so every list that returns rows goes through here."""
    remote_target_map = await _load_remote_targets(tabs, target_map)
    await _resolve_tab_projects(tabs, remote_target_map)
    await _populate_tab_statuses(tabs, target_map)
    _populate_tab_target_fields(tabs, remote_target_map)
    return {"tabs": [_serialize_row(t) for t in tabs]}


async def _compute_list_all() -> dict:
    return await _resolved_rows(*await _visible_tabs_sorted_with_targets())


_action_registry.register(
    action_name="list_all",
    function_name="list_all",
    handler=_http_list_all,
    methods="get",
    types=["tab"],
)


async def _http_history(cls, limit: int):
    """GET /graph/tab/history?limit=<n> — the tabs last used, newest first, open and closed alike.

    A closed tab keeps its row (``visible=false``), so the list needs nothing stored beside it. Top-level tabs
    only: a tab nested in a workspace is reached through its parent. A session or terminal that no longer
    exists is left out — there is nothing to open."""
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415
    from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

    limit = max(1, min(int(limit), 200))
    tabs = await Tab.get_all(
        QueryFilter(
            match=ExpressionNode(
                op=QueryOp.AND,
                operands=[
                    ExpressionNode(op=QueryOp.IS_NOT_NULL, operands=["last_active_at"]),
                    ExpressionNode(op=QueryOp.IS_NULL, operands=["parent_tab_id"]),
                    ExpressionNode(op=QueryOp.IS_NULL, operands=["folded_into_tab_id"]),
                ],
            ),
            order_by=[{"last_active_at": "desc"}, {"id": "asc"}],
            # Room for the rows dropped below, so one read fills the list.
            limit=limit * 2,
        )
    )
    targets, verified = await _load_status_targets(tabs)
    rows = [tab for tab in tabs if tab.pointer and not _target_is_gone(tab, targets, verified)]
    return ApiSuccessResponse(data=await _resolved_rows(rows[:limit], targets))


_action_registry.register(
    action_name="history",
    function_name="history",
    handler=_http_history,
    methods="get",
    types=["tab"],
)


async def _http_order(
    cls,
    reorder_tab_id: str,
    after_tab_id: str | None = None,
    before_tab_id: str | None = None,
    project: str | None = None,
):
    """POST /graph/tab/order — drag-drop commit. Splices ``reorder_tab_id`` into
    the drop-gap within the GLOBAL order, persists only changed rows (no-op ⇒ no
    write/broadcast), and returns the updated project-filtered list."""
    tabs = await _visible_tabs_sorted()
    by_id = {t.id: t for t in tabs}
    if reorder_tab_id in by_id:
        order_ids = [t.id for t in tabs]
        new_order = compute_reorder(order_ids, reorder_tab_id, after_tab_id, before_tab_id)
        if await _persist_global_order(new_order, by_id):
            await broadcast_tabs_changed()
    return await _list_response(project)


_action_registry.register(
    action_name="order",
    function_name="order",
    handler=_http_order,
    methods="post",
    types=["tab"],
)


async def _http_move_out(
    self: Tab,
    after_tab_id: str | None = None,
    before_tab_id: str | None = None,
    ping_caller: bool = True,
    cause: Any = None,
):
    """POST /graph/tab/<id>/move_out — a nested tab dropped on the global strip: it becomes
    a top-level tab in that drop-gap. ``tab_id`` names the top-level tab, which is the
    already-open one when the content had its own."""
    from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

    with caused_by(cause):
        own = await _move_out(self, after_tab_id) if self.parent_tab_id else self
    visible = await _visible_in_order()
    order = compute_reorder([t.id for t in visible], own.id, after_tab_id, before_tab_id)
    await _persist_global_order(order, {t.id: t for t in visible})
    await broadcast_tabs_changed(_connection_to_skip(ping_caller))
    return ApiSuccessResponse(data={"tab_id": own.id})


_action_registry.register(
    action_name="move_out",
    function_name="move_out",
    handler=_http_move_out,
    methods="post",
    types=["tab"],
)


# In-flight background teardowns keyed by tab id. Serves two purposes: the
# strong reference that keeps each fire-and-forget task alive until done, and
# the reopen-race guard — ``ensure_tab`` awaits a pending teardown for the same
# deterministic tab id before re-showing the row, so a fast close→reopen can't
# resurrect a tab whose shell/worker is still being torn down under it.
_PENDING_TEARDOWNS: dict[str, asyncio.Task] = {}


async def _teardown_done(tab_id: str) -> None:
    pending = _PENDING_TEARDOWNS.get(tab_id)
    if pending is not None:
        with contextlib.suppress(Exception):
            await pending


async def drain_pending_teardowns() -> None:
    """Await every in-flight tab teardown (test hook — keeps event loops clean)."""
    await asyncio.gather(*_PENDING_TEARDOWNS.values(), return_exceptions=True)


class TabRuntime(DataSpec):
    tab_id: str
    name: str
    generation: str
    #: Real work is happening now, so closing asks first. False: alive but idle.
    working: bool


async def _has_active_work(target: Entity) -> bool:
    """An agent session by its saved status; a plain terminal by the command it is running."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.session_status import has_active_work
    from flow_sdk.builtin.shell import Shell

    if isinstance(target, AgenticProcess):
        return has_active_work(target.status)
    return isinstance(target, Shell) and await target.running() is not None


async def _runtime_generation(tab: Tab, target: Entity) -> str | None:
    """Identify the live execution, independently of tab visibility and session name."""
    from hashlib import sha256

    from flow_sdk.builtin.agentic_process import agentic_process as ap
    from flow_sdk.builtin.agentic_process import worker_identity
    from flow_sdk.builtin.agentic_process.session_status import READY_BACKGROUND, family, has_worker
    from flow_sdk.builtin.shell import Shell

    if not callable(getattr(target, "teardown_for_tab", None)):
        return None
    parts = [target.type, target.id, tab.workspace_revision]
    shell = target if isinstance(target, Shell) else None
    if isinstance(target, ap.AgenticProcess):
        shell = await Shell.get_by_id(target.shell_id) if target.shell_id else None
        pid = ap.prompt_worker_pid(target.id)
        running = (
            ap.prompt_worker_active(target.id) or ap.prompt_worker_has_background_work(target.id)
            or ap.prompt_task_active(target.id) or has_worker(target.status, pty_mode=target.pty_mode, resting=target.resting)
            or target.status == READY_BACKGROUND or family(target.status) == "waiting"
        )
        if not running and not (shell and shell.is_alive):
            return None
        # During admission no pid exists yet. Bind the decision to that specific
        # admission or worker, never to a subsequent turn in the same session.
        owner = ap._PROMPT_WORKERS.get(target.id) or ap._PROMPT_ADMISSIONS.get(target.id)
        parts.extend((target.session_id, target.worker_proc, id(owner), worker_identity.identify(pid) if pid else None))
    if shell:
        if shell.is_alive:
            node = shell.compute_node
            pid = node.compute_provider.get_pty_shell_pid(node.node_provider_id, shell.id)
            parts.extend((shell.id, worker_identity.identify(pid) if pid else None))
        elif shell is target:
            return None
    return sha256(_json.dumps(parts, sort_keys=True).encode()).hexdigest()


async def _closing_tabs(tab_ids: list[str]) -> list[Tab]:
    """Resolve the complete visible set, including children enumerated by Close All."""
    rows = await _tabs_matching_ids("id", set(tab_ids))
    roots = {row.id: row for row in rows if row.visible}
    children = await _tabs_matching_ids("parent_tab_id", set(roots))
    return _in_tab_order([*roots.values(), *(row for row in children if row.visible and row.id not in roots)])


async def _hide_group(tabs: list[Tab]) -> None:
    ids = {tab.id for tab in tabs}
    for tab in tabs:
        fields = {"visible": False, "closed_with_parent": tab.parent_tab_id in ids}
        if tab.target_type == EntityType.AGENTIC_PROCESS:
            fields["workspace_revision"] = tab.workspace_revision + 1
        await Tab._db.update_existing_data_fields(tab.id, tab.type, fields)
    await _forget_folded_children(ids)


async def _dismiss_closed_sessions(tabs: list[Tab]) -> None:
    """Closing its tab is the person's "done with this": the session leaves "Needs you" until its
    status next changes. A confirmed stop is not listed here: ending the session takes it off."""
    for tab in tabs:
        if tab.target_type != EntityType.AGENTIC_PROCESS:
            continue
        try:
            target = await tab._target_entity()
            if target is not None and target.needs_you:
                await target.http_dismiss()
        except Exception:  # the tab is already closed; a failed dismiss must not fail the close
            logger.warning("Could not dismiss the session of closed tab %s", tab.id, exc_info=True)


async def _running_targets(tabs: list[Tab]) -> list[tuple[Tab, Entity, str]]:
    """The tabs whose runtime is alive, each with its target and generation."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry

    running = []
    for tab in tabs:
        cls = SchemaRegistry.get_entity_cls(tab.target_type) if tab.target_type else None
        if not getattr(cls, "teardown_for_tab", None):
            continue
        target = await tab._target_entity()
        generation = await _runtime_generation(tab, target) if target else None
        if generation:
            running.append((tab, target, generation))
    return running


async def _http_close_preview(cls, tab_ids: list[str]):
    from flow_sdk.responses.response import ApiSuccessResponse

    running = [
        TabRuntime(
            tab_id=tab.id, name=tab.name or target.name or target.type, generation=generation,
            working=await _has_active_work(target),
        )
        for tab, target, generation in await _running_targets(await _closing_tabs(tab_ids))
    ]
    return ApiSuccessResponse(data={"running": [entry.model_dump() for entry in running]})


_action_registry.register(
    action_name="close_preview", function_name="close_preview", handler=_http_close_preview,
    methods="post", types=["tab"],
)


async def _http_close(self: Tab, disposition: str = "hide", confirmed: dict[str, str] | None = None):
    return await _http_close_many(Tab, [self.id], self.project_id, disposition, confirmed)


def _schedule_teardown(tab: Tab, generation: str) -> None:
    """Stop only the confirmed runtime, after the hide transaction succeeded."""
    tab_id = tab.id
    task = asyncio.create_task(tab._dispatch_teardown(generation), name=f"tab-teardown:{tab_id}")
    _PENDING_TEARDOWNS[tab_id] = task

    def _done(t: asyncio.Task) -> None:
        _PENDING_TEARDOWNS.pop(tab_id, None)
        if not t.cancelled() and t.exception() is not None:
            logger.warning("tab teardown failed for %s", tab_id, exc_info=t.exception())

    task.add_done_callback(_done)


_action_registry.register(
    action_name="close",
    function_name="close",
    handler=_http_close,
    methods="post",
    types=["tab"],
)


async def _http_close_many(
    cls,
    tab_ids: list[str],
    project: str | None = None,
    disposition: str = "hide",
    confirmed: dict[str, str] | None = None,
):
    """Hide a group atomically. Only individually confirmed generations may stop."""
    from flow_sdk.responses.response import ApiFailResponse

    if disposition not in ("hide", "stop") or (disposition == "stop") != bool(confirmed):
        return ApiFailResponse(message="Choose hide or confirm the sessions to stop.", status_code=400)

    async with Tab._db.write_transaction():
        closing = await _closing_tabs(tab_ids)
        if confirmed:
            current = {tab.id: generation for tab, _, generation in await _running_targets(closing)}
            if any(key not in current or current[key] != value for key, value in confirmed.items()):
                return ApiFailResponse(message="The running sessions changed. Review them again.", status_code=409)
        await _hide_group(closing)

        async def publish() -> None:
            for tab in closing:
                if confirmed and tab.id in confirmed:
                    _schedule_teardown(tab, confirmed[tab.id])
            await broadcast_tabs_changed()
            await _dismiss_closed_sessions([tab for tab in closing if not (confirmed and tab.id in confirmed)])

        if closing:
            await Tab._db.after_commit(publish)
    return await _list_response(project)


_action_registry.register(
    action_name="close_many",
    function_name="close_many",
    handler=_http_close_many,
    methods="post",
    types=["tab"],
)


async def _http_rename(self: Tab):
    """POST /graph/tab/<id>/rename {name} — rename then return the updated list."""
    from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

    request_info = get_current_request_info()
    body = (await request_info.get_post_data() if request_info is not None else {}) or {}
    name = body.get("name") or ""
    await self.rename(name)
    await broadcast_tabs_changed()
    return await _list_response(self.project_id)


_action_registry.register(
    action_name="rename",
    function_name="rename",
    handler=_http_rename,
    methods="post",
    types=["tab"],
)


async def _http_set_name(self: Tab, ping_caller: bool = True):
    """POST /graph/tab/<id>/set_name {name} — set ONLY the Tab label, no entity
    reflect and no ``auto_rename`` change.

    This is the PTY auto-title mirror (OSC title → chip): the active panel already
    saved the live name onto its Shell/AgenticProcess; this keeps the durable
    ``Tab.name`` in step so the chip stays correct once it goes inactive. It must
    NOT route through ``rename`` — that pins ``auto_rename=False`` on the target and
    would stop all future auto-titles."""
    from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

    request_info = get_current_request_info()
    body = (await request_info.get_post_data() if request_info is not None else {}) or {}
    name = body.get("name") or ""
    before = self.name
    await self.set_label(name)
    if self.name != before:
        await broadcast_tabs_changed(_connection_to_skip(ping_caller))
    return await _list_response(self.project_id)


_action_registry.register(
    action_name="set_name",
    function_name="set_name",
    handler=_http_set_name,
    methods="post",
    types=["tab"],
)
