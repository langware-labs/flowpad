"""Publish one file-backed asset into its project's hub-hosted repository.

The project's repository on the hub mirrors the project folder: an asset is
pushed there at its project-relative path (``assets/hub_repo_sync.py``), then
registered with ``project/publish_asset``. The hub reads the asset's fields
from the pushed tree itself, and every later push re-syncs it.

Nothing here needs GitHub or makes the project folder a git repository: the
only remote is the hub, reached with the user's hub token.
"""

from __future__ import annotations

import asyncio
from pathlib import Path, PurePosixPath

from flow_sdk.assets.git_publish import (
    AssetPublishCode,
    AssetPublishError,
    AssetPublishResult,
    GitAuthor,
)
from flow_sdk.fs_store.schema_registry import SchemaRegistry
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.utils.git_folder import OnConflict


async def owning_project(entity):
    """The Project that owns a file-backed asset, or None.

    Public because the share orchestrator needs the same answer before it
    publishes — two definitions of "which project is this asset in" would let
    the CLI publish under a different project than the one it gated on.
    """
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    project_id = getattr(entity, "project_id", None) or await entity.effective_project_id()
    if not project_id:
        ancestor = await entity.nearest_ancestor(lambda item: isinstance(item, Project))
        project_id = ancestor.id if ancestor is not None else None
    return await Project.get_one({"id": project_id}) if project_id else None


def _publishes_its_project(asset_type: str) -> bool:
    """An agent runs inside its project: publishing it puts the whole project folder in the hub's repo."""
    return asset_type == "agent"


async def is_edited_here(entity) -> bool:
    """Whether ``entity``'s files are edited in its folder on this computer, though the hub holds a published copy.

    True for an agent in its project's folder, its author's or another member's: a change is made there and reaches
    the hub, and everyone else, when it is published.
    """
    if not getattr(entity, "asset_ref", None) or not _publishes_its_project(entity.get_type()):
        return False
    return _in_project_folder(entity, await owning_project(entity))


def _project_folder(project) -> Path | None:
    """The project's folder on this computer, or None when it was never set up here."""
    mount = Path(getattr(project, "fs_storage_mount_path", None) or "")
    return mount if mount.is_absolute() and mount.is_dir() else None


def _in_project_folder(entity, project) -> bool:
    ref, mount = getattr(entity, "asset_ref", None), _project_folder(project)
    if not ref or mount is None:
        return False
    folder = SchemaRegistry.get(entity.get_type()).storage_root_for(Path(str(ref)))
    return folder.is_dir() and folder.resolve().is_relative_to(mount.resolve())


async def comes_as_files(hub_row: dict, asset_type: str, project, entity=None) -> bool:
    """Whether what *hub_row* announces reaches this computer as the files of its *project*, so the row is written
    nowhere: in a project set up here, an agent's always do, another asset's where the folder follows the project's
    hub repository. *entity* is the asset's row here, when there is one: only one kept in that folder gets them."""
    if (hub_row.get("git_origin") or {}).get("kind") != "hub_repo" or _project_folder(project) is None:
        return False
    if entity is not None and not _in_project_folder(entity, project):
        return False
    return _publishes_its_project(asset_type) or await project.followed_repo() is not None


def actor_author(actor: TypeId | None) -> GitAuthor:
    from flow_sdk.assets.hub_repo_sync import SNAPSHOT_AUTHOR  # noqa: PLC0415

    return GitAuthor(name=SNAPSHOT_AUTHOR.name, email=SNAPSHOT_AUTHOR.email, typeid=str(actor) if actor else None)


def publish_asset_payload(project_id: str, asset_type: str, asset_id: str, rel_path: str) -> dict:
    """What ``project/publish_asset`` receives: coordinates only.

    The asset's bytes already sit in the project's hub repo at ``rel_path``; the
    hub reads its fields from that tree, so nothing about the asset's content or
    this machine's paths is sent.
    """
    return {"project": {"id": project_id}, "asset": {"type": asset_type, "id": asset_id}, "rel_path": rel_path}


