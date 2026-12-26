"""``icons`` graph action — hand the frontend the icon vocabulary.

The packs also ride along on ``/api/v1/graph/bootstrap`` (``icon_packs``), which
is where the frontend normally gets them: they are static and definitional, like
``types``, so they belong in the payload that is already fetched once at startup
rather than in a second round-trip.

This action exists for everything that is not that frontend — a standalone page,
a plugin, a script checking a name — and for a client that wants the packs
without the rest of a bootstrap. It is the same payload from the same registry.
"""

from __future__ import annotations

from flow_sdk.actions.action_registry import action
from flow_sdk.app.actions.context_relations_action import display_name
from flow_sdk.core import Entity
from flow_sdk.icons import icons
from flow_sdk.icons.own import set_icon
from flow_sdk.icons.save import icon_places, save_icon
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse


def _refused(exc: ValueError | OSError) -> ApiResponse:
    """Why an icon was not saved, in words a person can act on."""
    said = f"Flowpad cannot write in {exc.filename}" if isinstance(exc, OSError) and exc.filename else str(exc)
    return ApiFailResponse(message=said, status_code=400)


@action.get(action_name="icons", types=None)
async def get_icons() -> ApiResponse:
    """Every icon pack this backend serves, in resolution order -- built-in and asset packs."""
    await icons.sync_indexed()
    return ApiSuccessResponse(data={"icon_packs": icons.payload()})


@action.post(action_name="icon-places", types="all")
async def get_icon_places(self: Entity) -> ApiResponse:
    """What this entity is called, and where an icon made for it can be saved, the default first. Body: ``{tab?}``.
    Writes nothing."""
    body = await get_current_request_info().get_post_data() or {}
    places = await icon_places(self, tab=bool(body.get("tab")))
    return ApiSuccessResponse(data={
        "for": display_name(self), "places": [{"to": p.to, "name": p.name, "root": str(p.root)} for p in places],
    })


@action.post(action_name="icon-set", types="all")
async def post_icon_set(self: Entity) -> ApiResponse:
    """Make an icon that exists this entity's own. Body: ``{icon}``; empty = its type's icon again."""
    body = await get_current_request_info().get_post_data() or {}
    try:
        await set_icon(self, str(body.get("icon") or "") or None)
    except (ValueError, OSError) as exc:
        return _refused(exc)
    return ApiSuccessResponse(data=None)


@action.post(action_name="icon-save", types="all")
async def post_icon_save(self: Entity) -> ApiResponse:
    """Save an SVG as an icon and put it on this entity. Body: ``{svg, name, to?, tab?}``."""
    body = await get_current_request_info().get_post_data() or {}
    try:
        saved = await save_icon(
            self, str(body.get("svg") or ""), str(body.get("name") or ""), to=body.get("to"), tab=bool(body.get("tab")),
        )
    except (ValueError, OSError) as exc:
        return _refused(exc)
    return ApiSuccessResponse(data=saved)
