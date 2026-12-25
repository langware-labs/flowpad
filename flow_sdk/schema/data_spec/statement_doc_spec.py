"""What a markdown doc's row keeps about its ``statements`` blocks — kind ``lw.statement_doc``.

Derived from the document text each time it is indexed (``assets/types/markdown.py``), never written to the
file. A doc with at least one block is SHOWN as the type ``statement_doc`` ("Statements") while its stored type
stays ``markdown`` (``TypeInfo.view_of``). The blocks themselves are ``lw_spec.StatementsBlockSpec``.
"""

from __future__ import annotations

from typing import ClassVar

from flow_sdk.schema.data_spec.lw_spec import StatementsBlockSpec
from flow_sdk.schema.data_spec.spec import DataSpec


class StatementBlockSummarySpec(DataSpec):
    """One block: its tag, and how many of its statements have each basis."""

    spec_kind: ClassVar[str] = "lw.statement_doc.block"

    #: Empty when the block has a mistake in it: it still makes the doc a statements doc.
    tag: str = ""
    stated: int = 0
    proven: int = 0
    proposed: int = 0
    #: Statements that name no basis.
    unmarked: int = 0


class StatementDocSpec(DataSpec):
    """The doc's heading and its blocks, in the order they are written. No blocks: an ordinary doc."""

    spec_kind: ClassVar[str] = "lw.statement_doc"

    #: The document's first ``#`` heading.
    heading: str = ""
    blocks: list[StatementBlockSummarySpec] = []


class PlacedBlockSpec(DataSpec):
    """A block with the doc it is written in, as the app reads a project's blocks: never stored."""

    spec_kind: ClassVar[str] = "lw.statement_doc.placed"

    #: The doc's row id, and the title it is shown by.
    doc_id: str
    doc_title: str = ""
    block: StatementsBlockSpec
