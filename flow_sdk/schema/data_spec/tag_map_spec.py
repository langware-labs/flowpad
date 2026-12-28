"""A tag map: the tags that cover a subject, each with the things it belongs on (the ``langit`` skill's ``map``).

A PROPOSAL: making it writes nothing. The Tag map screen (``ui/src/components/tags/map/``) lays it over the project's
tags, and a person approves each new one there. The file holds only what is not saved: which tags the project has, and
what they say, is read live, never stored here.
"""

from __future__ import annotations

from typing import ClassVar, Optional

from pydantic import Field, field_validator, model_validator

from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.tags.grammar import normalize_tag, split_namespace


class MappedTagSpec(DataSpec):
    """One tag of a map, and what it says about itself when the project does not have it yet."""

    spec_kind: ClassVar[str] = "tags.map.tag"

    #: As the project writes it, with no marker: a map is of one project.
    name: str
    title: Optional[str] = None
    description: Optional[str] = None
    color: Optional[str] = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    icon_key: Optional[str] = None
    #: The typeids of the things it goes on (``markdown-<id>``), once each. One it was put on leaves the list.
    items: list[str] = Field(default_factory=list)
    #: Saved by an approval on this map: the things it was put on. The screen offers to take that back.
    approved: Optional[list[str]] = None

    @field_validator("name")
    @classmethod
    def _own_name(cls, value: str) -> str:
        if normalize_tag(value) != value or split_namespace(value)[0]:
            raise ValueError(f"{value!r} is not a tag as its own project writes it")
        return value


class TagMapSpec(DataSpec):
    """The tags that cover ``subject``, in one project."""

    spec_kind: ClassVar[str] = "tags.map"
    title_field: ClassVar[str] = "subject"

    #: What was read, in a few words: the screen's title.
    subject: str
    #: The project (id) the names are written in; None = the person's own tags.
    project: Optional[str] = None
    #: What the things are called, more than one of them: ``documents``, ``conversations``.
    noun: str = "documents"
    tags: list[MappedTagSpec] = Field(default_factory=list)

    @model_validator(mode="after")
    def _once_each(self) -> "TagMapSpec":
        names = [tag.name for tag in self.tags]
        if twice := sorted({name for name in names if names.count(name) > 1}):
            raise ValueError(f"{', '.join(twice)} is in the map twice")
        for tag in self.tags:
            if len(set(tag.items)) != len(tag.items):
                raise ValueError(f"{tag.name} names the same thing twice")
        return self


__all__ = ["MappedTagSpec", "TagMapSpec"]
