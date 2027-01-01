import asyncio
import json
import shutil
from json import JSONDecodeError

from fastapi import HTTPException, Request
from pydantic import ValidationError

from flow_sdk import service_log
from flow_sdk.actions import action
from flow_sdk.assets.creation import AssetPathCollisionError
from flow_sdk.assets.folder import remove_asset_files
from flow_sdk.builtin.user import User
from flow_sdk.builtin.visitor import Visitor
from flow_sdk.cloud_client.shared.errors import HubError, is_permission_refusal
from flow_sdk.core.entity.entity_model import Entity, remote_reflection
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType
from flow_sdk.db.drivers.query import (
    PAGING_KEYS,
    ExpressionNode,
    QueryFilter,
    QueryOp,
    encode_cursor,
    keyset_after,
    page_order,
)
from flow_sdk.flowpad_types.enums.auth_enums import AuthRole
from flow_sdk.fs_store.schema_registry import SchemaRegistry
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiPageResponse, ApiSuccessResponse
from flow_sdk.server.routes.graph import get_by_id, get_entity_model_from_registry

#: A row no reader is shown unless they ask: an SDK-shipped system entity. A type that has no ``system``
#: field at all stores nothing there, so the null branch keeps it.
_NOT_SYSTEM = ExpressionNode(
    op=QueryOp.OR,
    operands=[
        ExpressionNode(op=QueryOp.IS_NULL, operands=["system"]),
        ExpressionNode(op=QueryOp.EQ, operands=["system", False]),
    ],
)


def _and_match(match: ExpressionNode | None, extra: ExpressionNode) -> ExpressionNode:
    """``match`` narrowed by ``extra`` -- ``extra`` alone when there is no match to narrow."""
    return ExpressionNode(op=QueryOp.AND, operands=[match, extra]) if match is not None else extra


def _parse_list_filter(params: dict, entity_type: str) -> QueryFilter:
    """The hub's list contract: paging (``limit``/``offset``/``order_by``) lives inside ``filter``, next to
    a ``match``. Anything else is refused rather than silently ignored — a caller that thinks it asked for
    100 rows must not get every row back."""
    plain = [key for key in ("limit", "offset", "order_by") if key in params]
    if plain:
        raise HTTPException(status_code=400, detail=f"paging goes inside filter, not as {', '.join(plain)}")
    raw = params.get("filter", {})
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"Invalid query filter JSON: {e}")
    if isinstance(data, dict) and "match" not in data and any(key in data for key in PAGING_KEYS):
        raise HTTPException(status_code=400, detail='filter with limit/offset/order_by/expand needs a "match"')
    try:
        entities_filter = QueryFilter.parse(data, entity_type)
        if entities_filter.after is not None and entities_filter.offset is not None:
            raise ValueError("after and offset are two ways to say where a page starts; send one")
        if entities_filter.limit is not None or entities_filter.offset is not None or entities_filter.after:
            # A page's order is explicit and total, so the next page (by offset or cursor) continues it.
            order = page_order(entities_filter.order_by)
            entities_filter.order_by = [{field: direction} for field, direction in order]
            if entities_filter.after:
                keyset = keyset_after(order, entities_filter.after)
                entities_filter.match = _and_match(entities_filter.match, keyset)
        return entities_filter
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


async def _visible_page(entity_model, entities_filter: QueryFilter, source_entity, is_visible) -> ApiPageResponse:
    """A full page of rows this reader is shown. Rows are dropped after the database query (system rows),
    so a plain ``LIMIT`` would answer short pages; this keeps reading until the page is full or the rows run
    out, and reports where it stopped (``next_offset``) and whether anything is left (``has_more``) — the
    hub's ``_visible_page``."""
    limit = entities_filter.limit
    db_offset = entities_filter.offset or 0
    page: list[Entity] = []
    has_more = False
    fetch = (limit + 1) if limit else None
    while True:
        batch_filter = entities_filter.model_copy(deep=True, update={"offset": db_offset or None, "limit": fetch})
        batch = await entity_model.get_all(batch_filter, source_entity)
        # Rows the store read but could not build are not in ``batch``; they still took their place in
        # the store's page, so they count into the next offset like a hidden row.
        rows_read = batch_filter.rows_read if batch_filter.rows_read is not None else len(batch)
        unreadable = max(rows_read - len(batch), 0)
        if unreadable and limit is not None and fetch > limit - len(page) + 1:
            # Where the unreadable rows sit in this batch is unknown, so the page must not close inside
            # it: read again just what the page still needs (+1), which the page cannot overrun.
            fetch = limit - len(page) + 1
            continue
        for entity in batch:
            if limit is not None and len(page) == limit:
                has_more = True
                break
            db_offset += 1
            if is_visible(entity):
                page.append(entity)
        else:
            db_offset += unreadable
            if fetch is not None and rows_read == fetch:
                fetch = max(fetch, limit * 4)  # rows were dropped: read further in bigger steps
                continue
        break
    next_cursor = None
    if has_more and page:
        # From the last row the reader SEES (a hidden row's sort values would leak through the cursor).
        order = [(field, direction) for spec in entities_filter.order_by for field, direction in spec.items()]
        next_cursor = encode_cursor(order, page[-1].model_dump(mode="json"))
    return ApiPageResponse[list[Entity]](data=page, has_more=has_more, next_offset=db_offset, next_cursor=next_cursor)


