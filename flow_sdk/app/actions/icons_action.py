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

from pathlib import Path

from pydantic import ValidationError

from flow_sdk.actions.action_registry import action
from flow_sdk.app.actions.context_relations_action import display_name
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.tab_mark import set_tab_look
from flow_sdk.core import Entity
from flow_sdk.icons import icons
from flow_sdk.icons.drafts import add_drafts, save_draft, undo_draft
from flow_sdk.icons.own import set_icon
from flow_sdk.icons.save import icon_places
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.icon_draft_spec import IconDraftSpec
from flow_sdk.schema.data_spec.spec import validation_summary


def _refused(exc: ValueError | OSError) -> ApiResponse:
    """Why an icon was not saved, in words a person can act on."""
    if isinstance(exc, ValidationError):
        said = validation_summary(exc)
    else:
        # The folder: the file itself is often a temporary one nobody has heard of.
        said = f"Flowpad cannot write in {Path(exc.filename).parent}" if isinstance(exc, OSError) and exc.filename else str(exc)
    return ApiFailResponse(message=said, status_code=400)


@action.get(action_name="icons", types=None)
async def get_icons() -> ApiResponse:
    """Every icon pack this backend serves, in resolution order -- built-in and asset packs."""
    await icons.sync_indexed()
    return ApiSuccessResponse(data={"icon_packs": icons.payload()})


@action.post(action_name="icon-places", types="all")
async def get_icon_places(self: Entity) -> ApiResponse:
    """What this entity is called, and where an icon made for it can be saved, the default first. Body: ``{name?, tab?}``;
    ``file`` is the file an icon called ``name`` would become there, ``shown`` that path for a person. Writes nothing."""
    body = await get_current_request_info().get_post_data() or {}
    try:
        await icons.sync_indexed()
        places = [(place, place.file_for(str(body.get("name") or ""))) for place in await icon_places(self, tab=bool(body.get("tab")))]
    except (ValueError, OSError) as exc:
        return _refused(exc)
    said = [{"to": p.to, "name": p.name, "file": str(file), "shown": p.shown(file)} for p, file in places]
    return ApiSuccessResponse(data={"for": display_name(self), "places": said})


@action.post(action_name="icon-set", types="all")
async def post_icon_set(self: Entity) -> ApiResponse:
    """Make an icon that exists this entity's own. Body: ``{icon, color?}``; no icon = its type's again, and no
    ``color`` = the one it has."""
    body = await get_current_request_info().get_post_data() or {}
    try:
        await set_icon(self, str(body.get("icon") or "") or None, color=body.get("color"))
    except (ValueError, OSError) as exc:
        return _refused(exc)
    return ApiSuccessResponse(data=None)


@action.post(action_name="tab-mark", types=["agentic_process"])
async def post_tab_mark(self: AgenticProcess) -> ApiResponse:
    """Give this session's tab an icon or a color. Body: ``{icon?, color?}``; empty = as it was before anybody chose one.
    Answers what the tab has now, which is all an empty body does."""
    body = await get_current_request_info().get_post_data() or {}
    try:
        return ApiSuccessResponse(data=await set_tab_look(self, icon=body.get("icon"), color=body.get("color")))
    except ValueError as exc:
        return _refused(exc)


@action.post(action_name="icon-drafts", types=["agentic_process"])
async def post_icon_drafts(self: AgenticProcess) -> ApiResponse:
    """Add icons to the Icon Builder page beside this chat. Body: ``{drafts: [{name, svg | icon}], target?, tab?}``."""
    body = await get_current_request_info().get_post_data() or {}
    try:
        choices = [IconDraftSpec.model_validate(choice) for choice in body.get("drafts") or []]
        drafts = await add_drafts(self, choices, target=body.get("target"), tab=bool(body.get("tab")))
    except (ValueError, OSError) as exc:
        return _refused(exc)
    numbered = {str(number): draft.name for number, draft in enumerate(drafts.drafts, 1)}
    return ApiSuccessResponse(data={"for": drafts.target, "tab": drafts.tab, "icons_on_page": numbered})


@action.post(action_name="icon-save", types=["agentic_process"])
async def post_icon_save(self: AgenticProcess) -> ApiResponse:
    """Save one of this chat's icons and put it on what it is for. Body: ``{number, to?}``."""
    body = await get_current_request_info().get_post_data() or {}
    try:
        saved = await save_draft(self, int(body.get("number") or 0), body.get("to"))
    except (ValueError, OSError) as exc:
        return _refused(exc)
    return ApiSuccessResponse(data=saved.model_dump(mode="json"))


@action.post(action_name="icon-undo", types=["agentic_process"])
async def post_icon_undo(self: AgenticProcess) -> ApiResponse:
    """Take back what this chat saved: the old icon is there again, and the new one's file is gone."""
    try:
        await undo_draft(self)
    except (ValueError, OSError) as exc:
        return _refused(exc)
    return ApiSuccessResponse(data=None)
