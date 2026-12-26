"""The app a conversation needs (``conversation.assets.need`` of a conversation app), kept on its row: every screen that
names the conversation draws the app's icon, and an open one is shown through the app once it is on this machine.

Read from what the messages say and what is here (``flow_sdk.asset_exchange``) whenever either changes; ``refresh`` is the
one writer of ``Conversation.required_app``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.schema.types import EntityType

if TYPE_CHECKING:
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.builtin.flow_message import FlowMessage

logger = logging.getLogger(__name__)


class RequiredApp(DataSpec):
    """The app a conversation needs: as everyone in it names it, and the one it is on this machine."""

    typeid: str
    name: str
    #: Its typeid here; "" until it is installed.
    local: str = ""


async def refresh(conversation_id: str) -> None:
    """Put on the conversation's row the app it needs, and which one it is here."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.core.entity.projected_fields import PROJECTION_SENTINEL  # noqa: PLC0415

    conversation = await Conversation.get_one({"id": conversation_id})
    if conversation is None:
        return
    app = await _needed(conversation)
    if app == conversation.required_app:
        return
    async with Conversation.held(conversation_id) as stored:
        if stored is not None:
            stored._set_projection("required_app", app, PROJECTION_SENTINEL)
            await stored.save()


async def _needed(conversation: "Conversation") -> Optional[RequiredApp]:
    """The newest one. One that is here and is no conversation app is only an asset the conversation needs."""
    from flow_sdk.asset_exchange.possession import find_here  # noqa: PLC0415
    from flow_sdk.builtin.faas.webapp_spec import is_conversation_app  # noqa: PLC0415

    for asset in reversed(await conversation.assets.needed(EntityType.MICRO_APP)):
        here = await find_here(asset)
        if here is None or is_conversation_app(here.kind):
            return RequiredApp(typeid=asset.typeid, name=asset.label, local=str(here.typeid) if here is not None else "")
    return None


async def message_stored(message: "FlowMessage") -> None:
    """A message is in its conversation, however it came: one's own, live, or caught up after being offline. Never
    raises: the message is there."""
    from flow_sdk.builtin.flow_message import carried_value  # noqa: PLC0415
    from flow_sdk.schema.data_spec.asset_exchange_spec import ASSET_NEED_TYPE  # noqa: PLC0415

    if not message.conversation_id or not carried_value(message.attachment, ASSET_NEED_TYPE):
        return
    try:
        await refresh(str(message.conversation_id))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[required-app] conversation %s was not read again: %s", message.conversation_id, exc)


async def _on_exchange(event) -> None:
    from flow_sdk.tags.envelope import parse_target  # noqa: PLC0415

    if (event.data or {}).get("here"):
        await refresh(parse_target(event.target)[1])


async def _on_app(_event) -> None:
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    needs_one = QueryFilter(match=ExpressionNode(op=QueryOp.IS_NOT_NULL, operands=["required_app"]))
    for conversation in await Conversation.get_all(needs_one) or []:
        await refresh(str(conversation.id))


_UNSUBSCRIBE: list = []


def start() -> None:
    """Hear what changes it beside a message: an install or a removal, a web app that came or went some other way.
    Idempotent."""
    if _UNSUBSCRIBE:
        return
    from flow_sdk.asset_exchange.status import CHANGED_TAG  # noqa: PLC0415
    from flow_sdk.tags import on_tag  # noqa: PLC0415

    _UNSUBSCRIBE.extend(
        [
            on_tag(CHANGED_TAG, _on_exchange),
            on_tag("entity.created", _on_app, target=f"{EntityType.MICRO_APP}:*"),
            on_tag("entity.deleted", _on_app, target=f"{EntityType.MICRO_APP}:*"),
        ]
    )
