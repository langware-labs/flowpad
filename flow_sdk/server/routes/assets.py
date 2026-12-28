"""Assets route — type catalog and folder-prefix entity lookup.

Endpoints:
- ``GET /api/v1/assets/types``    — registered user-asset entity types.
- ``GET /api/v1/assets/shown-types`` — the rows shown as another type than their own, or with an icon of their own.
- ``GET /api/v1/assets/nano-app`` — the nano-app an .html file is, or null.
- ``GET /api/v1/assets/by-path``  — entities whose ``asset_ref`` lives under
  one or more folders. Thin wrapper over ``Entity.assets_by_path``.
- ``GET /api/v1/assets/resolve``  — THE path → asset resolver: type, id,
  layout, editor and the row (indexed on a miss). 404 when not an asset.
- ``GET /api/v1/assets/entity``   — exact ``asset_ref`` → row, else the
  containing folder asset; ``null`` when nothing owns the path. Never indexes.
"""

import asyncio
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

router = APIRouter()


async def _markdown_vaults() -> list[dict]:
    """Enumerate markdown vault roots for the Wiki folder tree.

    Each entry carries (typeid, relPath, absPath, label, scope, project_id)
    so the UI can filter vaults against the active scope/project filter the
    same way records are filtered. typeid is always `compute_node-@local` —
    every scan root is reachable via the local compute node's VFS.

    A **project** vault is rooted at the project's mount path — the whole
    project — and the menu lists the ``.md`` files in every ``docs``/``doc``
    folder inside it (gitignore-aware, via ``walk_markdown_files``); markdown
    outside a doc folder is not a document.
    The single **user** vault is the user-level ``docs/`` knowledge dir.
    """
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.fs_store.path_utils import indexable_stored_mounts  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    seen: set[str] = set()
    vaults: list[dict] = []

    def _add(abs_path: str, *, scope: str, project_id: str | None,
             record_project_id: str | None, label: str) -> None:
        try:
            resolved = str(Path(abs_path).resolve())
        except OSError:
            return
        if resolved in seen or not Path(resolved).is_dir():
            return
        seen.add(resolved)
        vaults.append({
            "typeid": "compute_node-@local",
            "relPath": resolved.lstrip("/"),
            "label": label,
            "absPath": resolved,
            "scope": scope,
            "project_id": project_id,
            "record_project_id": record_project_id,
        })

    # User vault — the user-level knowledge dir (~/docs).
    user_docs = get_instance_settings().user_docs_dir
    _add(str(user_docs), scope="user", project_id=None,
         record_project_id=None, label="User docs")

    # One vault per project, rooted at the project ROOT (mount path).
    # Stored fields only: this builds no Project, however many there are. A project in a temp
    # folder is not indexed, so it has no documents to list.
    rows = await Project.get_all_rows(["fs_storage_mount_path"])
    indexable = indexable_stored_mounts(row.get("fs_storage_mount_path") for row in rows)
    for row in rows:
        mount = row.get("fs_storage_mount_path")
        if mount not in indexable:
            continue
        name = Path(mount).name or str(mount)
        record_project_id = Project.derive_id_for_path(str(mount))
        entity_id = str(row.get("id") or "") or record_project_id
        _add(str(mount), scope="project", project_id=entity_id,
             record_project_id=record_project_id, label=f"Project docs ({name})")

    # One vault per plain (non-Project) dependency folder. Its documents are no
    # project's own and not the user's, so only the Dependencies scope of a
    # project depending on it lists this vault (and All).
    from flow_sdk.server.search_filters import plain_dependency_roots  # noqa: PLC0415

    for root in await plain_dependency_roots():
        _add(root, scope="dependency", project_id=None, record_project_id=None,
             label=f"Dependency docs ({Path(root).name or root})")

    return vaults


@router.get("/api/v1/assets/types")
async def get_asset_types():
    """Return all record types with a non-null ``browseable_by`` view mode.

    The server can't know the client's current view mode, so it returns every
    browseable type along with its ``browseable_by`` level; the client filters
    by the active mode (cumulative — see ``use-asset-types.ts``).
    """
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    types = [
        {"type_name": "project", "label": "Projects", "icon": None, "creatable": False,
         "browseable_by": "standard"}
    ]
    for type_name in SchemaRegistry.get_all_types():
        ti = SchemaRegistry.get(type_name)
        if ti and ti.browseable_by is not None:
            entry: dict = {
                "type_name": ti.type_name,
                "label": ti.type_name.replace("_", " ").title(),
                "icon": ti.icon,
                "creatable": ti.creatable,
                "browseable_by": ti.browseable_by.value,
            }
            if ti.type_name == "markdown":
                entry["vaults"] = await _markdown_vaults()
            types.append(entry)
    return JSONResponse(content={"status": "SUCCESS", "data": {"types": types}})


@router.get("/api/v1/assets/shown-types")
async def get_shown_types():
    """Every row shown as another type than its own (``TypeInfo.view_of``: a doc with statements), as
    ``{id, type, path, shown_as}``, and every row with an icon of its own, as ``{id, type, path, icon, icon_pack}``.
    Two short lists for the whole app: tabs, crumbs and file rows look a thing up in them, by id or by path, instead
    of each asking."""
    from flow_sdk.db import get_db_driver  # noqa: PLC0415

    db = get_db_driver()
    return JSONResponse(content={
        "status": "SUCCESS", "data": {"shown": await db.list_shown_types(), "icons": await db.list_own_icons()},
    })


