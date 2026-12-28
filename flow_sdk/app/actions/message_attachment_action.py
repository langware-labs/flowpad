"""HTTP actions for MessageAttachment — review, install, uninstall staged assets.

  POST /api/v1/graph/message_attachment/{id}/install
  POST /api/v1/graph/message_attachment/{id}/uninstall
  POST /api/v1/graph/flow_message/{id}/install-attachments  (every attachment of one message)
  GET  /api/v1/graph/message_attachment/{id}/staged-files

A received bundle's file-backed assets stay STAGED under the owning
FlowMessage's record-data dir (never indexed, never visible to agents) until
the user installs them here — the ONLY place reception copies bytes into a
work area and runs an index walk. Uninstall removes the installed copy and the
entity; the staged copy persists so the attachment reverts to reviewable.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from flow_sdk._compat import UTC
from flow_sdk.actions.action_registry import action
from flow_sdk.app.actions.flow_message_action import materialize_flowmsg_file
from flow_sdk.builtin.message_attachment import (
    AttachmentScope,
    MessageAttachment,
    TransferMode,
)
from flow_sdk.builtin.user import User
from flow_sdk.fs_store.operations.flow_message import default_data_dir, unpacked_dir
from flow_sdk.fs_store.record_paths import record_stem
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import (
    ApiFailResponse,
    ApiResponse,
    ApiResponseStatus,
    ApiSuccessResponse,
)
from flow_sdk.utils.archive import is_zip_filename

logger = logging.getLogger(__name__)


def _origin_map(entry_key: str, ma) -> dict:
    """The staged attachment's origin as the bundle-shaped ``{key: dump}`` map."""
    return {entry_key: ma.origin.model_dump(mode="python")} if ma.origin else {}


async def _local_owner_typeid():
    local_user = await User.get_local()
    return local_user.typeid if local_user else None


def _entry_dir_for(ma: MessageAttachment) -> Path | None:
    """The attachment's staged directory, validated to sit INSIDE the owning
    message's data dir (unpacked_path is stored data — treat as untrusted)."""
    if not ma.flow_message_id or not ma.unpacked_path:
        return None
    base = default_data_dir(ma.flow_message_id).resolve()
    candidate = (base / ma.unpacked_path).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        logger.warning("[message_attachment] unpacked_path escapes data dir: %s", ma.unpacked_path)
        return None
    return candidate


def _user_scope_root(asset_class=None) -> Path:
    """Root that user-scope installs copy under — delegates to the single
    ``placement.root_for_scope`` authority (shared with the create path), so the
    two can't diverge on what "user root" means. Kept as a named seam because
    tests monkeypatch it to redirect installs to a temp home."""
    from flow_sdk.assets.placement import Scope
    from flow_sdk.builtin.asset_placement import root_for_scope

    return root_for_scope(Scope.USER, asset_class=asset_class)


async def _load_ma(attachment_id: str) -> MessageAttachment | None:
    return await MessageAttachment.get_one({"id": attachment_id})


async def installed_entity(ma: MessageAttachment):
    """The entity an installed attachment put on this machine: by its local id,
    else by its installed path — the staged copy's own shape under
    ``installed_root``. A path-keyed asset installed before installs recorded the
    local id names only the sender's; found this way, the row learns it."""
    from flow_sdk.core.entity.entity_model import Entity  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    cls = SchemaRegistry.get_entity_cls(ma.asset_type)
    ent = await cls.get_one({"id": ma.local_asset_id}) if cls is not None else None
    entry_dir = _entry_dir_for(ma)
    if ent is not None or not ma.installed_root or entry_dir is None or not entry_dir.exists():
        return ent
    paths = [p.relative_to(entry_dir).as_posix() for p in sorted(entry_dir.rglob("*")) if p.is_file()]
    asset_root, _ = _locate_staged_asset(entry_dir, paths, SchemaRegistry.get(ma.asset_type))
    if asset_root is None:
        return None
    found = await Entity.get_by_asset_ref(Path(ma.installed_root) / asset_root, resolve_containing=False)
    if found is None or found.get_type() != ma.asset_type:
        return None
    ma.installed_asset_id = str(found.id)
    return found


async def _maybe_mint_bookmark(ma: MessageAttachment, someone_typeid) -> None:
    """If the sender opted in (``ma.create_bookmark``), mint a FAVORITE bookmark
    on the receiver pointing at the just-installed entity. Best-effort: a mint
    failure never aborts a successful install. Loads the materialized entity to
    read its local ``asset_ref`` (git artifacts carry ``""`` until opened — the
    favorite navigates by id and the artifact-open path resolves the checkout)."""
    if not ma.create_bookmark:
        return
    from flow_sdk.builtin.bookmark import mint_share_favorite  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    cls = SchemaRegistry.get_entity_cls(ma.asset_type)
    ent = await cls.get_one({"id": ma.local_asset_id}) if cls is not None else None
    try:
        await mint_share_favorite(
            owner=someone_typeid,
            entity_type=ma.asset_type,
            entity_id=ma.local_asset_id,
            title=ma.name or (getattr(ent, "display_name", None) if ent else None) or ma.asset_id,
            asset_ref=str(getattr(ent, "asset_ref", "") or ""),
            icon=SchemaRegistry.get_icon(ma.asset_type),
        )
    except Exception:
        logger.warning("[message_attachment] bookmark mint failed for %s", ma.asset_id, exc_info=True)


async def _shared_file_target(ma: MessageAttachment) -> dict | None:
    """A received shared FILE (an .html page riding as an artifact) opens as the
    file itself, at the checkout it was opened in — there is nothing to set up."""
    from flow_sdk.builtin.artifact import SHARED_FILE_KIND, Artifact  # noqa: PLC0415
    from flow_sdk.core.display_target import resolve_display_target  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    if ma.asset_type != EntityType.ARTIFACT.value:
        return None
    art = await Artifact.get_one({"id": ma.asset_id})
    if art is None or art.kind != SHARED_FILE_KIND or not art.asset_ref:
        return None
    try:
        return await resolve_display_target(path=art.asset_ref)
    except Exception:
        logger.debug("[message_attachment] shared file target for %s failed", ma.asset_id, exc_info=True)
        return None


async def _setup_after_install(
    ma: MessageAttachment,
    installed_root: str | None,
    *,
    auto_run: bool = True,
) -> dict | None:
    """The per-type reception dispatch: what to SHOW post-install.

    A type with no ``setup_skill`` just opens the received entity — its target is
    built from ``(asset_type, asset_id)`` with no entity load (the common markdown/
    file case). Only a type that actually spawns a setup session loads the entity
    and calls ``Entity.setup_on_receive``. ``auto_run=False`` forces that plain
    open even for a setup-capable type — Git Download defers setup to the explicit
    ``setup`` action. A ``receive_handler`` type (its own ``setup_on_receive``, no skill) is dispatched
    like a setup-capable one — and held back by ``auto_run=False`` the same way. Best-effort — a setup failure never fails the install."""
    from flow_sdk.core.display_target import entity_target  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    shared_file = await _shared_file_target(ma)
    if shared_file is not None:
        return shared_file
    info = SchemaRegistry.get(ma.asset_type)
    handler = info is not None and getattr(info, "receive_handler", False)
    if not auto_run or info is None or not (handler or getattr(info, "setup_skill", None)):
        return entity_target(ma.asset_type, ma.local_asset_id, name=ma.name)

    cls = SchemaRegistry.get_entity_cls(ma.asset_type)
    ent = await cls.get_one({"id": ma.local_asset_id}) if cls is not None else None
    if ent is None:
        return entity_target(ma.asset_type, ma.local_asset_id, name=ma.name)
    try:
        return await ent.setup_on_receive(project_id=ma.project_id, workdir=installed_root)
    except Exception:
        logger.warning("[message_attachment] setup_on_receive failed for %s", ma.asset_id, exc_info=True)
        return entity_target(ma.asset_type, ma.local_asset_id, name=ma.name)