# noinspection PyUnusedLocal
async def handle_query_resource(request: Request):
    request_info = get_current_request_info()
    if not request_info:
        raise HTTPException(status_code=400, detail="invalid request info")
    if request_info.direct_resource_type is None:
        raise HTTPException(status_code=400, detail="resource not available for query")
    entity_model: type[Entity] | None = SchemaRegistry.get_entity_cls(request_info.direct_resource_type)
    if not entity_model:
        raise HTTPException(
            status_code=400,
            detail=f"Query resource error: Unknown entity type: {request_info.direct_resource_type}",
        )
    filter_params = request_info.request_parameters.get("filter", {})
    entities_filter = _parse_list_filter(request_info.request_parameters, entity_model.get_type())
    source_entity = request_info.target_entity_typeid
    if source_entity is None:  # TODO, We need to validate parent access
        source_entity = request_info.user
    if source_entity is None:
        raise HTTPException(status_code=400, detail="Invalid source entity")
    entities_filter.expand_auth_scopes = request_info.expand_auth_scopes
    entities_filter.expand_permissions = request_info.expand_permissions
    entities_filter.expand_is_private = request_info.expand_is_private
    entities_filter.expand_blobs = request_info.expand_blobs
    # Hide SDK-shipped system entities by default. Callers opt in with
    # ?include_system=true on the request (or include_system: true in the filter).
    include_system = _request_wants_system(request_info, filter_params)
    if not include_system:
        # The hidden rows are excluded by the QUERY, not after it: a row dropped afterwards still took its
        # place in the store's page, so ``offset`` counted rows the caller never saw and the page asked for
        # at ``offset + limit`` started back inside the previous one (1088 markdown docs beside 36 system
        # ones answered 36 duplicate rows over twelve ordered pages).
        entities_filter.match = _and_match(entities_filter.match, _NOT_SYSTEM)

    def is_visible(entity: Entity) -> bool:
        return include_system or not getattr(entity, "system", False)

    if entities_filter.limit is None and entities_filter.offset is None and entities_filter.after is None:
        _all = await entity_model.get_all(entities_filter, source_entity)
        return ApiSuccessResponse[list[Entity]](data=[e for e in _all if is_visible(e)])
    return await _visible_page(entity_model, entities_filter, source_entity, is_visible)


def _request_wants_system(request_info, filter_params) -> bool:
    """Return True when the caller asked to include system entities.

    Checked in three places (any one wins): ?include_system=1 query string,
    include_system key inside filter JSON body, or X-Include-System header.
    """

    def _truthy(v) -> bool:
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.lower() in ("1", "true", "yes", "on")
        return bool(v)

    params = getattr(request_info, "request_parameters", {}) or {}
    if _truthy(params.get("include_system")):
        return True
    return isinstance(filter_params, dict) and _truthy(filter_params.get("include_system"))


async def handle_get_by_id():
    request_info = get_current_request_info()
    if not request_info:
        raise HTTPException(status_code=400, detail="invalid request info")
    if request_info.target_entity_typeid is None:
        raise HTTPException(status_code=400, detail="target not available")
    entity_model, entity = await get_by_id(request_info.target_entity_typeid)
    # Schedule background record refresh (non-blocking)
    if entity is not None and hasattr(entity, "check_and_refresh_record"):
        import asyncio

        asyncio.create_task(entity.check_and_refresh_record())
    return ApiSuccessResponse[entity_model](data=entity)


