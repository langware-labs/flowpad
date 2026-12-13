"""The personal Stream Inbox's local conversation list."""

from flow_sdk.actions import action
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.stream_inbox.groups import StreamInboxQuery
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