async def _cross_link_installed_siblings(ma: MessageAttachment) -> None:
    """Give this just-installed attachment the message's OTHER installed
    attachments in its private context — and itself into theirs.

    Receiver-side only, by design: ``private_context_entities_`` is local-only
    (``share()`` strips it), so a sender-side link would never reach anyone —
    the recipient must build its own.

    It cannot run at message-arrival time either: a bundle's assets stay STAGED
    (never indexed, never visible to agents) until installed, so the sibling
    entities simply do not exist locally yet and would not resolve. They
    materialize one install at a time, so we (re)link the whole installed set on
    each install — idempotent and convergent: installing #2 links #1<->#2,
    installing #3 links all three. Still-staged siblings are skipped; they link
    themselves in when installed.

    Best-effort — never fails the install. That promise covers the imports too:
    they sit inside the guard because ``_finalize_install`` calls this unguarded,
    so an ImportError here would otherwise take down every install.
    """
    if not ma.flow_message_id:
        return
    try:
        from flow_sdk.core.entity.cross_link import cross_link_all  # noqa: PLC0415
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        logger.warning("[message_attachment] cross-link unavailable (non-fatal): %s", e, exc_info=True)
        return
    try:
        siblings = await MessageAttachment.get_all({"flow_message_id": ma.flow_message_id})
    except Exception as e:  # noqa: BLE001
        logger.warning(
            "[message_attachment] sibling lookup for %s failed (non-fatal): %s",
            ma.flow_message_id,
            e,
            exc_info=True,
        )
        return

    entities: list = []
    seen: set[str] = set()
    for row in siblings:
        if not row.installed:
            continue  # still staged — no local entity to link yet
        tid = row.target_typeid
        if tid is None or str(tid) in seen:
            continue
        seen.add(str(tid))
        try:
            cls = SchemaRegistry.get_entity_cls(tid.type)
            ent = await cls.get_one({"id": tid.id}) if cls is not None else None
            if ent is not None:
                entities.append(ent)
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "[message_attachment] cross-link load %s failed (non-fatal): %s",
                tid,
                e,
                exc_info=True,
            )

    if len(entities) < 2:
        return
    try:
        await cross_link_all(entities)
    except Exception as e:  # noqa: BLE001
        logger.warning(
            "[message_attachment] attachment cross-link failed (non-fatal): %s",
            e,
            exc_info=True,
        )


async def _apply_receive_row_overrides(ma: MessageAttachment, someone_typeid) -> None:
    """Stamp the type's declared ``TypeInfo.receive_row_overrides`` onto the row
    that was just installed — for EVERY branch, not just the row-only one.

    Branch-independent on purpose. ``_install_row_entity`` can fold the overrides
    into its create payload because it builds the row itself, but the file-backed
    branch materializes its row through ``index_attachments`` (i.e. from disk),
    which knows nothing about reception state. Without this, a declared flag like
    ``received=True`` would apply only to types that happen to be row-only, so
    moving a type off ``receive_policy='auto'`` would silently drop it.

    Idempotent: re-applying the same declared values over the row-only branch's
    payload merge is a no-op.
    """
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    info = SchemaRegistry.get(ma.asset_type)
    overrides = getattr(info, "receive_row_overrides", None) or {}
    if not overrides or not ma.asset_id:
        return
    cls = SchemaRegistry.get_entity_cls(ma.asset_type)
    if cls is None:
        return
    try:
        ent = await cls.get_one({"id": ma.local_asset_id})
        if ent is None:
            return
        dirty = False
        for key, value in overrides.items():
            if getattr(ent, key, None) != value:
                setattr(ent, key, value)
                dirty = True
        if dirty:
            await ent.save(someone_typeid)
    except Exception:  # never fail an otherwise-successful install on this
        logger.warning("[install] receive_row_overrides failed for %s-%s", ma.asset_type, ma.asset_id, exc_info=True)


async def _finalize_install(
    ma: MessageAttachment,
    scope: str,
    project_id: str | None,
    installed_root: str | None,
    someone_typeid,
) -> ApiResponse:
    """Shared install tail (every branch: file-backed, git-reference, copy-artifact):
    stamp install state, persist+notify, mint the favorite if opted in, and return
    ``{entity}``; ``handle_attachment_install`` adds what to show."""
    ma.scope = scope
    ma.project_id = project_id
    ma.installed_root = installed_root
    ma.installed_at = datetime.now(UTC)
    await ma.save(someone_typeid, notify=True)
    await _apply_receive_row_overrides(ma, someone_typeid)
    await _maybe_mint_bookmark(ma, someone_typeid)
    # Now that this asset is a real local entity, link it with the message's
    # other installed attachments (each one's private context gains the rest).
    await _cross_link_installed_siblings(ma)
    if (ent := await installed_entity(ma)) is not None:
        await ent.on_installed()
    if ma.conversation_id:
        from flow_sdk.app.actions.flow_message_action import link_installed_shared_docs  # noqa: PLC0415

        await link_installed_shared_docs(ma.conversation_id, someone_typeid)
    _tell_asset_lines(ma)
    return ApiSuccessResponse(data={"entity": ma})


def _tell_asset_lines(ma: MessageAttachment) -> None:
    """The conversation's asset line says whether this is here (``flow_sdk.asset_exchange``)."""
    from flow_sdk.asset_exchange import status  # noqa: PLC0415

    if ma.conversation_id:
        status.changed(ma.conversation_id, here=True)


async def _install_row_entity(
    ma: MessageAttachment,
    scope: str,
    project_id: str | None,
    *,
    overwrite: bool,
    someone_typeid,
) -> ApiResponse:
    """Install a row-only received entry (``TypeInfo.receive_policy == "auto"``:
    claude_session, flowpad_diagnosis): materialize the entity row from the
    staged ``header.json`` — the same create-or-fill-merge contract the legacy
    per-type unpack branches used (a partial row never blocks the real
    name/slug). No bytes are copied and no reindex runs (row-only types have no
    record folder); ``project_id`` stays null so scope inherits live through
    the parent-chain fallback (``Entity.effective_project_id``)."""
    from flow_sdk.builtin.flow_message_bundle import (  # noqa: PLC0415
        _fill_merge_entity,
        _read_entity_header,
    )
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    entry_dir = _entry_dir_for(ma)
    if entry_dir is None or not entry_dir.exists():
        return _staging_gone()
    header = _read_entity_header(entry_dir)
    if header is None:
        return ApiFailResponse(message="staged entry has no header.json", status_code=410)
    cls = SchemaRegistry.get_entity_cls(ma.asset_type)
    if cls is None:
        return ApiFailResponse(message=f"unknown entity type: {ma.asset_type!r}", status_code=400)
    info = SchemaRegistry.get(ma.asset_type)
    overrides = getattr(info, "receive_row_overrides", None) or {}
    payload = {**header, "id": header.get("id") or ma.asset_id, **overrides}
    existing = await cls.get_one({"id": payload["id"]})
    if existing is None or overwrite:
        await cls.model_validate(payload).save(someone_typeid)
    elif _fill_merge_entity(existing, payload, ("id", "type")):
        await existing.save(someone_typeid)
    return await _finalize_install(
        ma,
        scope,
        project_id if scope == AttachmentScope.PROJECT.value else None,
        None,
        someone_typeid,
    )


