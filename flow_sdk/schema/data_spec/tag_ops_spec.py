"""What the tag interface answers (``flow_sdk/builtin/tag.py``): the tree of one ontology, where a tag is used,
and what a rename did."""

from __future__ import annotations

from typing import ClassVar, Literal, Optional

from flow_sdk.schema.data_spec.spec import DataSpec

#: Who stands behind a tag, as with a statement: an agent offered it, a person of this project approved it, or
#: it is used across people and changes only together.
TagStatus = Literal["proposed", "stated", "agreed"]


class TagNodeSpec(DataSpec):
    """One tag of an ontology, as that ontology writes it."""

    spec_kind: ClassVar[str] = "tags.node"

    name: str
    #: The definition's row; None = the tag is only used, nobody defined it.
    id: Optional[str] = None
    title: Optional[str] = None
    description: Optional[str] = None
    color: Optional[str] = None
    icon_key: Optional[str] = None
    status: Optional[TagStatus] = None
    #: Flowpad's own: it is never changed here.
    system: bool = False
    stream_inbox: bool = False
    #: How many things carry exactly this tag.
    count: int = 0
    #: The names it was renamed from: a thing tagged with one of them gets this tag.
    was: list[str] = []


class TagTreeSpec(DataSpec):
    """Every tag of one ontology, defined or in use, by name. The dots are the tree."""

    spec_kind: ClassVar[str] = "tags.tree"

    project: Optional[str] = None
    tags: list[TagNodeSpec] = []


class TagUsageSpec(DataSpec):
    """Where a tag and the tags under it are kept: what a rename would change."""

    spec_kind: ClassVar[str] = "tags.usage"

    name: str
    count: int = 0
    #: How many of each: ``message``, ``automation``, ``code``, or an entity type.
    places: dict[str, int] = {}


class TagFailureSpec(DataSpec):
    """One file a rename could not change."""

    spec_kind: ClassVar[str] = "tags.failure"

    path: str
    reason: str


class TagRenameSpec(DataSpec):
    """A finished rename. With ``failed``, running it again finishes those files."""

    spec_kind: ClassVar[str] = "tags.rename"

    name: str
    was: str
    changed: int = 0
    failed: list[TagFailureSpec] = []