@action.all(action_name="read", methods="get", types="all")
async def handle_get(request: Request):
    request_info = get_current_request_info()
    if not request_info:
        raise HTTPException(status_code=400, detail="invalid request info")
    if request_info.direct_resource_type is not None:
        return await handle_query_resource(request)
    if request_info.target_entity_typeid is not None:
        return await handle_get_by_id()
    raise HTTPException(status_code=400, detail="Invalid path for read action")


@action.all(action_name="delete", methods=["delete"], types="all")
async def handle_delete_by_id():
    request_info = get_current_request_info()
    if not request_info:
        raise HTTPException(status_code=400, detail="invalid request info")
    if request_info.target_entity_typeid is None:
        raise HTTPException(status_code=400, detail="target not available")
    target_typeid = request_info.target_entity_typeid
    if target_typeid.id is None:
        raise HTTPException(status_code=400, detail="missing entity id")
    entity_model: type[Entity] = SchemaRegistry.get_entity_cls(target_typeid.type)
    if not entity_model:
        raise HTTPException(
            status_code=400,
            detail=f"Delete error: Unknown entity type: {target_typeid.type}",
        )

    # A Hub message materializer runs detached from the HTTP request and may
    # already be in flight. Tombstone a Conversation before deleting its row so
    # that task cannot recreate the parent after this action returns.
    if target_typeid.type == BuiltinEntityType.CONVERSATION.value:
        from flow_sdk.cloud_client.hub_bridge import hub_ws_bridge  # noqa: PLC0415

        hub_ws_bridge.suppress_conversation_materialization(target_typeid.id)

    # Auto-propagate removal — symmetric with ``handle_create_entity``'s auto-share.
    # Create makes a ``remote`` child a hub ``is_child`` (the hub fans
    # ``child_created`` to the parent's watchers); delete must do the inverse:
    # remove the hub row so the hub fans ``child_deleted`` (remove_child) carried
    # on the parent. Without this the deletion never leaves the deleter's instance.
    # Server-owned, so the FE just calls delete (no ``Hub-Reflect`` opt-in). Non-fatal.
    # Scoped to ``is_child`` entities (a ``parent_type_id`` is set) — the mirror of
    # create's child-only auto-share; a top-level shared entity (no parent) keeps
    # its explicit ``unshare`` semantics and is not auto-removed from the hub here.
    entity = await entity_model.get_one({"id": target_typeid.id})
    if (
        entity is not None
        and not entity_model.owns_hub_delete  # its own delete asks the hub first, and fails loudly
        and getattr(entity, "remote", False)
        and getattr(entity, "parent_type_id", None)
    ):
        try:
            await entity.unshare(recursive=False)
        except Exception as e:  # noqa: BLE001
            if is_permission_refusal(e):
                service_log.error(
                    f"[delete] auto-unshare {target_typeid} REFUSED by the hub ({e}) — the local row is "
                    f"deleted but the hub row is not, so this deletion will never reach the peer. "
                    f"This is a permissions gap, not a transient failure; retrying will not help."
                )
            else:
                service_log.warn(f"[delete] auto-unshare {target_typeid} failed (non-fatal): {e}")

    try:
        if entity is not None and entity_model.owns_hub_delete:
            is_deleted = await entity.delete()  # already loaded: asks the hub first
        else:
            is_deleted = await entity_model.delete_by_id(target_typeid.id)
    except HubError as e:
        # By kind: a hub refusal keeps its status (403, 401), signed out 401, no hub 503, and
        # offline or a hub 5xx 502. The local row is kept, so the delete can be retried.
        raise HTTPException(status_code=e.http_status, detail=e.user_message()) from e
    # Removing the hub row above fans ``child_deleted`` back to this instance, which can drop the
    # local mirror before ``delete_by_id`` reaches it. A row that existed and is gone now was
    # deleted — by this request — so that is success, not a refusal.
    if not is_deleted and entity is not None and await entity_model.get_one({"id": target_typeid.id}) is None:
        is_deleted = True
    if not is_deleted:
        raise HTTPException(
            status_code=403,
            detail=f"Delete entity failed: {target_typeid.type}(id:{target_typeid.id})",
        )
    # The row is gone; an asset that owns its files takes them with it. Left on disk they are
    # still counted by the Assets menu (a file walk) over a list (the index) that no longer has them.
    remove_asset_files(target_typeid.type, getattr(entity, "asset_ref", None))
    own_folder = entity.own_file_root() if entity is not None else None
    if own_folder is not None:  # in the records store, which the call above never deletes from
        await asyncio.to_thread(shutil.rmtree, own_folder, ignore_errors=True)
    # A delete may answer what it removed (a cascade's ids); the route answers whether it did.
    return ApiSuccessResponse[bool](data=bool(is_deleted), message="Entity was deleted successfully.")