async def _install_git_reference(
    ma: MessageAttachment,
    scope: str,
    project_id: str | None,
    *,
    overwrite: bool,
    someone_typeid,
    name: str | None = None,
    project_root: Path | None = None,
) -> ApiResponse:
    """Install a staged git reference (``TypeInfo.receive_transfer``): the type's
    ``restore_reference`` writes its row from the staged metadata — an artifact
    or folder leaves the checkout to open (the git wizard), a project clones
    here — then mint the favorite if opted in.

    A project whose name another project here already holds is refused with a
    409 naming that project and a free name, so the receiver chooses: open the
    one they have, or install this one under ``name``."""
    from flow_sdk.builtin.flow_message_bundle import (  # noqa: PLC0415
        FlowMessageExistsError,
        _notify_received_assets,
        _restore_git_reference_entity_entry,
    )
    from flow_sdk.builtin.project import DuplicateProjectNameError  # noqa: PLC0415

    if not ma.git_transfer:
        return ApiFailResponse(message="git transfer metadata missing", status_code=410)
    unpacked_root = unpacked_dir(ma.flow_message_id)
    if not unpacked_root.exists():
        return _staging_gone()
    entry_key = record_stem(ma.asset_type, ma.asset_id)
    try:
        ok = await _restore_git_reference_entity_entry(
            unpacked_root,
            entry_key,
            ma.git_transfer,
            _origin_map(entry_key, ma),
            overwrite=overwrite,
            owner_typeid=someone_typeid,
            name=name,
            project_root=project_root,
            project_id=project_id if scope == AttachmentScope.PROJECT.value else None,
        )
    except FlowMessageExistsError as e:
        return ApiFailResponse(
            message="artifact already exists — overwrite?",
            status_code=409,
            data={"asset_conflict": True, "conflicts": getattr(e, "conflicts", None)},
        )
    except DuplicateProjectNameError as e:
        return ApiFailResponse(
            message=f"you already have a project named {e.existing.name!r}",
            status_code=409,
            data=await e.conflict(name or ma.name or e.existing.name),
        )
    if not ok:
        return ApiFailResponse(message="git reference restore failed", status_code=500)
    await _notify_received_assets({(ma.asset_type, ma.asset_id)})
    # No copied bytes → no installed_root. Project scope still records project_id.
    return await _finalize_install(
        ma,
        scope,
        project_id if scope == AttachmentScope.PROJECT.value else None,
        None,
        someone_typeid,
    )


async def _install_webapp_artifact_copy(
    ma: MessageAttachment,
    scope: str,
    project_id: str | None,
    *,
    overwrite: bool,
    someone_typeid,
) -> ApiResponse:
    """Install a copy-mode ARTIFACT: mirror its staged bytes and materialize the
    row pointing at them (no clone). A webapp always installs into a project (its
    served root can't live under ``~/.claude``); a shared file may also go to the
    recipient's own folder, like any received file."""
    from flow_sdk.builtin.flow_message_bundle import (  # noqa: PLC0415
        FlowMessageExistsError,
        _notify_received_assets,
        _restore_webapp_artifact_entry,
    )

    single_file = bool((ma.git_transfer or {}).get("single_file"))
    if scope == AttachmentScope.PROJECT.value and project_id:
        from flow_sdk.builtin.project import Project  # noqa: PLC0415

        project = await Project.get_one({"id": project_id})
        mount = (getattr(project, "fs_storage_mount_path", "") or "").strip() if project else ""
        if not mount:
            return ApiFailResponse(message=f"Project not found or unmounted: {project_id}", status_code=404)
        root = Path(mount)
    elif single_file:
        from flow_sdk.assets.placement import untyped_fallback_class  # noqa: PLC0415

        project_id = None
        root = _user_scope_root(untyped_fallback_class(ma.name or ""))
    else:
        return ApiFailResponse(message="a webapp artifact installs into a project", status_code=400)

    entry_dir = _entry_dir_for(ma)
    if entry_dir is None or not entry_dir.exists():
        return _staging_gone()
    try:
        served = await _restore_webapp_artifact_entry(
            entry_dir,
            root,
            ma.git_transfer or {},
            unpacked_dir(ma.flow_message_id),
            asset_id=ma.asset_id,
            project_id=project_id,
            overwrite=overwrite,
            owner_typeid=someone_typeid,
        )
    except FlowMessageExistsError as e:
        return ApiFailResponse(
            message="artifact already exists — overwrite?",
            status_code=409,
            data={"asset_conflict": True, "conflicts": getattr(e, "conflicts", None)},
        )
    if served is None:
        return ApiFailResponse(message="webapp artifact restore failed", status_code=500)
    # A generated web app is an Artifact, not a manifest-backed micro_app, so
    # its copy install is the point where its local static route must be placed.
    # Without this, the review UI says Installed but Open has no served URL.
    from flow_sdk.builtin.artifact import Artifact  # noqa: PLC0415
    from flow_sdk.builtin.webapp_placement import place_webapp_artifact_locally  # noqa: PLC0415

    artifact = await Artifact.get_by_id(ma.asset_id)
    if artifact is not None:
        await place_webapp_artifact_locally(artifact)
    await _notify_received_assets({(ma.asset_type, ma.asset_id)})
    return await _finalize_install(ma, scope, project_id, str(root), someone_typeid)


def _not_found(attachment_id: str) -> ApiFailResponse:
    return ApiFailResponse(message=f"MessageAttachment not found: {attachment_id}", status_code=404)


def _staging_gone(suffix: str = "") -> ApiFailResponse:
    return ApiFailResponse(
        message=f"staging area is gone — re-download the message attachments{suffix}",
        status_code=410,
    )


# ---------------------------------------------------------------------------
# install
# ---------------------------------------------------------------------------


async def _adopt_indexed_asset_id(ma: MessageAttachment, root: Path, placed: list[Path], owner=None) -> None:
    """Name the entity this install indexed, so Open / uninstall / the chip resolve it.

    An id written in the asset's own files arrives with them and nothing changes.
    One that is not is minted here from the installed folder, so the id the message
    carries names nothing on this machine. The entity is looked up by its installed
    path (its natural key). A ZIP's ``asset_id`` is only a placeholder, so the row
    adopts the real one; any other attachment keeps ``asset_id`` — it is what the
    message names — and records the local one in ``installed_asset_id``."""
    from flow_sdk.builtin.flow_message_bundle import (  # noqa: PLC0415
        _entry_key,
        _notify_received_assets,
        _stamp_origins,
    )
    from flow_sdk.core.entity.entity_model import Entity  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    paths = [p.relative_to(root).as_posix() for p in placed]
    asset_root, _ = _locate_staged_asset(root, paths, SchemaRegistry.get(ma.asset_type))
    if asset_root is None:
        return
    ent = await Entity.get_by_asset_ref(root / asset_root)
    if ent is None or str(ent.typeid.type) != ma.asset_type:
        logger.warning("[install] no indexed %s at %s for %s", ma.asset_type, root / asset_root, ma.id)
        return
    if str(ent.id) == ma.asset_id:
        return
    if is_zip_filename(ma.name or ""):
        ma.asset_id = str(ent.id)
    else:
        ma.installed_asset_id = str(ent.id)
    received = {(ma.asset_type, str(ent.id))}
    await _stamp_origins(received, _origin_map(_entry_key(ma.asset_type, str(ent.id)), ma), owner)
    await _notify_received_assets(received)

async def handle_attachment_install(
    attachment_id: str,
    scope: str,
    project_id: str | None,
    *,
    overwrite: bool = False,
    someone_typeid=None,
    name: str | None = None,
    start: bool = True,
) -> ApiResponse:
    """Install a staged attachment (``_install``) and say what to ``show``: the
    received entity, or the setup session its type starts. ``start=False``: nobody
    pressed Install on this asset, so nothing in it starts, now or when its project
    is opened. A git share that would write the receiver's branch (a pull or a
    cherry-pick) without their consent answers ``needs: "apply"`` with the plan —
    the same call inside ``share_consent(True)`` runs it."""
    from flow_sdk.builtin.drivers.git_driver import NeedsApply  # noqa: PLC0415

    try:
        res = await _install(
            attachment_id, scope, project_id, overwrite=overwrite, someone_typeid=someone_typeid, name=name
        )
    except NeedsApply as e:
        return ApiSuccessResponse(data=e.answer())
    ma = res.data.get("entity") if isinstance(res, ApiSuccessResponse) and isinstance(res.data, dict) else None
    if not isinstance(ma, MessageAttachment):
        return res
    # A git share's files are in its checkout, not in what was staged.
    brings_agent = ma.transfer_mode == TransferMode.GIT.value or "agent" in await ma.types_inside()
    if not start and ma.project_id and brings_agent and (ent := await installed_entity(ma)) and ent.asset_ref:
        from flow_sdk.builtin.agent import Agent  # noqa: PLC0415

        await Agent.hold_auto_launch(ma.project_id, ent.type_info.storage_root_for(Path(ent.asset_ref)))
    # Git Download clones + indexes only — setup NEVER runs automatically (it's a
    # separate, explicit action; see ``handle_attachment_setup``).
    auto_run = start and ma.transfer_mode != TransferMode.GIT.value
    res.data["show"] = await _setup_after_install(ma, ma.installed_root, auto_run=auto_run)
    return res


