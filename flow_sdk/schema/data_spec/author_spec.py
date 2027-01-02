"""``Author`` — who wrote a message, as the hub says it.

The hub writes it on a message beside ``sender_id``, which stays as it is for older apps. Only the hub writes it: a
client or a file bundle never can. Each part is a reference (``<type>-<id>``) or empty, and empty is an answer: nobody
is guessed.
"""
from __future__ import annotations

from typing import ClassVar

from flow_sdk.schema.data_spec.spec import DataSpec


class Author(DataSpec):
    spec_kind: ClassVar[str] = "core.author"

    #: Who acted: user- | identity- | context_graph- | visitor-<id> | "system". Empty: not known, or not told to you.
    principal: str = ""
    #: Who you see and click: user-<id> | agent-<id>. Empty: nobody.
    contact: str = ""
    #: For an agent, the person who answers for it: user-<id>.
    owner: str = ""
    #: The second party ("Eran, via prompt-runner"): shown, never used for trust or permission.
    via: str = ""
    #: Where it ran: deployment-<id> | compute_node-<id>. A fact, never an author.
    place: str = ""
    #: The name shown is a mask.
    masked: bool = False


__all__ = ["Author"]
