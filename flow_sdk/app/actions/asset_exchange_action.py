"""``conversation.assets`` over HTTP (``flow_sdk/asset_exchange``): the lines a conversation shows, and the verbs."""

from __future__ import annotations

from flow_sdk.actions.action_registry import action
from flow_sdk.asset_exchange import ExchangeRefused
from flow_sdk.builtin.conversation import Conversation, SendRefused
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse


@action.get(action_name="assets", types=["conversation"])
async def conversation_assets(self: Conversation) -> ApiResponse:
    """``GET /graph/conversation/<id>/assets``: one line per asset the conversation names. ``?wait=true`` waits for
    the hub's answer about each; without it an asset not asked about yet is ``checking``."""
    wait = str(get_current_request_info().request_parameters.get("wait") or "").lower() == "true"
    return ApiSuccessResponse(data=[line.model_dump(mode="json") for line in await self.assets.list(wait=wait)])


@action.post(action_name="asset-exchange", types=["conversation"])
async def conversation_asset_exchange(self: Conversation) -> ApiResponse:
    """``POST /graph/conversation/<id>/asset-exchange`` ``{verb, asset: "<type>-<id>", text?, include_gitignored?}``.
    ``need`` / ``request`` / ``share`` answer ``{flow_message_id}``, ``install`` answers ``{typeid}``: the asset here."""
    body = await get_current_request_info().get_post_data() or {}
    verb, asset, text = (str(body.get(key) or "").strip() for key in ("verb", "asset", "text"))
    assets = self.assets
    try:
        if verb == "need":
            sent = await assets.need(asset, text=text)
        elif verb == "request":
            sent = await assets.request(asset, text=text)
        elif verb == "share":
            sent = await assets.share(asset, text=text, include_gitignored=body.get("include_gitignored") is True)
        elif verb == "install":
            return ApiSuccessResponse(data={"typeid": await assets.install(asset)})
        elif verb == "remove":
            await assets.remove(asset)
            return ApiSuccessResponse(data=None)
        else:
            return ApiFailResponse(message=f"no such verb: {verb!r}", status_code=400)
    except PermissionError as exc:
        return ApiFailResponse(message=str(exc), status_code=403)
    except (ExchangeRefused, SendRefused) as exc:
        return ApiFailResponse(message=str(exc), status_code=409, data=getattr(exc, "data", None))
    return ApiSuccessResponse(data={"flow_message_id": str(sent.id)})
