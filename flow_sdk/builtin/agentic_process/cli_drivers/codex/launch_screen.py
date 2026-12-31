"""Codex's launch question and its ready sign: the driver's ``launch_screen`` hook (ANSI-stripped text)."""

from __future__ import annotations

import asyncio
import re

# Codex paints its banner and an empty composer while it still loads, and only then asks to trust the folder: an
# Enter typed on that banner can answer the question. Since 0.178 it says its own state (OSC 7501, kept by
# ``strip_pty_controls``); before, the status line, ``<model> · <folder>``, is what only a loaded one paints.
READY = re.compile(r"\[state=idle|·\s*(?:~|/|[A-Za-z]:\\)")
_SCREEN = re.compile(
    r"(\[state=blocked\S*id=startup/trust|Trust\s*and\s*continue|Do\s*you\s*trust\s*the\s*contents)"
    rf"|({READY.pattern})"
)


def classify(text: str) -> str | None:  # the latest of the two on screen
    last = None
    for last in _SCREEN.finditer(text):
        pass
    return last and ("folder_not_trusted" if last.group(1) else "ready")


def trust_prompt_folder(text: str) -> str | None:
    return None  # it asks about the session's own folder


async def apply_launch_fix(fix: str, folder: str | None) -> None:
    from flow_sdk.fs_store.operations.project_cleanup import trust_codex_project  # noqa: PLC0415

    if fix == "trust_folder" and folder:
        await asyncio.to_thread(trust_codex_project, folder)
