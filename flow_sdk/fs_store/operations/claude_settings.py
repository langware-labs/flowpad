"""Mutations on ``~/.claude.json`` (Claude Code's user settings file).

Relocated from the deleted ``system_profile/settings.py``. This is a write
operation, not a filesystem scan — it does not belong in the indexer.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path

from flow_sdk.capsules.atomic import capsule_lock
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.instance_settings.base_settings import pinned_claude_config_dir
from flow_sdk.instances.atomic import write_json_atomic


def claude_json_path() -> Path:
    """The ``.claude.json`` a spawned Claude worker reads: ``<claude_home>/.claude.json`` when Flowpad pins its
    ``CLAUDE_CONFIG_DIR`` (``pinned_claude_config_dir``, the rule ``apply_worker_env`` follows), else ``~/.claude.json``."""
    pinned = pinned_claude_config_dir(get_instance_settings().claude_home)
    return pinned / ".claude.json" if pinned is not None else Path.home() / ".claude.json"


def clear_skill_usage() -> int:
    """Clear all skill usage counters from ``.claude.json``.

    Returns the number of entries cleared.
    """
    claude_json = claude_json_path()
    if not claude_json.exists():
        return 0

    with open(claude_json, "r", encoding="utf-8") as f:
        data = json.load(f)

    cleared = len(data.get("skillUsage", {}))
    data["skillUsage"] = {}

    with open(claude_json, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

    return cleared


def claude_project_key(folder: str) -> str:
    """The key Claude gives ``folder`` in ``.claude.json``'s ``projects`` map (forward slashes on Windows)."""
    resolved = Path(folder).expanduser().resolve()
    return resolved.as_posix() if os.name == "nt" else str(resolved)


def write_claude_flags(
    *,
    trust_folders: Sequence[str] = (),
    onboarding: bool = False,
    bypass: bool = False,
    dismiss_auto_mode_suggestions: bool = False,
) -> None:
    """Write Claude Code launch-prompt answers to ``.claude.json`` (atomic; a corrupt file raises, untouched).

    Both files are resolved first: the atomic write replaces its path, so a symlink (a dotfiles repo) would turn into
    a regular file."""
    path = claude_json_path().resolve()
    with capsule_lock(path):
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        for trust_folder in trust_folders:
            data.setdefault("projects", {}).setdefault(claude_project_key(trust_folder), {})["hasTrustDialogAccepted"] = True
        if onboarding:
            data.update(hasCompletedOnboarding=True, theme=data.get("theme", "dark"))
        if bypass:
            data["bypassPermissionsModeAccepted"] = True
        if dismiss_auto_mode_suggestions:  # Claude's "Make auto mode your default permission mode?", answered No
            data["hasSeenAutoDefaultNudge"] = True
        write_json_atomic(path, data)
    if bypass:
        # Claude Code 2.1+ reads skipDangerousModePermissionPrompt from <claude_home>/settings.json
        # instead of re-migrating bypassPermissionsModeAccepted from .claude.json once migrationVersion >= 14.
        settings_path = get_instance_settings().claude_settings_json_path.resolve()
        with capsule_lock(settings_path):
            sdata = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
            if not sdata.get("skipDangerousModePermissionPrompt"):
                sdata["skipDangerousModePermissionPrompt"] = True
                write_json_atomic(settings_path, sdata)
