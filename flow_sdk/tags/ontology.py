"""Whose tag a name is. An ontology is a namespace, and the full tag is the identity.

A tag written bare belongs to where it is written: in a project it is that project's
(``--flow_drops--.orders.created``), on a thing in no project it is the person's own (no marker). So two
projects can use one name for two tags, and a rename in one never touches the other. Pure: no reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from flow_sdk.tags.grammar import join_namespace, normalize_tag, split_namespace, tag_is_within


@dataclass(frozen=True)
class TagOntology:
    """One project's ontology, or the person's own (the default). A project that declares no namespace
    shares the person's own."""

    ns: str = ""
    project_id: Optional[str] = None
    root: str = ""  # the project's folder

    def full(self, name: str) -> str:
        """The identity of ``name`` as written here."""
        return name if split_namespace(name)[0] else join_namespace(self.ns, name)

    def written(self, full: str) -> str:
        """How this ontology writes the tag ``full``: bare when it is its own."""
        ns, bare = split_namespace(full)
        return bare if ns and ns == self.ns else full

    def owns(self, full: str) -> bool:
        return (split_namespace(full)[0] or "") == self.ns


#: The person's own ontology: their messages, and everything in no project.
OWN = TagOntology()


@dataclass(frozen=True)
class TagMove:
    """``old`` and every tag under it (full names) become ``new``."""

    old: str
    new: str

    @classmethod
    def of(cls, old: str, new: str, at: TagOntology) -> "TagMove":
        """``old`` and ``new`` as written at ``at``."""
        return cls(at.full(normalize_tag(old)), at.full(normalize_tag(new)))

    def reaches(self, name: str, at: TagOntology) -> bool:
        """Whether ``name``, written at ``at``, is the tag or one under it."""
        return tag_is_within(at.full(name), self.old)

    def spelled(self, at: TagOntology) -> Optional[str]:
        """The text to look for at ``at``: the bare name where it is its own, the marked one elsewhere. The
        person's own tags have no marker, so in a project's things they are never written: None."""
        ns, bare = split_namespace(self.old)
        return bare if at.owns(self.old) else self.old if ns else None

    def full(self, full: str) -> str:
        return self.new + full[len(self.old):] if tag_is_within(full, self.old) else full

    def written(self, name: str, at: TagOntology) -> str:
        """``name`` after the move, spelled the way it was: with its marker, or bare."""
        if not self.reaches(name, at):
            return name
        moved = self.full(at.full(name))
        return moved if split_namespace(name)[0] else at.written(moved)