async def _install(
    attachment_id: str,
    scope: str,
    project_id: str | None,
    *,
    overwrite: bool = False,
    someone_typeid=None,
    name: str | None = None,
) -> ApiResponse:
    """Copy a staged attachment into the chosen scope root and index it there.

    ``name`` is the receiver's name for a received project whose own is taken here.

    Reuses the bundle restore primitives verbatim: ``_restore_file_backed_entry``
    (idempotent on byte-identical; 409 asset_conflict on a genuine collision —
    retry with overwrite=true) + the scoped reindex + git-origin stamping.
    """
    from flow_sdk.builtin.drivers.git_driver import GitShareError  # noqa: PLC0415
    from flow_sdk.builtin.flow_message_bundle import (  # noqa: PLC0415
        FlowMessageExistsError,
        ReceivedAsset,
        _restore_file_backed_entry,
        _restore_git_transfer_entry,
        index_attachments,
    )
    from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    ma = await _load_ma(attachment_id)
    if ma is None:
        return _not_found(attachment_id)
    if scope not in (AttachmentScope.USER.value, AttachmentScope.PROJECT.value):
        return ApiFailResponse(message=f"invalid scope: {scope!r}", status_code=400)

    # Row-only auto types (receive_policy='auto'): materialize the entity row
    # from the staged header — no bytes, no reindex.
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    if getattr(SchemaRegistry.get(ma.asset_type), "receive_policy", None) == "auto":
        return await _install_row_entity(
            ma,
            scope,
            project_id,
            overwrite=overwrite,
            someone_typeid=someone_typeid,
        )

    # Git references (``TypeInfo.receive_transfer``): restored from the staged
    # metadata here — no bytes copied. The type's ``restore_reference`` decides
    # the rest (artifact / folder: the row only, the checkout resolves at open).
    from flow_sdk.builtin.flow_message_bundle import git_reference_cls  # noqa: PLC0415

    if git_reference_cls(ma.asset_type) is not None and ma.transfer_mode in (
        TransferMode.GIT.value,
        TransferMode.BOTH.value,
    ):
        project_root = await _project_mount(project_id) if scope == AttachmentScope.PROJECT.value else None
        if ma.transfer_mode == TransferMode.BOTH.value and not await _opens_by_git(ma, project_root):
            # Not a checkout of the shared repo: the copy, never a hidden clone.
            return await _install_webapp_artifact_copy(
                ma, scope, project_id, overwrite=overwrite, someone_typeid=someone_typeid
            )
        try:
            return await _install_git_reference(
                ma,
                scope,
                project_id,
                overwrite=overwrite,
                someone_typeid=someone_typeid,
                name=name,
                project_root=project_root,
            )
        except GitShareError as e:
            if (
                ma.transfer_mode != TransferMode.BOTH.value
                or ma.asset_type != EntityType.ARTIFACT.value
                or e.keeps_copy_out
            ):
                return _git_share_failed(e)
            # Git could not open it here: the bytes that rode beside the pointer can.
            res = await _install_webapp_artifact_copy(
                ma, scope, project_id, overwrite=overwrite, someone_typeid=someone_typeid
            )
            return _with_git_share_error(res, e)
    # Copy mode: a webapp ARTIFACT can't be a git reference — mirror the shipped
    # folder bytes and serve them.
    if ma.asset_type == EntityType.ARTIFACT.value:
        return await _install_webapp_artifact_copy(
            ma,
            scope,
            project_id,
            overwrite=overwrite,
            someone_typeid=someone_typeid,
        )

    # Untyped FILE attachments have no TypeInfo/RecordType and no schema-derived
    # main_subdir — their staged entry dir already carries the canonical install
    # relpath (``docs/<name>`` for markdown, ``<name>`` at the project root
    # otherwise; see ``placement.untyped_rel_subdir``). Only markdown gets a
    # follow-up index walk — there is still no walker for untyped blobs.
    is_raw_file = ma.asset_type == "file"

    # Resolve the asset class (placement axis) once. An untyped file has no
    # TypeInfo, so its class comes from the filename via the same fallback the
    # staged relpath was built from — which is what lets the ONE user-scope
    # policy below (``user_scope_allowed``) govern it like every other class.
    from flow_sdk.assets.placement import untyped_fallback_class, user_scope_allowed  # noqa: PLC0415

    if is_raw_file:
        asset_class = untyped_fallback_class(ma.name or "")
    else:
        info = SchemaRegistry.get(ma.asset_type)
        asset_class = info._resolved_layout[0] if info else None
        if asset_class is None:
            return ApiFailResponse(
                message=f"type {ma.asset_type!r} is not an installable file-backed asset", status_code=400
            )

    # Resolve the target root. For git-mode installs the root is only a clone
    # PREFERENCE (the checkout may live elsewhere), so the user-scope layout
    # gate below applies to copy-mode only.
    root: Path | None = None
    if scope == AttachmentScope.PROJECT.value:
        if not project_id:
            return ApiFailResponse(message="project_id is required for scope=project", status_code=400)
        from flow_sdk.builtin.project import Project  # noqa: PLC0415

        project = await Project.get_one({"id": project_id})
        mount = (getattr(project, "fs_storage_mount_path", "") or "").strip() if project else ""
        if not mount:
            return ApiFailResponse(message=f"Project not found or unmounted: {project_id}", status_code=404)
        root = Path(mount)
    else:
        project_id = None
        if ma.transfer_mode != TransferMode.GIT.value:  # copy, or both (whose bytes are the fallback)
            # Same policy that stamped `user_scope_allowed` at stage time —
            # the single owner is placement.user_scope_allowed.
            if not user_scope_allowed(asset_class):
                return ApiFailResponse(
                    message=f"type {ma.asset_type!r} is project-scoped; install into a project instead",
                    status_code=400,
                )
            root = _user_scope_root(asset_class)

    entry_key = record_stem(ma.asset_type, ma.asset_id)
    if is_raw_file:
        # Markdown → indexed as MARKDOWN wherever it lands; other blobs copy
        # without a follow-up walk (there is still no walker for untyped bytes).
        # record_type=None means "copy, don't reindex".
        from flow_sdk.builtin.flow_message_bundle import is_markdown_filename  # noqa: PLC0415

        record_type = RecordType.MARKDOWN if is_markdown_filename(ma.name or "") else None
    else:
        try:
            record_type = RecordType(ma.asset_type)
        except ValueError:
            return ApiFailResponse(message=f"unknown record type: {ma.asset_type!r}", status_code=400)

    git_error: GitShareError | None = None
    if ma.transfer_mode == TransferMode.BOTH.value and await _opens_by_git(ma, root):
        # Git first, into the receiver's project; the bytes are the fallback.
        try:
            if opened := await _restore_git_transfer_entry(
                unpacked_dir(ma.flow_message_id),
                entry_key,
                ma.git_transfer or {},
                _origin_map(entry_key, ma),
                preferred_project_root=root,
                preferred_project_id=project_id,
                overwrite=overwrite,
                owner_typeid=someone_typeid,
            ):
                ma.asset_id = opened  # the id this checkout carries, not the sender's
                return await _finalize_install(ma, scope, project_id, None, someone_typeid)
        except GitShareError as e:
            if e.keeps_copy_out:
                return _git_share_failed(e)
            git_error = e
    try:
        if ma.transfer_mode == TransferMode.GIT.value:
            # Clone/pull + index happen HERE, behind explicit consent (at
            # download time the transfer was only recorded on the MA row).
            if not ma.git_transfer:
                return ApiFailResponse(message="git transfer metadata missing", status_code=410)
            unpacked_root = unpacked_dir(ma.flow_message_id)
            if not unpacked_root.exists():
                return _staging_gone()
            restored = await _restore_git_transfer_entry(
                unpacked_root,
                entry_key,
                ma.git_transfer,
                _origin_map(entry_key, ma),
                preferred_project_root=root,
                preferred_project_id=project_id,
                overwrite=overwrite,
                owner_typeid=someone_typeid,
            )
            if not restored:
                return ApiFailResponse(message="git transfer restore failed", status_code=500)
            ma.asset_id = restored  # the id this checkout carries, not the sender's
        else:
            entry_dir = _entry_dir_for(ma)
            if entry_dir is None or not entry_dir.exists():
                return _staging_gone()
            assert root is not None  # copy mode always resolves a root above
            placed: list[Path] = []
            kept: list[Path] = []
            _restore_file_backed_entry(entry_dir, root, overwrite, placed=placed, kept=kept)
            if not ma.installed or ma.installed_root != str(root):  # repeated, an install finds its own files
                ma.kept_files = [p.relative_to(root).as_posix() for p in kept]
            # The single reception indexer: copy-scope walk (skipped when
            # record_type is None — a raw non-markdown file), git-origin nested
            # re-walk + provenance stamp, and the received-asset notify.
            await index_attachments(
                [
                    ReceivedAsset(
                        root=root,
                        scope=scope,
                        asset_type=ma.asset_type,
                        asset_id=ma.asset_id,
                        entry_key=entry_key,
                        record_type=record_type,
                        origin=ma.origin.model_dump(mode="python") if ma.origin else None,
                        files=tuple(placed),
                    )
                ],
                project_id=project_id,
                owner=someone_typeid,
            )
            if not is_raw_file:
                await _adopt_indexed_asset_id(ma, root, placed, someone_typeid)
    except FlowMessageExistsError as e:
        return ApiFailResponse(
            message="asset already exists — overwrite?",
            status_code=409,
            data={"asset_conflict": True, "conflicts": getattr(e, "conflicts", None)},
        )
    except GitShareError as e:
        return _git_share_failed(e)

    # Metadata axis: overlay the portable entity-JSON envelopes (entities.json)
    # onto the freshly materialized rows — parent_type_id / status /
    # semantic_lock, etc. Independent of transfer mode; sender-local fields never
    # travel, so the receiver's own scope/project_id/asset_ref stay intact.
    try:
        from flow_sdk.builtin.flow_message_bundle import apply_entities_overlay  # noqa: PLC0415

        # The envelope is keyed by the SENDER's id; an install that adopted a local one names it.
        await apply_entities_overlay(unpacked_dir(ma.flow_message_id), someone_typeid, adopted={entry_key: ma.local_asset_id})
    except Exception:
        logger.warning("[install] entities.json overlay failed for %s", ma.id, exc_info=True)

    res = await _finalize_install(
        ma,
        scope,
        project_id,
        str(root) if root is not None else None,
        someone_typeid,
    )
    return _with_git_share_error(res, git_error) if git_error is not None else res


