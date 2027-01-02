"""Dismiss and Remind me on a "needs you" list.

- ``POST /api/v1/graph/needs-you-hide`` ``{"target", "basis"}``: Dismiss (``NeedsYouMark``). Answers the mark; the lists
  read the marks themselves. A session has its own (``AgenticProcess.dismiss``).
- ``POST /api/v1/graph/needs-you-remind`` ``{"target", "at", "name", "basis"?, "about"?, "prompt"?}``: off the list now,
  back at ``at`` (``builtin/reminder.py``).
  Removing a waiting one is the trigger's own ``cancel``.
"""
from __future__ import annotations

from flow_sdk.actions import action
from flow_sdk.builtin import reminder
from flow_sdk.builtin.needs_you_mark import NeedsYouMark
from flow_sdk.request_context.json_body import read_json_body
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.utils.serialization import iso_to_datetime


@action.post(action_name="needs-you-hide", types=None)
async def needs_you_hide() -> ApiResponse:
    """Hide one item as it is now."""
    body = await read_json_body(get_current_request_info())
    if isinstance(body, ApiFailResponse):
        return body
    try:
        mark = await NeedsYouMark.put(str(body.get("target") or ""), str(body.get("basis") or ""))
    except ValueError as exc:
        return ApiFailResponse(message=str(exc), status_code=400)
    return ApiSuccessResponse(data=mark.model_dump(mode="json"))


@action.post(action_name="needs-you-remind", types=None)
async def needs_you_remind() -> ApiResponse:
    """Hide one item now, and bring it back at a time."""
    body = await read_json_body(get_current_request_info())
    if isinstance(body, ApiFailResponse):
        return body
    words = {key: str(body.get(key) or "") for key in ("target", "name", "basis", "about", "prompt")}
    try:
        await reminder.remind(at=iso_to_datetime(str(body.get("at") or "")), **words)
    except ValueError as exc:
        return ApiFailResponse(message=str(exc), status_code=400)
    return ApiSuccessResponse(data=None)
