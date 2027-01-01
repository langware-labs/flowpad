"""The personal Stream Inbox's local conversation list."""

from flow_sdk.actions import action
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.stream_inbox.groups import StreamInboxGroupRequest, StreamInboxQuery
from flow_sdk.stream_inbox.projection import default_owner


@action.post(action_name="stream-inbox-groups", types=None)
async def stream_inbox_groups() -> ApiResponse:
    info = get_current_request_info()
    if not info:
        return ApiFailResponse(message="No request info", status_code=400)
    owner = await default_owner()
    if not owner or str(info.someone_typeid) != str(owner):
        return ApiFailResponse(message="Local Stream Inbox is unavailable", status_code=403)
    try:
        query = StreamInboxQuery.model_validate(await info.get_post_data() or {})
        page = await query.page(str(owner))
    except ValueError as exc:
        return ApiFailResponse(message=f"Invalid Stream Inbox query: {exc}", status_code=400)
    return ApiSuccessResponse(data=page.model_dump(mode="json"))


@action.post(action_name="stream-inbox-group", types=None)
async def stream_inbox_group() -> ApiResponse:
    """Group a conversation under another, move it to another group, or take it out
    (``parent_conversation_id: null``) — the menu's Ungroup and a drag both land here."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    info = get_current_request_info()
    if not info:
        return ApiFailResponse(message="No request info", status_code=400)
    owner = await default_owner()
    if not owner or str(info.someone_typeid) != str(owner):
        return ApiFailResponse(message="Local Stream Inbox is unavailable", status_code=403)
    try:
        asked = StreamInboxGroupRequest.model_validate(await info.get_post_data() or {})
        conversation = await Conversation.get_by_id(asked.conversation_id)
        if conversation is None:
            return ApiFailResponse(message="Conversation not found", status_code=404)
        await conversation.set_stream_inbox_parent(asked.parent_conversation_id, str(owner))
    except ValueError as exc:
        return ApiFailResponse(message=str(exc), status_code=400)
    return ApiSuccessResponse(data={
        "conversation_id": str(conversation.id), "parent_conversation_id": conversation.parent_conversation_id,
    })