async def _opens_by_git(ma: MessageAttachment, root: Path | None) -> bool:
    """A ``both`` share opens by git only inside a project that is a checkout of
    the shared repo; anywhere else (another project, the receiver's own folder, a
    temp folder) it opens from the bytes that rode with it."""
    if not ma.origin or not getattr(ma.origin, "transportable", False):
        return False
    import asyncio  # noqa: PLC0415

    from flow_sdk.builtin.share_target import is_checkout_of  # noqa: PLC0415

    return await asyncio.to_thread(is_checkout_of, ma.origin, root)


async def _project_mount(project_id: str | None) -> Path | None:
    """The receiver's project folder, or None."""
    if not project_id:
        return None
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    project = await Project.get_one({"id": project_id})
    mount = (getattr(project, "fs_storage_mount_path", "") or "").strip() if project else ""
    return Path(mount) if mount else None


def _git_share_failed(e) -> ApiFailResponse:
    """The shared version could not be opened here (no access, offline, rewritten
    history, no git): say which, with its code, and leave the attachment staged so
    a retry can still install it."""
    return ApiFailResponse(message=str(e), status_code=424, data={"git_share_error": e.code, **e.data})


def _with_git_share_error(res: ApiResponse, e) -> ApiResponse:
    """A ``both`` install that opened from the copy because git failed: the copy is
    in place, and the response says why git did not open it (the UI offers to
    request access)."""
    if isinstance(res, ApiSuccessResponse) and isinstance(res.data, dict):
        res.data = {**res.data, "git_share_error": e.code, "git_share_message": str(e)}
    return res


# ---------------------------------------------------------------------------
# setup — explicit, optional, git only
# ---------------------------------------------------------------------------


async def handle_attachment_setup(attachment_id: str) -> ApiResponse:
    """Run a received asset's optional setup — ONLY when the receiver clicks it.

    Git Download clones + indexes but never auto-runs setup (see
    ``handle_attachment_install``); this is the separate action the reception UI wires to
    the ``TypeInfo.reception_verb`` button for setup-capable types. Returns the
    ``show`` DisplayTarget (a spawned setup session, or the entity when the type
    has no setup skill) so the FE routes it through ``openDisplayTarget``."""
    ma = await _load_ma(attachment_id)
    if ma is None:
        return _not_found(attachment_id)
    if not ma.scope:
        return ApiFailResponse(message="download the asset before running setup", status_code=409)
    show = await _setup_after_install(ma, ma.installed_root)
    return ApiSuccessResponse(data={"entity": ma, "show": show})


# ---------------------------------------------------------------------------
# uninstall
# ---------------------------------------------------------------------------


async def _also_installed_by(ma: MessageAttachment) -> MessageAttachment | None:
    """Another received copy of the same asset, installed in the same place."""
    rows = await MessageAttachment.get_all({"asset_type": ma.asset_type, "installed_root": ma.installed_root})
    return next((r for r in rows if r.id != ma.id and r.installed and r.local_asset_id == ma.local_asset_id), None)


async def handle_attachment_uninstall(attachment_id: str, *, someone_typeid=None) -> ApiResponse:
    """Remove the installed copy; the staged copy persists (revert to staged).

    Copy mode: the staged tree is the manifest — every staged relpath is
    unlinked under ``installed_root`` and empty parents are pruned, except what
    was there before the install (``kept_files``) or another message installed too;
    the asset entity is destroyed (row + record folder + a DELETE data_op) unless its
    files stay.
    Git mode: only the entity row/record goes — the clone may be a shared
    checkout and is never deleted here.
    """
    from flow_sdk.api.api_types.messages import DataOpMessage, OperationType  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    ma = await _load_ma(attachment_id)
    if ma is None:
        return _not_found(attachment_id)
    if not ma.scope:
        return ApiFailResponse(message="attachment is not installed", status_code=409)

    # Row-only auto types installed no bytes — only the entity row goes
    # (the shared destroy tail below); there is no installed_root to sweep.
    row_only = getattr(SchemaRegistry.get(ma.asset_type), "receive_policy", None) == "auto"

    ent = await installed_entity(ma)  # before the files go: it may be found by its installed path

    # A ``both`` row opened by git copied no bytes (no installed_root) — nothing to sweep.
    if (
        ma.transfer_mode != TransferMode.GIT.value
        and not row_only
        and (ma.transfer_mode != TransferMode.BOTH.value or ma.installed_root)
    ):
        if not ma.installed_root:
            return ApiFailResponse(message="installed_root missing — cannot uninstall", status_code=409)
        entry_dir = _entry_dir_for(ma)
        if entry_dir is None or not entry_dir.exists():
            return _staging_gone(" to uninstall")
        from flow_sdk.assets.transfer import remove_transferred_tree

        heir = await _also_installed_by(ma)
        if heir is not None:  # the same files, for another message: they go when that one goes
            heir.kept_files = [f for f in heir.kept_files if f in ma.kept_files]
            await heir.save(notify=False)
        else:
            remove_transferred_tree(entry_dir, Path(ma.installed_root), keep=ma.kept_files)
        if ent is not None and (heir or ma.kept_files) and ent.asset_ref and Path(ent.asset_ref).exists():
            ent = None  # it stays: it was here before, or another message put it here too

    # Drop the asset entity (row + record folder) and tell the live UI.
    if ent is not None:
        try:
            op = DataOpMessage(data=ent, op=OperationType.DELETE, to_entity=ent.typeid)
            await ent.add_entity_op_notification(op, notify_immediately=True)
        except Exception:
            logger.warning("[message_attachment] DELETE notify failed for %s", ma.asset_id, exc_info=True)
        await ent.destroy()

    # Clear with '' (not None): entity save serializes exclude-none and the DB
    # merge never removes fields, so a None here would silently keep the old
    # value on the next read (the bookmark-folders lesson). Falsy scope ==
    # staged everywhere (backend + frontend normalize '' → null).
    ma.scope = ""
    ma.project_id = ""
    ma.installed_root = ""
    ma.installed_asset_id = ""
    ma.kept_files = []
    await ma.save(someone_typeid, notify=True)
    _tell_asset_lines(ma)
    return ApiSuccessResponse(data=ma)


