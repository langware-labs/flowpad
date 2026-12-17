"""``data_source/<id>/step``, ``send`` and ``reply`` — a message channel's setup step and its sends. Moved out of
``builtin/data_source.py`` as they were."""

from __future__ import annotations

from flow_sdk.actions import action
from flow_sdk.builtin.source_messaging import _address_line
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse


@action.post(action_name="step", types=["data_source"])
async def step_action(self) -> ApiResponse:
    """POST /api/v1/graph/data_source/{id}/step ``{"step", "check"?, "probe"?, "values"?}`` — :meth:`step`.
    The answer is the ``ReturnedValue`` with a 200 either way: its exit code is the answer."""
    request_info = get_current_request_info()
    body = (await request_info.get_post_data() if request_info else None) or {}
    values = body.get("values") if isinstance(body.get("values"), dict) else {}
    answer = await self.step(
        str(body.get("step") or ""), check=bool(body.get("check")), probe=bool(body.get("probe")), values=values
    )
    return ApiSuccessResponse(data=answer.model_dump(mode="json"))


@action.post(action_name="send", types=["data_source"])
async def send_action(self) -> ApiResponse:
    """POST /api/v1/graph/data_source/{id}/send — one message into the channel.

    Body: ``{"to", "text", "thread_key"?, "subject"?, "in_reply_to"?, "cc"?, "html"?}`` — ``to`` / ``cc`` an
    address or a list of them (email). ``to`` is what the channel
    addresses (a chat, a channel id, an address); the source class reads it (``message_for``)."""
    body = await self._body()
    try:
        return ApiSuccessResponse(
            data=await self.send_text(
                to=_address_line(body.get("to")),
                cc=_address_line(body.get("cc")),
                html=str(body.get("html") or ""),
                text=str(body.get("text") or ""),
                thread_key=str(body.get("thread_key") or ""),
                subject=str(body.get("subject") or ""),
                in_reply_to=str(body.get("in_reply_to") or ""),
            )
        )
    except (ValueError, RuntimeError, NotImplementedError) as exc:
        return ApiFailResponse(message=str(exc))


@action.post(action_name="reply", types=["data_source"])
async def reply_action(self) -> ApiResponse:
    """POST /api/v1/graph/data_source/{id}/reply — answer one of this source's items.

    Body: ``{"item_id", "text"}``. Who the reply goes to is the channel's rule (``reply_spec``)."""
    body = await self._body()
    try:
        return ApiSuccessResponse(
            data=await self.reply_to_item(str(body.get("item_id") or ""), str(body.get("text") or ""))
        )
    except LookupError as exc:
        return ApiFailResponse(message=str(exc), status_code=404)
    except (ValueError, RuntimeError, NotImplementedError) as exc:
        return ApiFailResponse(message=str(exc))
