"""Shared search-result filter helpers.

Used by both ``/api/v1/search`` (server/routes/search.py) and
``/fs-records/search`` (builtin/faas/fs_records_actions.py) so the two
surfaces apply identical post-FTS filtering. Without this, parameters the
UI sends (scope, include_system, parent_path, vault_root, tags) are
silently dropped by ``/fs-records/search``.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace

SCOPED_RECORD_TYPES: frozenset[str] = frozenset({
    "skill", "subagent", "markdown", "chart", "task",
    "claude_hook", "claude_rules", "claude_memory", "claude_md",
    "claude_session", "codex_session", "command", "spec",
    "plan", "prompt",
    "micro_app",  # an app with no scope is a nano-app: one page somebody opened, in no list of installed apps
})

# Scopes matched by ``project_id`` (i.e. that carry a project). System rows
# carry the system project's id, so selecting that project surfaces them just
# like ordinary project rows. Single source of truth for both the in-memory
# predicate (``apply_scope_filter``) and the SQL clause (``_scope_sql_clause``)
# and mirrored by the frontend ``PROJECT_LIKE_SCOPES`` (ui/src/lib/scope-filter.ts).
PROJECT_LIKE_SCOPES: frozenset[str] = frozenset({"project", "system"})


@dataclass(frozen=True)
class ScopeFilter:
    """Single source of truth for "which records does the user want".

    The wire fields mirror the frontend ``ScopeFilter`` in
    ``ui/src/components/assets/assetFilter.ts``.

    Fields:
      - ``user``     — include user-scope records.
      - ``projects`` — Project entity ids to include; empty = no projects.
      - ``record_projects`` — ids accepted when matching persisted
        ``record.project_id`` values. During the transition this includes the
        entity id and the legacy uuid5(project:<cwd>) id.
      - ``project_roots`` — backend-only ``(project_id, cwd)`` pairs used by
        scan/index paths that already resolved the all-project list and should
        not re-query or materialize Project rows just to build FS roots.
      - ``deps``     — widen ``projects`` to each project's dependency closure
        (flow.json, transitive). ``resolve_project_scope`` expands it: provider
        Projects join ``projects``/``record_projects``, and every dependency
        folder lands in ``dependency_roots``.
      - ``dependency_roots`` — backend-only folder paths; a row whose
        ``asset_ref`` lies under one is in scope whatever its stamp (a plain,
        non-Project dependency folder indexes as user scope).
      - ``user_excluded_roots`` — backend-only: every plain (non-Project)
        dependency folder of any project. Its rows index as user scope, but they
        belong to the project depending on them, so "Mine" (``user``) leaves them
        out; they show under that project's Dependencies.

    Wire format on the URL:  ``?user=true&projects=A,B[&deps=true]``
    """

    user: bool = True
    projects: tuple[str, ...] = field(default_factory=tuple)
    record_projects: tuple[str, ...] = field(default_factory=tuple)
    project_roots: tuple[tuple[str, str], ...] = field(default_factory=tuple)
    deps: bool = False
    dependency_roots: tuple[str, ...] = field(default_factory=tuple)
    user_excluded_roots: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_query_params(cls, params) -> "ScopeFilter":
        """Build from a Starlette / FastAPI ``request.query_params`` (or dict-like).

        Tolerates either string keys or already-typed dict entries. Missing
        ``user`` defaults to True; missing ``projects`` defaults to empty.
        """
        user_raw = (
            params.get("user")
            if hasattr(params, "get")
            else params.get("user", None)  # type: ignore[union-attr]
        )
        if user_raw is None:
            user = True
        else:
            user = str(user_raw).strip().lower() in ("true", "1", "yes")
        projects_raw = (
            params.get("projects") if hasattr(params, "get") else params.get("projects", "")
        ) or ""
        projects = tuple(p.strip() for p in str(projects_raw).split(",") if p.strip())
        deps = str(params.get("deps") or "").strip().lower() in ("true", "1", "yes")
        return cls(user=user, projects=projects, deps=deps)

    def to_query_dict(self) -> dict[str, str]:
        """Inverse of ``from_query_params`` for outbound URLs."""
        out = {
            "user": "true" if self.user else "false",
            "projects": ",".join(self.projects),
        }
        if self.deps:
            out["deps"] = "true"
        return out


def _dedupe(values) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in values:
        value = str(raw or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        out.append(value)
    return tuple(out)


def _dedupe_pairs(values) -> tuple[tuple[str, str], ...]:
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for raw_key, raw_value in values:
        key = str(raw_key or "").strip()
        value = str(raw_value or "").strip()
        if not key or not value or key in seen:
            continue
        seen.add(key)
        out.append((key, value))
    return tuple(out)


def scope_record_project_ids(sf: "ScopeFilter | None") -> tuple[str, ...]:
    """Project ids to compare against persisted record ``project_id`` fields."""
    if sf is None:
        return tuple()
    return _dedupe((*sf.projects, *sf.record_projects))


def under_dependency_root(asset_ref: object, roots: tuple[str, ...]) -> bool:
    """True when ``asset_ref`` is one of ``roots`` or lies beneath one.

    The Python twin of the ``dependency_roots`` branch of ``_scope_sql_clause``."""
    from flow_sdk.fs_store.path_utils import is_path_under  # noqa: PLC0415

    ref = str(asset_ref or "")
    return bool(ref) and any(is_path_under(ref, root) for root in roots)


def apply_scope_filter(entities: list, sf: "ScopeFilter | None") -> list:
    """Filter entities by the unified ``ScopeFilter``.

    Predicate (uniform across all surfaces — search, fs-records, indexer):

      - ``scope == 'user'``    → keep iff ``sf.user``.
      - ``scope in ('project', 'system')`` → keep iff ``project_id`` is in
        ``sf.projects`` or ``sf.record_projects``. (System rows carry the
        system project's id, so selecting that project surfaces them; they
        stay hidden under any other scope.)
      - ``scope == ''``        → keep (unscoped record types like ``project``
        itself live here; they exist outside the user/project axis and the
        filter has nothing to say about them).

    Passing ``None`` returns entities unchanged — the canonical "no filter
    applied" path (used by code paths that pre-date the filter or want to
    explicitly opt out).
    """
    if sf is None:
        return entities
    pid_set = set(scope_record_project_ids(sf))

    # Record types that ALWAYS have a scope (user/project). Empty scope on
    # one of these means the record skipped the scope-stamp path (a bug, not
    # an exemption) — drop it under an explicit ScopeFilter so search doesn't
    # leak half-classified rows.
    def _keep(e) -> bool:
        ref = getattr(e, "asset_ref", None)
        if sf.dependency_roots and under_dependency_root(ref, sf.dependency_roots):
            return True
        s = (getattr(e, "scope", None) or "")
        if s == "user":
            return sf.user and not under_dependency_root(ref, sf.user_excluded_roots)
        if s in PROJECT_LIKE_SCOPES:
            pid = getattr(e, "project_id", None) or ""
            return pid in pid_set
        # Empty scope on a normally-scoped type = drop. Other unscoped types
        # (e.g. 'project' itself) keep through.
        etype = str(getattr(e, "type", "") or "")
        if etype in SCOPED_RECORD_TYPES:
            return False
        return True

    return [e for e in entities if _keep(e)]


async def resolve_project_scope(
    sf: "ScopeFilter | None",
    *,
    create_missing: bool = False,
) -> "ScopeFilter | None":
    """Resolve project tokens to entity ids and record-match ids.

    System projects (e.g. ``@flowpad_assistant``) are referenced by their
    stable uname in URLs/footer, but records are stamped with the project's
    entity id — the indexer resolves the same way via
    ``lookup_project_id_by_uname``. Resolving here keeps the scope match
    symmetric with the stamp across every search surface.

    Compatibility: older fs-record rows may carry the derived
    uuid5(project:<cwd>) value in ``project_id``. ``projects`` is normalized to
    real Project entity ids; ``record_projects`` carries both the entity ids
    and derived ids so row filters still match existing records.
    """
    if sf is not None and sf.user and not sf.user_excluded_roots:
        excluded = await plain_dependency_roots()
        if excluded:
            sf = replace(sf, user_excluded_roots=excluded)
    if sf is None or not sf.projects:
        return sf
    if sf.record_projects:
        return sf
    from flow_sdk.api.api_types.identifier import is_valid_uuid  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.fs_store.indexer.roots import lookup_project_id_by_uname  # noqa: PLC0415
    from flow_sdk.fs_store.operations.all_projects import (  # noqa: PLC0415
        get_cached_projects,
        get_known_projects,
    )

    def _build_maps(projects):
        by_id = {str(p.id): p for p in projects if getattr(p, "id", None)}
        by_record_id: dict[str, Project] = {}
        for proj in projects:
            candidates = [
                getattr(proj, "project_id", None),
                Project.derive_id_for_path(getattr(proj, "fs_storage_mount_path", None)),
            ]
            for candidate in candidates:
                key = str(candidate or "").strip()
                if key and key not in by_record_id:
                    by_record_id[key] = proj
        return by_id, by_record_id

    # Cached entity-table read — no all-rows DB hit per request, no FS scan.
    projects = await get_cached_projects()
    by_id, by_record_id = _build_maps(projects)

    normalized_tokens: list[str] = []
    needs_project_infos = False
    for tok in sf.projects:
        token = str(tok or "").strip()
        if not token:
            continue
        if not is_valid_uuid(token):
            token = lookup_project_id_by_uname(token[1:] if token.startswith("@") else token) or token
        normalized_tokens.append(token)
        if token in by_record_id and token not in by_id:
            needs_project_infos = True

    # A token that matches no known project → the cache may be stale (a
    # freshly-created project). Force ONE refresh from the entity table and
    # rebuild the maps. Known tokens never reach here, so steady state stays a
    # pure in-memory hit; only a genuinely new/unknown id pays a DB read.
    if any(t not in by_id and t not in by_record_id for t in normalized_tokens):
        projects = await get_cached_projects(force=True)
        by_id, by_record_id = _build_maps(projects)
        needs_project_infos = any(
            t in by_record_id and t not in by_id for t in normalized_tokens
        )

    info_by_id = {}
    info_by_record_id = {}
    if needs_project_infos:
        # Scope resolution is a READ — always use the entity-table GET (no FS
        # scan, no writes). The FETCH (get_all_projects) lives on the footer
        # picker only. Enrichment only ever resolves KNOWN entities, and the
        # by_id/by_record_id fallback below covers any id the GET map misses.
        project_infos = await get_known_projects()
        info_by_id = {str(info.project_id): info for info in project_infos if info.project_id}
        for info in project_infos:
            candidates = [
                info.record_project_id,
                Project.derive_id_for_path(info.cwd),
            ]
            for candidate in candidates:
                key = str(candidate or "").strip()
                if key and key not in info_by_record_id:
                    info_by_record_id[key] = info

    entity_ids: list[str] = []
    record_ids: list[str] = []
    project_roots: list[tuple[str, str]] = []

    def add_project_info(info) -> None:
        pid = str(getattr(info, "project_id", "") or "").strip()
        if pid:
            entity_ids.append(pid)
            record_ids.append(pid)
            cwd = str(getattr(info, "cwd", "") or "").strip()
            if cwd:
                project_roots.append((pid, cwd))
        record_pid = str(getattr(info, "record_project_id", "") or "").strip()
        if record_pid:
            record_ids.append(record_pid)
        derived = Project.derive_id_for_path(getattr(info, "cwd", None))
        if derived:
            record_ids.append(derived)

    def add_project(proj) -> None:
        pid = str(getattr(proj, "id", "") or "").strip()
        if pid:
            entity_ids.append(pid)
            record_ids.append(pid)
            mount = str(getattr(proj, "fs_storage_mount_path", "") or "").strip()
            if mount:
                project_roots.append((pid, mount))
        legacy_pid = str(getattr(proj, "project_id", "") or "").strip()
        if legacy_pid:
            record_ids.append(legacy_pid)
        derived = Project.derive_id_for_path(getattr(proj, "fs_storage_mount_path", None))
        if derived:
            record_ids.append(derived)

    for token in normalized_tokens:
        info = info_by_id.get(token)
        if info is not None:
            add_project_info(info)
            continue

        info = info_by_record_id.get(token)
        if info is not None:
            add_project_info(info)
            record_ids.append(token)
            continue

        proj = by_id.get(token)
        if proj is not None:
            add_project(proj)
            continue

        proj = by_record_id.get(token)
        if proj is not None:
            add_project(proj)
            record_ids.append(token)
            continue

        # Unknown token: preserve it so callers get existing 404 / empty-match
        # behavior, and so non-Project-scoped custom ids keep matching rows.
        entity_ids.append(token)
        record_ids.append(token)

    dependency_roots: list[str] = []
    if sf.deps:
        # The same walk the asset menu does (``build_asset_menu``): every context
        # folder of a project in scope is a dependency root, and one that is itself
        # a Project contributes that Project's id (its rows carry it) and, in turn,
        # its own context folders. Breadth-first with a visited set, so a cycle or
        # a diamond costs one visit; the root's links are usually already the
        # flattened closure, and the recursion covers a dependency linked later.
        from flow_sdk.builtin.project import mount_key  # noqa: PLC0415

        async def _links_of(proj) -> list[dict]:
            # The links are read off a FRESH row: the cached list only has to
            # name which project sits at which mount, and must not decide the
            # closure — a link written by another process never reaches it.
            fresh = await Project.get_by_id(str(proj.id))
            return getattr(fresh or proj, "context_dir_infos", None) or []

        by_mount = {mount_key(getattr(p, "fs_storage_mount_path", None)): p for p in projects}
        frontier = deque(by_id[pid] for pid in _dedupe(entity_ids) if pid in by_id)
        seen_projects = {str(p.id) for p in frontier}
        seen_roots: set[str] = set()
        while frontier:
            proj = frontier.popleft()
            for info in await _links_of(proj):
                root = mount_key(info.get("path"))
                if not root or root in seen_roots:
                    continue
                seen_roots.add(root)
                dependency_roots.append(root)
                provider = by_mount.get(root)
                if provider is not None and str(provider.id) not in seen_projects:
                    seen_projects.add(str(provider.id))
                    add_project(provider)
                    frontier.append(provider)

    resolved_projects = _dedupe(entity_ids)
    resolved_records = _dedupe(record_ids)
    resolved_roots = _dedupe_pairs((*sf.project_roots, *project_roots))
    resolved_dependency_roots = _dedupe((*sf.dependency_roots, *dependency_roots))
    if (
        resolved_projects == sf.projects
        and resolved_records == sf.record_projects
        and resolved_roots == sf.project_roots
        and resolved_dependency_roots == sf.dependency_roots
    ):
        return sf
    return replace(
        sf,
        projects=resolved_projects,
        record_projects=resolved_records,
        project_roots=resolved_roots,
        dependency_roots=resolved_dependency_roots,
    )


# (cached project list it was computed from, its plain dependency roots)
_PLAIN_ROOTS_MEMO: "tuple[list, tuple[str, ...]] | None" = None


async def plain_dependency_roots() -> tuple[str, ...]:
    """Every context folder of any project that no Project mount contains.

    A folder that IS a Project (or lies inside one) indexes as that project's
    content; only these plain folders index as user scope while belonging to the
    project that depends on them. Computed once per cached project list — the
    cache's own invalidation (a project created, a dependency link changed)
    yields a new list and so a recompute; no DB or FS walk."""
    global _PLAIN_ROOTS_MEMO
    from flow_sdk.builtin.project import mount_key  # noqa: PLC0415
    from flow_sdk.fs_store.operations.all_projects import get_cached_projects  # noqa: PLC0415
    from flow_sdk.fs_store.path_utils import is_path_under  # noqa: PLC0415

    projects = await get_cached_projects()
    if _PLAIN_ROOTS_MEMO is not None and _PLAIN_ROOTS_MEMO[0] is projects:
        return _PLAIN_ROOTS_MEMO[1]
    mounts = [m for m in (mount_key(getattr(p, "fs_storage_mount_path", None)) for p in projects) if m]
    roots: list[str] = []
    for proj in projects:
        for info in getattr(proj, "context_dir_infos", None) or []:
            root = mount_key(info.get("path"))
            if root and not any(is_path_under(root, m) for m in mounts):
                roots.append(root)
    _PLAIN_ROOTS_MEMO = (projects, _dedupe(roots))
    return _PLAIN_ROOTS_MEMO[1]


def apply_folder_filter(entities: list, parent_path: str | None, vault_root: str | None) -> list:
    """Filter entities by parent_path (exact) and/or vault_root (exact)."""
    if not parent_path and not vault_root:
        return entities
    filtered = entities
    if parent_path:
        filtered = [e for e in filtered if (getattr(e, "parent_path", None) or "") == parent_path]
    if vault_root:
        filtered = [e for e in filtered if (getattr(e, "vault_root", None) or "") == vault_root]
    return filtered


def _parent_type_of(entity) -> str:
    """The TYPE half of an entity's ``parent_type_id`` (``"<type>-<uuid>"``).

    Empty string when unparented. A malformed pointer (a bare uuid, say) yields
    its first hyphen-delimited segment, which is not a registered type name — so
    it fails the browseable lookup and counts as "no asset parent". Callers must
    therefore only ever TEST this against the type registry, never trust it as a
    type on its own. The SQL twin in ``count_nested_entities_by_type`` splits the
    same way, so both tiers classify a malformed pointer identically.
    """
    ptid = getattr(entity, "parent_type_id", None) or ""
    head, sep, _rest = ptid.partition("-")
    return head if sep else ""


def apply_containment_filter(
    entities: list,
    top_level: bool = False,
    parent_type_id: str | None = None,
) -> list:
    """Filter by CONTAINMENT — the ``parent_type_id`` pointer, not location.

    Two opposite selections over the same edge:

    * ``top_level`` drops any entity nested inside another entity that HAS ITS
      OWN asset-tree root (``TypeInfo.browseable_by is not None``), because the
      child is already reachable there. An asset parented to a *project* stays:
      ``project`` is not browseable, so its children have nowhere else to show.
      This is what stops an Agent's own copy of an Mcp/Skill (a deliberate
      self-contained copy, see ``Agent.add_mcp``) from rendering as a duplicate
      top-level row next to the project-level asset it was copied from.
    * ``parent_type_id`` keeps only the direct children of one entity — the
      other half of the same edge, used to fill those nested rows in.

    Parentage rides on the pointer, never on the path: ``repo_assets_fn`` is
    explicit that location does not imply parentage.
    """
    if not top_level and not parent_type_id:
        return entities
    filtered = entities
    if parent_type_id:
        filtered = [e for e in filtered if (getattr(e, "parent_type_id", None) or "") == parent_type_id]
    if top_level:
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        # Resolved once per call, not per entity: a listing page is up to a few
        # hundred rows over a handful of distinct parent types.
        browseable: dict[str, bool] = {}

        def _nested(entity) -> bool:
            ptype = _parent_type_of(entity)
            if not ptype:
                return False
            if ptype not in browseable:
                browseable[ptype] = SchemaRegistry.browseable_by(ptype) is not None
            return browseable[ptype]

        filtered = [e for e in filtered if not _nested(e)]
    return filtered


def apply_system_filter(
    entities: list,
    include_system: bool,
    scoped_project_ids: "tuple[str, ...] | set[str] | None" = None,
) -> list:
    """Drop system-project entities unless the caller opted in.

    A system entity is *kept* when its project is explicitly in scope
    (``scoped_project_ids``), so the listing path matches the count path: the
    scope clause already counts system rows whose ``project_id`` is selected,
    and this keeps them in the rendered list too. Everything else system-tagged
    is still dropped unless ``include_system``.
    """
    if include_system:
        return entities
    scoped = set(scoped_project_ids or ())
    return [
        e
        for e in entities
        if not getattr(e, "system", False)
        or (getattr(e, "project_id", None) or "") in scoped
    ]


def wanted_tags(raw: str | None) -> list[str]:
    """The ``tags`` query parameter (a comma list a person typed) as valid tag names."""
    from flow_sdk.tags.grammar import to_tags  # noqa: PLC0415

    return to_tags(raw or "")


def apply_tag_filter(entities: list, tag_list: list[str]) -> list:
    """Keep entities carrying EVERY wanted tag — itself or a tag under it (``crm`` finds ``crm.lead``)."""
    return [e for e in entities if all(e.has_tag(want) for want in tag_list)] if tag_list else entities


def apply_any_tag_filter(entities: list, tag_list: list[str]) -> list:
    """Keep entities carrying ANY wanted tag — itself or a tag under it. A ticked-tags filter, not a search."""
    return [e for e in entities if any(e.has_tag(want) for want in tag_list)] if tag_list else entities


def stored_record_types(names: list[str]) -> list[str]:
    """The stored types whose rows the named types show: a view (``TypeInfo.view_of``) names another type's rows."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    views = {info.type_name: info.view_of.type for info in SchemaRegistry.views()}
    return list(dict.fromkeys(views.get(name, name) for name in names))


def apply_shown_type_filter(entities: list, names: list[str]) -> list:
    """Keep the entities shown as one of ``names``."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    return [e for e in entities if SchemaRegistry.shown_type(e.type or e.get_type(), e) in names]