# ---------------------------------------------------------------------------
# staged read surface (review modal)
# ---------------------------------------------------------------------------


def _locate_staged_asset(entry_dir: Path, paths: list[str], info) -> tuple[str | None, str | None]:
    """Where the asset sits in a staged copy: ``(asset_root, main_file)``, both
    relative to ``entry_dir`` (``""`` = the staged dir itself). Located with the type's own shape classifier
    (``TypeInfo.layout_of``, the indexer's), so a bundle's wrapper dirs
    (``agentic-assets/deck/<name>/``) and ``.flow/`` capsules never decide it.
    Unlocated → ``(None, <first file outside a dot-dir>)``."""
    visible = [p for p in paths if not any(seg.startswith(".") for seg in p.split("/")[:-1])]
    if info is not None:
        for rel in visible + [p for p in paths if p not in visible]:
            layout = info.layout_of(entry_dir / rel, verify=True)
            if layout.root is not None:
                root = layout.root.relative_to(entry_dir).as_posix()
                main = (layout.body or layout.root).relative_to(entry_dir).as_posix()
                return ("" if root == "." else root), main
    return None, (visible or paths or [None])[0]


async def handle_staged_files(attachment_id: str) -> ApiResponse:
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    ma = await _load_ma(attachment_id)
    if ma is None:
        return _not_found(attachment_id)
    entry_dir = _entry_dir_for(ma)
    if entry_dir is None or not entry_dir.exists():
        return _staging_gone()
    if ma.installed:
        known = ma.local_asset_id
        await installed_entity(ma)
        if ma.local_asset_id != known:  # installed before installs recorded the local id: Open reads this
            await ma.save(notify=True)
    files = [
        {"path": p.relative_to(entry_dir).as_posix(), "size": p.stat().st_size}
        for p in sorted(entry_dir.rglob("*"))
        if p.is_file()
    ]
    asset_root, main_rel = _locate_staged_asset(
        entry_dir, [f["path"] for f in files], SchemaRegistry.get(ma.asset_type)
    )
    for f in files:
        f["is_main"] = f["path"] == main_rel
    return ApiSuccessResponse(
        data={
            "files": files,
            "main_file": main_rel,
            # The asset inside the staged copy, located by its type's shape (the
            # folder of a folder type, the file of a file type); None when the copy
            # does not hold that shape (a header-only row). Review opens it here.
            "asset_root": asset_root,
            "root": ma.unpacked_path,
            # Absolute staged dir — "Test it" references the skill by path when it
            # isn't installed yet (a local-disk path handed to a local process).
            "abs_root": str(entry_dir),
        }
    )


async def _install_all_into_project(
    attachments: list[MessageAttachment],
    project_id: str,
    *,
    overwrite: bool = False,
    someone_typeid=None,
) -> ApiResponse:
    """Install each row into ``project_id`` — the one fan-out behind both the
    conversation-wide and the message-wide "install all". Idempotent, and one
    row's failure never aborts the rest; ``errors`` says why each failed row did."""
    installed: list[str] = []
    skipped: list[str] = []
    failed: list[str] = []
    errors: dict[str, str] = {}
    for ma in attachments:
        if ma.id is None:
            continue
        # Repo-determined placement — never scope-forced into a project.
        if ma.transfer_mode == TransferMode.GIT.value:
            skipped.append(ma.id)
            continue
        # Already filed under this project — nothing to do.
        if ma.scope == AttachmentScope.PROJECT.value and ma.project_id == project_id and not overwrite:
            skipped.append(ma.id)
            continue
        try:
            res = await handle_attachment_install(
                ma.id,
                AttachmentScope.PROJECT.value,
                project_id,
                overwrite=overwrite,
                someone_typeid=someone_typeid,
            )
            # ``use_enum_values=True`` on ApiResponse stores the enum *value*
            # (the plain string), so compare against ``.value``.
            if getattr(res, "status", None) == ApiResponseStatus.SUCCESS.value:
                installed.append(ma.id)
            else:
                failed.append(ma.id)
                errors[ma.id] = str(getattr(res, "message", "") or "")
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "[message_attachment] fan-out install for %s failed (non-fatal): %s",
                ma.id,
                e,
                exc_info=True,
            )
            failed.append(ma.id)
            errors[ma.id] = str(e)

    return ApiSuccessResponse(data={"installed": installed, "skipped": skipped, "failed": failed, "errors": errors})


async def handle_message_install_all(
    flow_message_id: str,
    project_id: str | None,
    *,
    overwrite: bool = False,
    someone_typeid=None,
) -> ApiResponse:
    """Install every attachment of ONE message into ``project_id``.

    The install-all for a message that has no conversation — an offline export
    uploaded from project home. Same per-row path as the conversation fan-out.
    """
    if not flow_message_id:
        return ApiFailResponse(message="flow_message_id is required", status_code=400)
    if not project_id:
        return ApiFailResponse(message="project_id is required", status_code=400)
    attachments = await MessageAttachment.get_all({"flow_message_id": flow_message_id})
    if not attachments:
        return ApiFailResponse(message=f"message {flow_message_id} staged no attachments", status_code=404)
    return await _install_all_into_project(attachments, project_id, overwrite=overwrite, someone_typeid=someone_typeid)


async def handle_conversation_install_all(
    conversation_id: str,
    project_id: str | None,
    *,
    someone_typeid=None,
) -> ApiResponse:
    """Install EVERY attachment of a conversation into ``project_id``.

    Backs the "install in project" fan-out: picking a project for one attachment
    binds the whole conversation, so all of its attachments become project assets
    in one shot (and future arrivals auto-install via the reception path). Reuses
    ``handle_attachment_install`` per row — idempotent, and one row's failure never
    aborts the rest. Pure git-transfer references are skipped: their placement is
    repo-determined, not scope-driven. Rows already filed under this project are
    skipped.
    """
    if not conversation_id:
        return ApiFailResponse(message="conversation_id is required", status_code=400)
    if not project_id:
        return ApiFailResponse(message="project_id is required", status_code=400)
    try:
        attachments = await MessageAttachment.get_all({"conversation_id": conversation_id})
    except Exception as e:  # noqa: BLE001
        logger.error(
            "[message_attachment] conversation %s attachment lookup failed: %s",
            conversation_id,
            e,
            exc_info=True,
        )
        return ApiFailResponse(message=f"attachment lookup failed: {e}")

    # Nobody chose these one by one: what would run by itself waits for its own Install.
    attachments = [ma for ma in attachments if ma.installed or not await ma.runs_when_installed()]
    return await _install_all_into_project(attachments, project_id, someone_typeid=someone_typeid)


