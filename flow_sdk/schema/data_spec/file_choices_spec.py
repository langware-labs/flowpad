"""``FileChoices`` — a clicked file name that several files have: the person picks one.

``resolve_display_link`` finds them (``flow_sdk/core/display_link.py``); the UI lists them at
the click (``ui/src/components/links/FileChoiceMenu.tsx``) and opens the picked path.
"""

from __future__ import annotations

from typing import Literal

from flow_sdk.schema.data_spec.spec import DataSpec


class FileChoice(DataSpec):
    #: Absolute: what opens.
    path: str
    #: What tells it from the others: its folder, from the searched one down.
    folder: str


class FileChoices(DataSpec):
    kind: Literal["files"] = "files"
    #: Newest first.
    files: list[FileChoice]
