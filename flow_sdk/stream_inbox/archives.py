"""Archive state a provider reports: mail put away there leaves the stream inbox's main views here.

``SourceItem.archived`` is the provider's state as last known; ``Conversation.archived_at`` is what
the person sees here. The rule is the one read state follows (``stream_inbox.reads.apply_state``): a
report that DIFFERS from ``SourceItem.archived`` is a change made at the provider and moves the
conversation; one that EQUALS it changed nothing there and is dropped, so it never undoes an archive
made here. A newer message revives the conversation, as with any archive.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from flow_sdk.stream_inbox.reads import apply_state


async def apply_archives(source: Any, items: Iterable[Any]) -> None:
    """Apply each archive report (an ``ArchiveData`` item) to the conversation of the message it names."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    async def follow(message: Any, archived: bool) -> bool:
        conv = await Conversation.get_one({"id": str(message.conversation_id)})
        if conv is None or conv.is_archived() == archived:
            return False
        conv.archived_at = datetime.now(timezone.utc) if archived else None
        await conv.save()
        return True

    await apply_state(source, items, "archived", follow, "provider-archive")