# ---------------------------------------------------------------------------
# route wrappers
# ---------------------------------------------------------------------------


def _consent(body: dict):
    """The receiver's yes (``apply``) to a pull / cherry-pick, for this request."""
    from flow_sdk.builtin.drivers.git_driver import share_consent  # noqa: PLC0415

    return share_consent(bool(body.get("apply", False)))


@action.post(action_name="install", types=["message_attachment"])
async def install_attachment_action() -> ApiResponse:
    try:
        request_info = get_current_request_info()
        if not request_info or not request_info.target_entity_typeid:
            return ApiFailResponse(message="No request info found", status_code=400)
        body = await request_info.get_post_data() or {}
        scope = str(body.get("scope") or "")
        project_id = body.get("project_id") or None
        overwrite = bool(body.get("overwrite", False))
        with _consent(body):
            return await handle_attachment_install(
                str(request_info.target_entity_typeid.id),
                scope,
                project_id,
                overwrite=overwrite,
                someone_typeid=await _local_owner_typeid(),
                name=(body.get("name") or "").strip() or None,
            )
    except Exception as e:
        logger.error("[message_attachment] install error: %s", e, exc_info=True)
        return ApiFailResponse(message=f"install failed: {e}")


async def handle_open_shared(
    attachment_id: str,
    *,
    project_id: str | None = None,
    choice: str | None = None,
    overwrite: bool = False,
    someone_typeid=None,
) -> ApiResponse:
    """Open a received share in the right place — the receiver's one entry point.

    ``project_id``: the receiver picked it. ``choice="clone"``: clone the shared
    repo as a new project and open it there. ``choice="copy"``: open the copy in
    the receiver's own folder. Neither: resolve it (``resolve_share_target``) —
    one answer opens straight away, otherwise ``data.needs`` asks the UI for a
    ``choice`` (2+ projects) or a ``placement`` (none). The answer is saved by
    binding the conversation to the project, so it is asked once.

    The receiver already has the asset (an earlier share of it): ``data.needs ==
    "overwrite"`` asks to replace it; the same call with ``overwrite=True`` does.
    """
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.drivers.git_driver import GitShareError  # noqa: PLC0415
    from flow_sdk.builtin.share_target import (  # noqa: PLC0415
        clone_as_project,
        remember_project_for_sender,
        resolve_share_target,
    )

    ma = await _load_ma(attachment_id)
    if ma is None:
        return _not_found(attachment_id)
    clone_error: GitShareError | None = None
    if choice == "clone":
        try:
            project_id = (await clone_as_project(ma.origin)).id
        except GitShareError as e:
            choice, clone_error = "copy", e  # the repo could not be cloned here: the copy, and why
    if choice == "copy":
        res = _conflict_as_question(
            await handle_attachment_install(
                attachment_id, AttachmentScope.USER.value, None, overwrite=overwrite, someone_typeid=someone_typeid
            )
        )
        return _with_git_share_error(res, clone_error) if clone_error else res
    conv = await Conversation.get_one({"id": ma.conversation_id}) if ma.conversation_id else None
    mismatch = False
    if not project_id:
        target = await resolve_share_target(
            ma.origin,
            bound_project_id=getattr(conv, "project_id", None),
            remote_project_id=getattr(conv, "remote_project_id", None),
        )
        if target.project_id is None:
            needs = "choice" if target.candidates else "placement"
            return ApiSuccessResponse(data={"needs": needs, "candidates": target.candidates})
        project_id, mismatch = target.project_id, target.mismatch
    res = _conflict_as_question(
        await handle_attachment_install(
            attachment_id, AttachmentScope.PROJECT.value, project_id, overwrite=overwrite, someone_typeid=someone_typeid
        )
    )
    if not isinstance(res, ApiSuccessResponse):
        return res
    if (res.data or {}).get("needs"):
        if res.data.get("needs") == "apply":  # the confirm re-sends this project with ``apply``
            res.data = {**res.data, "project_id": project_id, "mismatch": mismatch}
        return res
    if conv is not None and not conv.project_id:
        conv.project_id = project_id  # the answer, kept: later shares here open in it too
        await conv.save(someone_typeid)
    # The sender's project is this one here — later conversations from it open in it too.
    remember_project_for_sender(getattr(conv, "remote_project_id", None), project_id)
    if isinstance(res.data, dict):
        res.data = {**res.data, "project_id": project_id, "mismatch": mismatch}
    return res


def _conflict_as_question(res: ApiResponse) -> ApiResponse:
    """The install's 409 ``asset_conflict`` as the open's own question — ``needs: overwrite`` —
    asked like ``choice`` / ``placement``, so the UI answers it without reading HTTP errors."""
    data = getattr(res, "data", None)
    if getattr(res, "status_code", None) == 409 and isinstance(data, dict) and data.get("asset_conflict"):
        return ApiSuccessResponse(data={"needs": "overwrite", "conflicts": data.get("conflicts")})
    return res


@action.post(action_name="open-shared", types=["message_attachment"])
async def open_shared_attachment_action() -> ApiResponse:
    try:
        request_info = get_current_request_info()
        if not request_info or not request_info.target_entity_typeid:
            return ApiFailResponse(message="No request info found", status_code=400)
        body = await request_info.get_post_data() or {}
        with _consent(body):
            return await handle_open_shared(
                str(request_info.target_entity_typeid.id),
                project_id=body.get("project_id") or None,
                choice=body.get("choice") or None,
                overwrite=bool(body.get("overwrite", False)),
                someone_typeid=await _local_owner_typeid(),
            )
    except Exception as e:
        logger.error("[message_attachment] open-shared error: %s", e, exc_info=True)
        return ApiFailResponse(message=f"open failed: {e}")


#: Marker keys of the structured share replies (``prompt_preview`` JSON on the URL carrier).
GIT_ACCESS_REQUEST_KEY = "git_access_request"
SHARE_MISMATCH_KEY = "share_mismatch_report"


async def handle_share_reply(attachment_id: str, kind: str, someone_typeid=None) -> ApiResponse:
    """Send the sharer a structured reply about a received share, in its conversation.

    ``kind`` is ``GIT_ACCESS_REQUEST_KEY`` ("Git request access": the receiver
    cannot open the repo by git) or ``SHARE_MISMATCH_KEY`` (the conversation's
    project is not a checkout of the shared repo). The reply is a message whose
    URL attachment is the repo, with the details as a marker in ``prompt_preview``
    — fields the hub keeps — so the sharer's app shows it as a request card.
    """
    import json  # noqa: PLC0415

    from flow_sdk.app.actions.notification_action import handle_add_message  # noqa: PLC0415
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import AttachmentType  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    ma = await _load_ma(attachment_id)
    if ma is None:
        return _not_found(attachment_id)
    origin = ma.origin
    if origin is None or not callable(getattr(origin, "clone_url", None)) or not ma.conversation_id:
        return ApiFailResponse(message="this share has no git repo to ask about", status_code=400)
    sender = await User.current_sender_participant(None)
    who = sender.get("name") or sender.get("email") or "The receiver"
    repo_url = origin.clone_url()
    detail = {
        "requester_name": sender.get("name"),
        "requester_email": sender.get("email"),
        "repo_url": repo_url,
        "branch": getattr(origin, "branch", None),
        "path": getattr(origin, "rel_path", None),
        "asset_name": ma.name,
    }
    if kind == GIT_ACCESS_REQUEST_KEY:
        text = f"Git request access: {who} asks for access to {repo_url}"
    elif kind == SHARE_MISMATCH_KEY:
        conv = await Conversation.get_one({"id": ma.conversation_id})
        project = await Project.get_one({"id": conv.project_id}) if conv and conv.project_id else None
        detail["project_name"] = getattr(project, "name", None)
        text = (
            f"Please check: {ma.name or 'the shared file'} is from {repo_url}, "
            f"but {who} has this conversation in project {detail['project_name'] or 'another project'}"
        )
    else:
        return ApiFailResponse(message=f"unknown share reply: {kind!r}", status_code=400)
    return await handle_add_message(
        {
            "conversation_id": ma.conversation_id,
            "message": text,
            "attachment": [
                {
                    "attachment_type": AttachmentType.URL.value,
                    "data": repo_url,
                    "prompt_preview": json.dumps({kind: detail}),
                }
            ],
        },
        someone_typeid or await _local_owner_typeid(),
    )


