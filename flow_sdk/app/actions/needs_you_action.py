"""``POST /api/v1/graph/needs-you-hide`` — Dismiss and Later on a "needs you" list.

Body: ``{"target", "basis", "until"?}`` (``NeedsYouMark``). Answers the mark; the lists read the marks themselves.
"""
from __future__ import annotations

from flow_sdk.actions import action
from flow_sdk.builtin.needs_you_mark import NeedsYouMark
from flow_sdk.request_context.json_body import read_json_body
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.utils.serialization import iso_to_datetime


@action.post(action_name="needs-you-hide", types=None)
async def needs_you_hide() -> ApiResponse:
    """Hide one item as it is now, for good or until a time."""
    body = await read_json_body(get_current_request_info())
    if isinstance(body, ApiFailResponse):
        return body
    try:
        until = iso_to_datetime(str(body["until"])) if body.get("until") else None
        mark = await NeedsYouMark.put(str(body.get("target") or ""), str(body.get("basis") or ""), until)
    except ValueError as exc:
        return ApiFailResponse(message=str(exc), status_code=400)
    return ApiSuccessResponse(data=mark.model_dump(mode="json"))