@router.get("/api/v1/assets/nano-app")
async def get_nano_app(path: str = Query(..., description="Absolute path of an .html file.")):
    """The nano-app the file is, as ``{typeid, title, icon, icon_pack}``; ``null`` for any other file."""
    from flow_sdk.builtin.file import nano_app_file  # noqa: PLC0415

    found = await nano_app_file(path)
    if found is None:
        return JSONResponse(content={"status": "SUCCESS", "data": None})
    file, app = found
    return JSONResponse(content={"status": "SUCCESS", "data": {
        "typeid": str(file.typeid), "title": app.title or app.name, "icon": app.icon, "icon_pack": app.icon_pack,
    }})


@router.get("/api/v1/assets/markdown-files")
async def list_markdown_files(
    root: str = Query(..., description="Absolute filesystem path of the vault root to walk."),
    under: Optional[str] = Query(default=None, description="A folder relative to root: list only that subtree."),
):
    """Walk a vault root for the ``.md`` files in its doc folders, honoring ``.gitignore``.

    Powers the Markdown asset menu's folder tree. Returns the markdown files
    under ``root`` that sit in a ``docs``/``doc`` folder (relative POSIX paths).
    The
    walk reuses the indexer's gitignore matcher (``_WALK_IGNORED`` fast-path,
    ``.claude/`` force-include, last-match-wins ``.gitignore`` stack).
    """
    from flow_sdk.fs_store.operations.markdown_dirs import walk_markdown_files  # noqa: PLC0415

    root_path = Path(root)
    if not root_path.is_dir():
        return JSONResponse(
            content={"status": "SUCCESS", "data": {"files": []}},
        )
    # A whole-tree walk takes seconds on a big root: off the loop, or every WS message
    # (a terminal's keystrokes included) waits behind it.
    files = await asyncio.to_thread(walk_markdown_files, root_path, under)
    return JSONResponse(content={"status": "SUCCESS", "data": {"files": files}})


@router.get("/api/v1/assets/by-path")
async def list_entities_by_path(
    folder: list[str] = Query(
        ..., description="One or more folder paths; results are union of strict descendants."
    ),
    record_type: Optional[list[str]] = Query(
        default=None, description="Filter to these entity types. Omit for all types."
    ),
    limit: int = Query(default=200, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    include_system: bool = Query(default=False),
):
    """List entities whose ``asset_ref`` lives under any of ``folder``.

    Half-open ``[<dir>/, <dir>0)`` lex range against
    ``json_extract(data, '$.asset_ref')``. The dir itself is **not** included
    — only strict descendants. Multi-folder = union; multi-type = ``IN``.
    """
    from flow_sdk.core.entity.entity_model import Entity, PathQueryOptions  # noqa: PLC0415

    entities = await Entity.assets_by_path(PathQueryOptions(
        search_dirs=list(folder),
        types=list(record_type) if record_type else None,
        include_system=include_system,
        limit=limit,
        offset=offset,
    ))

    return JSONResponse(content={"status": "SUCCESS", "data": {
        "search_dirs": list(folder),
        "types": list(record_type) if record_type else None,
        "entities": [{
            "id": e.id,
            "type": e.type or e.get_type(),
            "name": getattr(e, "name", "") or getattr(e, "uname", "") or "",
            "asset_ref": getattr(e, "asset_ref", "") or "",
            "scope": getattr(e, "scope", "") or "",
            "remote": bool(getattr(e, "remote", False)),
            "modified_at": str(getattr(e, "updated_date", "") or ""),
        } for e in entities],
        "limit": limit,
        "offset": offset,
    }})


@router.get("/api/v1/assets/resolve")
async def resolve_by_path(
    path: str = Query(..., description="Absolute machine path of the asset to resolve."),
):
    """``{type, id, root, body, editor, entity}`` for the asset at ``path``.

    Filesystem identity and layout come from the asset library. The application
    adds an Entity projection when its metadata can be parsed. Malformed
    metadata leaves the document addressable for inspection and repair.
    """
    import yaml

    from flow_sdk.assets import Asset
    from flow_sdk.assets.asset import NotAnAsset
    from flow_sdk.fs_store.resolve import Resolved, ensure_entity

    try:
        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            candidate = Path('/') / candidate
        asset = Asset.from_path(candidate)
    except (NotAnAsset, FileNotFoundError) as reason:
        return JSONResponse(status_code=404, content={"status": "FAIL", "message": str(reason), "data": None})
    resolved = Resolved(asset.typeid.type, asset.typeid.id, asset.path, asset.layout.body,
                        asset.info.editor, layout=asset.layout)
    projection_error = None
    try:
        entity = await ensure_entity(resolved)
        if entity is None:
            projection_error = 'File metadata could not be read.'
    except (ValueError, yaml.YAMLError) as error:
        entity = None
        projection_error = str(error)
    return JSONResponse(content={"status": "SUCCESS", "data": {
        **resolved.to_dict(),
        "entity": entity.model_dump(mode="json") if entity is not None else None,
        **({"entity_error": projection_error} if projection_error else {}),
    }})


@router.get("/api/v1/assets/entity")
async def get_entity_by_path(
    path: str = Query(..., description="Exact asset_ref (file path) of the entity to resolve."),
):
    """The entity row whose ``asset_ref`` equals ``path``, or ``null``.

    Pure DB lookup — no discovery, no indexing (``/assets/resolve`` is the
    indexing counterpart). Exact match first; on a miss a file INSIDE a
    folder-backed asset answers its owning folder entity (deepest ancestor
    ``asset_ref``). ``null`` when no entity owns the path.
    """
    from flow_sdk.core.entity.entity_model import Entity  # noqa: PLC0415

    entity = await Entity.get_by_asset_ref(path, resolve_containing=True)
    return JSONResponse(content={"status": "SUCCESS", "data": (
        entity.model_dump(mode="json") if entity is not None else None
    )})