@action.post(action_name="open-flowmsg", types=["message_attachment"])
async def open_flowmsg_attachment_action() -> ApiResponse:
    """A received file that is itself a ``.flowmsg``: stage what IT carries, the
    same as uploading it from project home, so the review dialog can open."""
    request_info = get_current_request_info()
    if not request_info or not request_info.target_entity_typeid:
        return ApiFailResponse(message="No request info found", status_code=400)
    ma = await _load_ma(str(request_info.target_entity_typeid.id))
    entry_dir = _entry_dir_for(ma) if ma and ma.name.lower().endswith(".flowmsg") else None
    if entry_dir is None or not (entry_dir / ma.name).is_file():
        return ApiFailResponse(message="Not a received .flowmsg", status_code=400)
    return await materialize_flowmsg_file(entry_dir / ma.name, overwrite=True)


@action.post(action_name="request-git-access", types=["message_attachment"])
async def request_git_access_action() -> ApiResponse:
    request_info = get_current_request_info()
    if not request_info or not request_info.target_entity_typeid:
        return ApiFailResponse(message="No request info found", status_code=400)
    return await handle_share_reply(str(request_info.target_entity_typeid.id), GIT_ACCESS_REQUEST_KEY)


@action.post(action_name="report-share-mismatch", types=["message_attachment"])
async def report_share_mismatch_action() -> ApiResponse:
    request_info = get_current_request_info()
    if not request_info or not request_info.target_entity_typeid:
        return ApiFailResponse(message="No request info found", status_code=400)
    return await handle_share_reply(str(request_info.target_entity_typeid.id), SHARE_MISMATCH_KEY)


SECRET_ACCESS_REQUEST_KEY = "secret_access_request"


async def handle_secret_access_request(credential_id: str, vault: str, someone_typeid=None) -> ApiResponse:
    """Ask the sharer of credential ``credential_id`` for access to ``vault`` — a share reply in the
    conversation the credential arrived through, carrying only names (vault, manager, who asks), so
    the sharer's ``ShareReplyCard`` offers **Approve** (``credentials/grant``). Never a value.
    """
    import json  # noqa: PLC0415

    from flow_sdk.app.actions.notification_action import handle_add_message  # noqa: PLC0415
    from flow_sdk.builtin.credential import Credential  # noqa: PLC0415
    from flow_sdk.builtin.credential_store import vaults_of  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import AttachmentType  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    received = [
        ma
        for ma in await MessageAttachment.get_all({"match": {"asset_type": "credential", "asset_id": credential_id}})
        if ma.conversation_id
    ]
    if not received:
        return ApiFailResponse(message="this credential did not arrive in a conversation", status_code=400)
    ma = max(received, key=lambda m: str(getattr(m, "created_at", "") or ""))
    cred = await Credential.get_one({"id": credential_id})
    project = await Project.get_one({"id": cred.project_id}) if cred is not None and cred.project_id else None
    spec = vaults_of(project).get(vault)
    if spec is None:
        return ApiFailResponse(message=f"unknown vault: {vault!r}", status_code=400)
    sender = await User.current_sender_participant(None)
    who = sender.get("name") or sender.get("email") or "The receiver"
    detail = {
        "requester_name": sender.get("name"),
        "requester_email": sender.get("email"),
        "vault": vault,
        "manager": spec.manager,
        "asset_name": ma.name or getattr(cred, "name", None),
    }
    return await handle_add_message(
        {
            "conversation_id": ma.conversation_id,
            "message": f"Secret access request: {who} asks for access to vault {vault}",
            "attachment": [
                {
                    "attachment_type": AttachmentType.URL.value,
                    "data": f"secret-vault:{vault}",
                    "prompt_preview": json.dumps({SECRET_ACCESS_REQUEST_KEY: detail}),
                }
            ],
        },
        someone_typeid or await _local_owner_typeid(),
    )


@action.post(action_name="request-secret-access", types=["credential"])
async def request_secret_access_action() -> ApiResponse:
    request_info = get_current_request_info()
    if not request_info or not request_info.target_entity_typeid:
        return ApiFailResponse(message="No request info found", status_code=400)
    body = await request_info.get_post_data() or {}
    vault = str(body.get("vault") or "")
    if not vault:
        return ApiFailResponse(message="vault is required", status_code=400)
    return await handle_secret_access_request(str(request_info.target_entity_typeid.id), vault)


@action.post(action_name="setup", types=["message_attachment"])
async def setup_attachment_action() -> ApiResponse:
    try:
        request_info = get_current_request_info()
        if not request_info or not request_info.target_entity_typeid:
            return ApiFailResponse(message="No request info found", status_code=400)
        return await handle_attachment_setup(str(request_info.target_entity_typeid.id))
    except Exception as e:
        logger.error("[message_attachment] setup error: %s", e, exc_info=True)
        return ApiFailResponse(message=f"setup failed: {e}")


@action.post(action_name="uninstall", types=["message_attachment"])
async def uninstall_attachment_action() -> ApiResponse:
    try:
        request_info = get_current_request_info()
        if not request_info or not request_info.target_entity_typeid:
            return ApiFailResponse(message="No request info found", status_code=400)
        return await handle_attachment_uninstall(
            str(request_info.target_entity_typeid.id),
            someone_typeid=await _local_owner_typeid(),
        )
    except Exception as e:
        logger.error("[message_attachment] uninstall error: %s", e, exc_info=True)
        return ApiFailResponse(message=f"uninstall failed: {e}")


@action.post(action_name="install-attachments", types=["conversation"])
async def install_conversation_attachments_action() -> ApiResponse:
    """Fan out an "install in project" pick to the whole conversation: install
    every attachment of the target conversation into ``project_id``."""
    try:
        request_info = get_current_request_info()
        if not request_info or not request_info.target_entity_typeid:
            return ApiFailResponse(message="No request info found", status_code=400)
        body = await request_info.get_post_data() or {}
        project_id = body.get("project_id") or None
        return await handle_conversation_install_all(
            str(request_info.target_entity_typeid.id),
            project_id,
            someone_typeid=await _local_owner_typeid(),
        )
    except Exception as e:
        logger.error("[message_attachment] install-attachments error: %s", e, exc_info=True)
        return ApiFailResponse(message=f"install-attachments failed: {e}")


@action.post(action_name="install-attachments", types=["flow_message"])
async def install_message_attachments_action() -> ApiResponse:
    """Install every attachment of the target message into ``project_id``."""
    try:
        request_info = get_current_request_info()
        if not request_info or not request_info.target_entity_typeid:
            return ApiFailResponse(message="No request info found", status_code=400)
        body = await request_info.get_post_data() or {}
        return await handle_message_install_all(
            str(request_info.target_entity_typeid.id),
            body.get("project_id") or None,
            overwrite=bool(body.get("overwrite")),
            someone_typeid=await _local_owner_typeid(),
        )
    except Exception as e:
        logger.error("[message_attachment] message install-attachments error: %s", e, exc_info=True)
        return ApiFailResponse(message=f"install-attachments failed: {e}")


@action.get(action_name="staged-files", types=["message_attachment"])
async def staged_files_action() -> ApiResponse:
    try:
        request_info = get_current_request_info()
        if not request_info or not request_info.target_entity_typeid:
            return ApiFailResponse(message="No request info found", status_code=400)
        return await handle_staged_files(str(request_info.target_entity_typeid.id))
    except Exception as e:
        logger.error("[message_attachment] staged-files error: %s", e, exc_info=True)
        return ApiFailResponse(message=f"staged-files failed: {e}")