@action.all(action_name="update", methods=["put", "patch"], types="all")
async def handle_update_by_id(request: Request):
    request_info = get_current_request_info()
    if not request_info:
        raise HTTPException(status_code=400, detail="invalid request info")
    try:
        data = await request_info.get_post_data()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid data format for update: {e}")
    if request_info.target_entity_typeid is None:
        raise HTTPException(status_code=400, detail="target not available")
    if not data:
        raise HTTPException(status_code=400, detail="missing data for update")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="invalid data format for update")
    target_typeid = request_info.target_entity_typeid
    if target_typeid.id is None:
        raise HTTPException(status_code=400, detail="missing entity id")
    entity_model: type[Entity] = SchemaRegistry.get_entity_cls(target_typeid.type)
    if not entity_model:
        raise HTTPException(
            status_code=400,
            detail=f"Update error: Unknown entity type: {target_typeid.type}",
        )
    field_names = data.keys()
    fields_to_remove = []
    for field_name in field_names:
        if not entity_model.is_api_field(field_name):
            service_log.warning(f"Update warning: Invalid field: {field_name} for entity type: {target_typeid.type}")
            # raise HTTPException(
            #     status_code=400,
            #     detail=f"Update error: Invalid field: {field_name} for entity type: {target.type}",
            # )
            fields_to_remove.append(field_name)
    for field_name in fields_to_remove:
        del data[field_name]
    try:
        entity = await entity_model.update_by_id(target_typeid.id, data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not entity:
        raise HTTPException(
            status_code=403,
            detail=f"Entity not found to update: {target_typeid.type}(id:{target_typeid.id})",
        )

    return ApiSuccessResponse[entity_model](data=entity)


@action.get(action_name="record", types="all")
async def handle_record_action():
    request_info = get_current_request_info()
    if not request_info:
        raise HTTPException(status_code=400, detail="invalid request info")
    sub = (request_info.sub_path or "").strip("/")
    if sub != "refs":
        raise HTTPException(status_code=400, detail=f"Unknown record sub-action: {sub!r}")
    if request_info.target_entity_typeid is None:
        raise HTTPException(status_code=400, detail="target not available")

    entity_model, entity = await get_by_id(request_info.target_entity_typeid)
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")

    rec = await entity.get_record()
    if entity.own_file_root() is not None and not entity.asset_ref:
        # From before such a row had a file: it gets one when it is opened. Nothing about the row changed.
        with remote_reflection():
            await entity.save(notify=False)
        rec = await entity.get_record()
        rec.write_hash()  # indexed as written, or the next read would date the row by the new file
    if rec is None and getattr(entity, "uname", None):
        # Try by uname as well
        from flow_sdk.fs_store.fs_record import FSRecord

        rec = FSRecord.load_or_none(entity.type, entity.uname)
    if rec is None:
        return ApiFailResponse(message="Record not found", status_code=404)

    from flow_sdk.storage.asset_vfs import local_asset_vfs_binding

    # Only Git-publishable assets ARE entity-VFS records; a type that merely
    # keeps its files in its folder (``files_in_asset_folder``) keeps its refs.
    info = SchemaRegistry.get(entity.get_type())
    asset_binding = local_asset_vfs_binding(entity) if info is not None and info.git_publishable else None
    if asset_binding is not None:
        type_id = str(entity.typeid)
        return ApiSuccessResponse(
            data={
                "record_folder_ref": {
                    "path": "/",
                    "ref_type": "folder",
                    "read_only": False,
                    "type_id": type_id,
                },
                "main_ref": {
                    "path": asset_binding.main_ref,
                    "ref_type": "file",
                    "read_only": False,
                    "type_id": type_id,
                },
            }
        )

    # Other local records retain their filesystem provider (normally
    # compute_node-@local); their refs are not entity-VFS assets.
    record_folder_ref_dict = rec.record_folder_ref.to_dict() if rec.record_folder_ref is not None else None
    main_ref_dict = rec.main_ref.to_dict() if rec.main_ref is not None else None

    return ApiSuccessResponse(data={"record_folder_ref": record_folder_ref_dict, "main_ref": main_ref_dict})


#: Types whose birth path is not "POST the fields". The value is the verb that
#: IS correct, so the refusal tells the caller where to go instead of just no.
_ALTERNATE_BIRTH_PATH: dict[str, str] = {
    "source_item": "POST /api/v1/ingest/items (or `flow record create source_item`) — "
    "the ingestor owns this type's identity resolution and content digest",
}


def _uncreatable_reason(type_name: str | None) -> str | None:
    """``None`` when the generic create may proceed, else why it may not.

    Deliberately keyed on an explicit map rather than ``TypeInfo.creatable``:
    77 of 93 shipped types are ``creatable=False``, including ``agentic_process``,
    ``comment``, ``project`` and ``shell``, all of which are created through this
    route in normal operation. ``creatable`` is a UI affordance hint ("offer a
    New button"), not an API authorization flag — reading it here would break
    most of the app. Only types with a genuinely different birth path belong in
    the map above.
    """
    if not type_name:
        return None
    alternate = _ALTERNATE_BIRTH_PATH.get(type_name)
    return f"{type_name} cannot be created directly — use {alternate}" if alternate else None


@action.all(action_name="create", methods="post", types="all")
async def handle_create_entity(request: Request):
    request_info = get_current_request_info()
    if not request_info or request_info.direct_resource_type is None:
        err_msg = "Post not supported for this path"
        service_log.highlighted_error(err_msg)
        raise HTTPException(status_code=400, detail=err_msg)
    try:
        data = await request_info.get_post_data()
    except JSONDecodeError:
        data = {}
    except Exception as e:
        err_msg = f"Invalid request data: {e}"
        service_log.highlighted_error(err_msg)
        raise HTTPException(status_code=400, detail=err_msg)

    # Some types have a different birth path — SourceItem is minted by the
    # ingestor, which resolves it against its natural key and computes the
    # digest. Without this gate a caller can POST one here and get a row with an
    # empty digest and no stream/external id: it looks real, is FTS-indexed, and
    # never converges with what the poller writes. Permanent duplicates.
    problem = _uncreatable_reason(request_info.direct_resource_type)
    if problem:
        raise HTTPException(status_code=400, detail=problem)

    # Get the entity model using the new helper function
    entity_model = get_entity_model_from_registry(request_info.direct_resource_type)
    type_info = SchemaRegistry.get(request_info.direct_resource_type)
    data = dict(data)
    destination = data.pop("destination", None)
    try:
        sanitized_data = {}
        for key, value in data.items():
            # Fresh user-authorable owned assets always derive placement fields
            # from the addressed scope + TypeInfo. They are returned to clients
            # for navigation/filtering, but accepting them on create would let
            # a caller author outside (or mislabel) the selected Project/User.
            if (
                key in {"asset_ref", "parent_path", "project_id", "scope"}
                and type_info is not None
                and type_info.creatable
                and type_info.owns_main_ref
            ):
                # Placement comes from the URL for a type that owns its file —
                # `POST /graph/project/<id>/<type>` — never from the body. But
                # REFUSE rather than drop: silently ignoring a placement key
                # returns 200 for an asset that landed somewhere else entirely,
                # and the caller only finds out much later (a deploy that says
                # "Asset has no owning Project"). The UI already uses the scoped
                # route; this only reaches a hand-built call.
                if value:  # the caller actually asked for a placement
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"{key!r} cannot be set in the body for {request_info.direct_resource_type!r} — "
                            f"it owns its file, so its placement comes from the URL. "
                            f"POST to /api/v1/graph/project/<project_id>/{request_info.direct_resource_type} instead."
                        ),
                    )
                continue
            if not entity_model.is_api_field(key):
                service_log.highlighted_error(
                    f"None API field !!!: {key} for entity type: {request_info.direct_resource_type}"
                )
                continue
            sanitized_data[key] = value
        # An `id` that already names a row makes this an UPSERT, and
        # re-validating a PARTIAL body would re-derive every field the caller
        # omitted from the model's own defaults — silently overwriting stored
        # data. `Project` derives `fs_storage_mount_path` from `name`, so a
        # create carrying id+name and no mount RELOCATED an existing project to
        # `<agent_workspace_root()>/<name>`; the next PTY spawn (`os.makedirs(cwd)`)
        # then materialized that folder, which is why deleting it never stuck.
        # Merge onto the stored row through the same seam the UPDATE route uses.
        #
        # UNSCOPED creates only: a scoped one (`POST /graph/<parent>/<id>/<type>`)
        # must still reach `_dispatch_create_save` for parenting and hub
        # auto-share, so returning here would 200 an entity never attached to
        # its parent.
        incoming_id = sanitized_data.get("id")
        if (
            incoming_id
            and not request_info.target_entity_typeid
            and await entity_model.get_by_id(str(incoming_id)) is not None
        ):
            if destination is not None:
                raise HTTPException(status_code=400, detail="destination is only supported for a new asset")
            merged = await entity_model.update_by_id(
                str(incoming_id),
                {k: v for k, v in sanitized_data.items() if k not in ("id", "type")},
            )
            return ApiSuccessResponse[entity_model](data=merged)

        entity: Entity = entity_model.model_validate(sanitized_data)
        # Creation, like an update, must attach tags through the entity's
        # mutation seam once identity/ownership exists. In particular, a
        # message tag also records provenance and admits its automation queue.
        requested_tags = entity.tags if "tags" in sanitized_data else None
        if requested_tags is not None:
            entity.tags = []
        # Assign deterministic ID if entity is new (not yet in DB)
        if not entity.created_by:
            entity.id = entity_model.allocate_id(entity.model_dump())
    except ValidationError as e:
        err_msg = f"Invalid request data, missing required field: {e}"
        service_log.highlighted_error(err_msg)
        raise HTTPException(status_code=400, detail=err_msg)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    # Reject agent creation without a name
    if request_info.direct_resource_type == "subagent" and not getattr(entity, "name", None):
        raise HTTPException(status_code=400, detail="Agent must have a name")

    someone_typeid = request_info.someone_typeid
    if not someone_typeid:
        raise HTTPException(status_code=400, detail="invalid auth result")

    # Entity-level save validation (a `save()` raising ValueError, e.g. Tag's
    # reserved-root gate) is a client error, not a server fault — mapped once
    # around the whole branch dispatch so every create path agrees.
    try:
        if request_info.direct_resource_type == "conversation":
            # A scoped POST with a caller-supplied ID skips the ordinary upsert path.
            stored = await entity_model.get_by_id(entity.id) if incoming_id and request_info.target_entity_typeid else None
            if stored:
                stored.check_stream_inbox_parent_unchanged(entity.parent_conversation_id)
            else:
                await entity.validate_stream_inbox_parent(someone_typeid)
        if destination is not None:
            from flow_sdk.builtin.asset_creation import prepare_destination

            parent = await prepare_destination(entity, destination, request_info)
            entity = await _dispatch_create_save(entity, request_info, someone_typeid, destination_parent=parent)
        else:
            # A caller-supplied id is an identity minted elsewhere — never swap it
            # for a natural-key match.
            entity = await _dispatch_create_save(entity, request_info, someone_typeid, find_existing=not incoming_id)
        if requested_tags is not None:
            entity = await entity.set_tags(requested_tags)
    except AssetPathCollisionError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # TODO Turn off expand_permissions upon entity creation
    await entity.expand_permissions()

    return ApiSuccessResponse[Entity](data=entity)


