"""The icons an Icon Builder chat drew, and what was saved of them (docs/icons.md, "An icon somebody makes").

Kept on the chat, so its page finds them again after a reload. A drawing is only ever added: number 3 stays number 3.
"""

from __future__ import annotations

from typing import ClassVar, Optional

from pydantic import model_validator

from flow_sdk.schema.data_spec.spec import DataSpec


class IconDraftSpec(DataSpec):
    """One choice: a drawing (``svg``), or an icon Flowpad has (``icon``, its tag)."""

    spec_kind: ClassVar[str] = "icon.draft"

    #: What it shows, in a word or two.
    name: str
    svg: str = ""
    icon: str = ""
    #: The drawing takes the text's colour (``IconSpec.tintable``).
    tintable: bool = True

    @model_validator(mode="after")
    def _one_of_the_two(self) -> "IconDraftSpec":
        if bool(self.svg) == bool(self.icon):
            raise ValueError("a choice is either a drawing or an icon that exists")
        return self


class IconSavedSpec(DataSpec):
    """An icon that was saved and put on what it was made for, with what Undo puts back."""

    spec_kind: ClassVar[str] = "icon.saved"

    icon: str
    #: ``mine`` | ``project``; empty when the icon existed and nothing was written.
    to: str = ""
    #: What a person calls the place: ``My icons``, or the project's name.
    place: str = ""
    file: str = ""
    #: What was there before.
    before: str = ""
    before_pack: str = ""


class IconDraftsSpec(DataSpec):
    """Everything one chat drew for one thing."""

    spec_kind: ClassVar[str] = "icon.drafts"

    #: What the icons are for, a TypeId string; empty = nothing in particular.
    target: str = ""
    #: For its tab, not for the thing itself.
    tab: bool = False
    drafts: list[IconDraftSpec] = []
    #: The number of the choice that was saved (1 is the first), and what saving it did.
    chosen: Optional[int] = None
    saved: Optional[IconSavedSpec] = None
