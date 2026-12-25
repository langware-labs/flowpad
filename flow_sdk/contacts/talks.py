"""Where the user and one person talk: every conversation they are in, on every channel."""

from __future__ import annotations

from typing import Iterable, Optional

from flow_sdk.contacts.identity import key_of, keys_of, like_patterns, participant_keys


def _people_in(conversation) -> set[str]:
    """The keys of everybody in ``conversation``: a Flowpad roster, a channel's participants, and the bare addresses
    of one stamped before names were kept."""
    keys = {key_of(conversation.channel, address) for address in conversation.address or []}
    return keys.union(keys_of(conversation.participants), *(participant_keys(m) for m in conversation.members or []))


async def conversations_with(keys: Iterable[str], limit: Optional[int] = None, *, channel: str = "") -> list:
    """The conversations somebody known by one of ``keys`` is in (on ``channel``, when one is given), the last one to
    get a message first."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp, any_like  # noqa: PLC0415

    keys = {k for k in keys if k}
    if not keys:
        return []
    match = any_like(*((field, p) for field in ("participants", "members", "address") for p in like_patterns(keys)))
    if channel:
        match = ExpressionNode(op=QueryOp.AND, operands=[ExpressionNode(channel=channel), match])
    rows = await Conversation.get_all(QueryFilter(match=match, order_by=[{"updated_date": "desc"}])) or []
    return [row for row in rows if not keys.isdisjoint(_people_in(row))][:limit]


__all__ = ["conversations_with"]
