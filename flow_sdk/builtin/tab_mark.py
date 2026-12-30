"""The look somebody gave a tab: its icon and its color (docs/icons.md, "A tab's icon and color").

One ``Annotation`` row on the thing the tab shows, drawn by the tab strip. The app's pickers write the same row
(``ui/src/hooks/use-entity-notes.ts``); ``mark_tab`` is the backend's one writer.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from flow_sdk.builtin.annotation import Annotation
from flow_sdk.icons.registry import icons

if TYPE_CHECKING:
    from flow_sdk.core import Entity

#: The colors the app's picker offers (``NOTE_COLOR_TOKENS`` in ``ui/src/components/notes/note-palette.ts``).
TAB_COLORS = ("yellow", "pink", "blue", "green", "orange", "violet", "red", "teal", "gray")


def check_color(color: str | None) -> None:
    """Raises ``ValueError`` when ``color`` is none the picker offers."""
    if color and color not in TAB_COLORS:
        raise ValueError(f"no color {color!r}: use one of {', '.join(TAB_COLORS)}")


def _look(data: dict[str, Any]) -> dict[str, str]:
    return {key: data.get(key) or "" for key in ("icon", "color")}


async def mark_tab(
    entity: "Entity", *, icon: str | None = None, color: str | None = None
) -> tuple[dict[str, str], dict[str, str]]:
    """Give ``entity``'s tab an icon, a color or both. ``None`` leaves it, empty takes it away. Answers the look it had
    and the one it has."""
    target = {"target_type": entity.get_type(), "target_id": str(entity.id), "subkind": "note"}
    marks = [note for note in await Annotation.get_all({"match": target}) if (note.data or {}).get("tab_color")]
    mark = max(marks, key=lambda note: note.iso_timestamp, default=None)
    data = mark.data if mark else {"tab_color": True}
    # Empty, not None: a field that is not sent stays what it was in an open window.
    after = {**data, **{key: value for key, value in (("icon", icon), ("color", color)) if value is not None}}
    if after != data:
        if any(_look(after).values()):
            mark = mark or Annotation(**target, iso_timestamp=datetime.now(timezone.utc).isoformat())
            mark.data = after
            await mark.save()
        elif mark:
            await mark.delete()  # a mark that says nothing: the tab is as it was
    return _look(data), _look(after)


async def set_tab_look(entity: "Entity", *, icon: str | None = None, color: str | None = None) -> dict[str, str]:
    """``mark_tab`` for names somebody typed. Answers what the tab has now, so with neither it only reads. Raises
    ``ValueError``, and changes nothing, when there is no such icon or color."""
    check_color(color)
    if icon and icon.isascii():  # anything else is an emoji, which is its own drawing
        await icons.sync_indexed()
        found = icons.resolve(icon)
        if found is None or found.degraded:
            raise ValueError(f"{icon!r} is not the name of an icon")
    _, now = await mark_tab(entity, icon=icon, color=color)
    return now
