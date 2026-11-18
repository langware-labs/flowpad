"""Mutations on ``~/.claude.json`` (Claude Code's user settings file).

Relocated from the deleted ``system_profile/settings.py``. This is a write
operation, not a filesystem scan — it does not belong in the indexer.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path

from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.instances.atomic import write_json_atomic


def write_claude_flags(*, trust_folders: Sequence[str] = (), onboarding: bool = False, bypass: bool = False) -> None:
    """The launch card's fixes, written as Claude's own answers (atomic; a corrupt file raises, untouched)."""
    path = get_instance_settings().user_home / ".claude.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for trust_folder in trust_folders:  # Claude keys a Windows folder with forward slashes
        folder = Path(trust_folder).expanduser().resolve()
        data.setdefault("projects", {}).setdefault(folder.as_posix() if os.name == "nt" else str(folder), {})["hasTrustDialogAccepted"] = True
    if onboarding:
        data.update(hasCompletedOnboarding=True, theme=data.get("theme", "dark"))
    if bypass:
        data["bypassPermissionsModeAccepted"] = True
    write_json_atomic(path, data)