_DEFAULT_CREATE_PARENT = object()


async def _dispatch_create_save(
    entity: Entity,
    request_info,
    someone_typeid,
    *,
    destination_parent=_DEFAULT_CREATE_PARENT,
    find_existing: bool = False,
) -> Entity:
    """The three create arms (standalone / visitor / parented), extracted so
    handle_create_entity can wrap them under one ValueError→400 mapping.

    ``find_existing``: a create answers with the row that already holds its natural
    key (``Entity.find_existing_for_create``) instead of a twin."""
    # A natural key names one row wherever the create is addressed — standalone or under a parent.
    if find_existing and (existing := await entity.find_existing_for_create()) is not None:
        return existing
    target_typeid = (
        request_info.target_entity_typeid
        if destination_parent is _DEFAULT_CREATE_PARENT
        else destination_parent.typeid
        if destination_parent is not None
        else None
    )
    if not target_typeid or target_typeid.type == User.get_type():
        entity = await entity.save(someone_typeid)
    elif target_typeid.type == Visitor.get_type():
        entity = await entity.save()
        await entity.set_visitor_roles([AuthRole.READER.value.lower()])
    else:
        target_entity: Entity | None = (
            await request_info.get_target_entity()
            if destination_parent is _DEFAULT_CREATE_PARENT
            else destination_parent
        )
        # we will not get to this if anymore because it is caught in the Authorizer: is_authorized_resource_request
        if not target_entity:
            err_msg = f"Invalid url path, Target entity not found:{request_info.parent_entity}"
            service_log.highlighted_error(err_msg)
            raise HTTPException(status_code=400, detail=err_msg)

        await target_entity.add_child_shared(entity, someone_typeid)
    return entity
