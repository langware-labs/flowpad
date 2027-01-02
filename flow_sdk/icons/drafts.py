"""The icons an Icon Builder chat draws: added to its page, saved from it, taken back (docs/icons.md, "An icon somebody
makes"). They are kept on the chat (``IconDraftsSpec``); ``icons.save`` writes the one that is chosen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable
from urllib.parse import urlencode

from flow_sdk.icons.registry import icon_ref_problem, icons
from flow_sdk.icons.save import Owner, check_drawing, put_icon, save_icon, undo_save
from flow_sdk.schema.data_spec.icon_draft_spec import IconDraftSpec, IconDraftsSpec, IconSavedSpec

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.core import Entity

#: The page's address (``ViewType.ICON_BUILDER``).
PAGE = "icon-builder"


def page_address(target: str = "", tab: bool = False) -> str:
    """The page for one thing: ``icon-builder?for=<typeid>[&tab=1]``."""
    said = {**({"for": target} if target else {}), **({"tab": "1"} if tab else {})}
    return f"{PAGE}?{urlencode(said)}" if said else PAGE


def drafts_of(process: "AgenticProcess") -> IconDraftsSpec:
    from flow_sdk.builtin.agentic_process.display_context import ICON_DRAFTS_KEY  # noqa: PLC0415

    return IconDraftsSpec.model_validate((process.context_data or {}).get(ICON_DRAFTS_KEY) or {})


async def _made_for(process: "AgenticProcess", drafts: IconDraftsSpec) -> "Entity":
    """What the icons are for; the chat itself when that is nothing in particular."""
    from flow_sdk.core import Entity  # noqa: PLC0415
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

    if not drafts.target:
        return process
    at = TypeId.to_typeid(drafts.target)
    if (entity := await Entity.load_by_type(at.type, at.id)) is None:
        raise ValueError("what this icon is for is not here any more")
    return entity


def _checked(choice: IconDraftSpec) -> IconDraftSpec:
    if choice.icon:
        if problem := icon_ref_problem(choice.icon):
            raise ValueError(problem)
        return choice
    return choice.model_copy(update={"tintable": check_drawing(choice.svg, choice.name)})


async def add_drafts(
    process: "AgenticProcess", choices: Iterable[IconDraftSpec], *, target: str | None = None, tab: bool = False
) -> IconDraftsSpec:
    """Add choices to the page beside this chat, and open the page when it is not there. ``target`` says what they are
    for when the page does not know yet; another thing than before starts a new page."""
    from flow_sdk.core.display_target import dock_target  # noqa: PLC0415

    await icons.sync_indexed()
    checked = [_checked(choice) for choice in choices]
    drafts = drafts_of(process)
    if target is not None and (target, tab) != (drafts.target, drafts.tab):
        drafts = IconDraftsSpec(target=target, tab=tab)
        await _made_for(process, drafts)  # raises when it is not here
    drafts = drafts.model_copy(update={"drafts": [*drafts.drafts, *checked]})
    await process.set_icon_drafts(drafts)
    page = await dock_target(page_address(drafts.target, drafts.tab))
    shown = (process.context_data or {}).get("last_shown") or {}
    if (shown.get("view_type"), shown.get("options") or {}) != (page["view_type"], page.get("options") or {}):
        await process.on_show(page, trigger="icon_draft")
    return drafts


async def save_draft(process: "AgenticProcess", number: int, to: Owner | None = None) -> IconSavedSpec:
    """Save choice ``number`` and put it on what it is for. Saying it twice saves it once."""
    drafts = drafts_of(process)
    if not 1 <= number <= len(drafts.drafts):
        raise ValueError(f"there is no number {number}: this chat has {len(drafts.drafts)} icons")
    if drafts.saved and drafts.chosen == number and to in (None, drafts.saved.to):
        return drafts.saved
    choice = drafts.drafts[number - 1]
    entity = await _made_for(process, drafts)
    if choice.svg:
        saved = await save_icon(entity, choice.svg, choice.name, to=to, tab=drafts.tab)
    elif drafts.target:
        before, pack = await put_icon(entity, choice.icon, tab=drafts.tab)
        saved = IconSavedSpec(icon=choice.icon, before=before, before_pack=pack)
    else:
        raise ValueError("Flowpad already has this icon: there is nothing to save")
    await process.set_icon_drafts(drafts.model_copy(update={"chosen": number, "saved": saved}))
    return saved


async def undo_draft(process: "AgenticProcess") -> None:
    """Take the saved icon back: what it was put on shows what it did before, and its file is gone."""
    drafts = drafts_of(process)
    if drafts.saved is None:
        return
    await undo_save(await _made_for(process, drafts), drafts.saved, tab=drafts.tab)
    await process.set_icon_drafts(drafts.model_copy(update={"chosen": None, "saved": None}))