async def publish_git_asset(entity, actor: TypeId, *, on_conflict: OnConflict = OnConflict.UNDO) -> AssetPublishResult:
    """Push ``entity`` into its project's hub repo and register it there.

    If the hub changed the asset since this machine last published it and the
    local copy did not change, the hub's version is pulled into the project
    folder instead (``git.pulled_back``). If both changed, the two are merged; the
    same lines are an ``ASSET_CONFLICT``, unless ``on_conflict`` says whose stay.
    """
    from flow_sdk.assets.hub_repo_sync import (  # noqa: PLC0415
        HubRepoMirror,
        last_synced_tree,
        mirror_root,
        remember_sync,
        sync_asset_with_hub,
    )
    from flow_sdk.assets.project_manifest import rel_path_for  # noqa: PLC0415
    from flow_sdk.builtin.faas.git_repo import GitRepo  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.cli.auth.hub_login import resolve_hub_api_key  # noqa: PLC0415
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
    from flow_sdk.core.entity.entity_model import _SUPPRESS_STORE  # noqa: PLC0415
    from flow_sdk.fs_store.origin.hub_repo_origin import HubRepoOrigin  # noqa: PLC0415

    info = SchemaRegistry.get(entity.get_type())
    if info is None or not info.git_publishable or not getattr(entity, "asset_ref", None):
        raise AssetPublishError(AssetPublishCode.NOT_GIT_BACKED, "Entity is not a publishable asset")

    project = await owning_project(entity)
    if not isinstance(project, Project):
        raise AssetPublishError(AssetPublishCode.NOT_GIT_BACKED, "Asset has no owning Project")
    if getattr(project, "remote", False) is not True:
        raise AssetPublishError(
            AssetPublishCode.PROJECT_NOT_PUBLISHED,
            "Publish the owning Project before publishing its assets",
        )
    mount_value = getattr(project, "fs_storage_mount_path", None)
    if not mount_value:
        raise AssetPublishError(AssetPublishCode.NOT_GIT_BACKED, "Owning Project has no local mount")
    asset_root = info.storage_root_for(Path(entity.asset_ref))
    try:
        real_asset = asset_root.resolve(strict=True)
        real_mount = Path(mount_value).resolve(strict=True)
    except OSError as exc:
        raise AssetPublishError(AssetPublishCode.NOT_GIT_BACKED, "Asset or Project mount is unavailable") from exc
    if not real_asset.is_relative_to(real_mount):
        raise AssetPublishError(AssetPublishCode.NOT_GIT_BACKED, "Asset is outside its owning Project")
    rel_path = rel_path_for(real_mount, real_asset)
    if rel_path is None or ".git" in PurePosixPath(rel_path).parts:
        raise AssetPublishError(AssetPublishCode.NOT_GIT_BACKED, "Asset path is not publishable")

    # To stand an agent up on another machine the hub needs the project's files, not only the
    # agent's own folder. Here, where every way of publishing an agent ends up, so no button
    # can publish one that cannot be launched.
    if _publishes_its_project(entity.get_type()):
        await project.publish_files_to_hub()

    token = resolve_hub_api_key(require_live=True)
    if not token:
        raise AssetPublishError(AssetPublishCode.HUB_PUBLISH_FAILED, "Cloud login required")

    try:
        repo = await HubProxy.call("POST", "project", project.id, "hosted_repo", payload={})
    except HubError as exc:
        raise AssetPublishError.from_hub(exc, "The hub could not open this project's repository") from exc
    if not repo or not repo.get("clone_url"):
        raise AssetPublishError(AssetPublishCode.HUB_PUBLISH_FAILED, "The hub has no repository for this project")

    repo_id = HubRepoOrigin(repo=repo["repo"]).repo_id
    previous = entity.origin if isinstance(getattr(entity, "origin", None), HubRepoOrigin) else None
    # Off the loop: the ledger is a file read, and the write below takes a cross-process
    # lock and fsyncs — stalling the loop stalls every request and every live terminal.
    last_tree = await asyncio.to_thread(last_synced_tree, repo_id, rel_path) or (
        previous.tree if previous is not None and previous.rel_path == rel_path else None
    )
    from flow_sdk.cloud_client.transport.hub_http import hub_graph_url  # noqa: PLC0415

    mirror = HubRepoMirror(
        root=mirror_root(repo_id),
        # This desktop's own hub URL, as ``publish_files_to_hub`` uses: the hub's ``clone_url``
        # carries ITS external host, which a box behind a proxy (Docker) cannot reach.
        clone_url=hub_graph_url("git_repo", repo_id, "git"),
        branch=repo.get("default_branch") or "main",
        token=token,
        open_repo=GitRepo.local,
    )
    try:
        synced = await sync_asset_with_hub(
            mirror=mirror,
            asset_root=real_asset,
            rel_path=rel_path,
            is_file=real_asset.is_file(),
            last_tree=last_tree,
            author=actor_author(actor),
            asset_typeid=str(entity.typeid),
            on_conflict=on_conflict,
        )
    except AssetPublishError as exc:
        exc.data["project_id"] = str(project.id)
        raise

    async def _remember(tree: str, head_commit: str) -> None:
        await asyncio.to_thread(
            remember_sync,
            repo_id,
            repo=repo["repo"],
            rel_path=rel_path,
            tree=tree,
            head_commit=head_commit,
            local_path=str(real_asset),
        )

    # Before the hub is asked to register it: the files are in the repo now, and the hub announces the
    # row back whether or not its answer reaches this desk. Without this record that echo reads as an
    # edit and prints the hub's copy over the author's file (a first publish whose answer timed out).
    if synced.tree:
        await _remember(str(synced.tree), str(synced.head_commit or ""))

    payload = publish_asset_payload(project.id, entity.get_type(), entity.id, rel_path)
    try:
        hub_result = await HubProxy.call("POST", "project", action="publish_asset", payload=payload)
    except HubError as exc:
        raise AssetPublishError.from_hub(
            exc, "The hub refused to register this asset", data={"rel_path": rel_path, "tree": synced.tree}
        ) from exc
    hub_result = hub_result or {}

    origin = HubRepoOrigin(
        repo=repo["repo"],
        rel_path=rel_path,
        head_commit=str(synced.head_commit or hub_result.get("head_commit") or ""),
        # What THIS desk synced, not the hub repo's head when the hub answered: a publish that finishes
        # late would otherwise record a newer hub edit as "already seen" and hide the next asset_conflict.
        tree=str(synced.tree or hub_result.get("tree") or ""),
    )
    await _remember(origin.tree, origin.head_commit)
    entity.remote = True
    entity.origin = origin
    warning = None
    suppress = _SUPPRESS_STORE.set(True)
    try:
        await entity.save(actor, notify=False)
    except Exception:  # noqa: BLE001 — cloud publication succeeded; report cache repair need
        warning = "Asset was published, but the local cache could not be updated"
    finally:
        _SUPPRESS_STORE.reset(suppress)
    if warning is None:
        # The caller gets a receipt, not the entity, and waits to be told the row changed: without
        # this the page that pressed "Link to cloud" keeps saying "Not published yet" until reloaded.
        await entity.notify_updated()

    hub_asset = hub_result.get("asset")
    return AssetPublishResult(
        project={"id": project.id},
        asset=hub_asset if isinstance(hub_asset, dict) else {"type": entity.get_type(), "id": entity.id},
        git={
            "repo": repo["repo"],
            "rel_path": rel_path,
            "head_commit": entity.origin.head_commit,
            "tree": entity.origin.tree,
            "pushed": synced.pushed,
            "pulled_back": synced.pulled_back,
        },
        local_cache_warning=warning,
    )
