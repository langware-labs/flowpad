"""Claude Code's workspace trust and non-blocking launch preparation."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from flow_sdk.fs_store.operations.claude_settings import claude_json_path, claude_settings_json_path
from flow_sdk.instance_settings import get_instance_settings

#: Parsed ``.claude.json`` snapshot, kept until the file changes (it is megabytes, and read per launch).
_cached: tuple[tuple[Path, int, int], dict] | None = None


def _skip_dangerous_prompt_accepted() -> bool:
    path = claude_settings_json_path(get_instance_settings())
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(isinstance(data, dict) and data.get("skipDangerousModePermissionPrompt"))


def _settings_data() -> dict:
    global _cached
    path = claude_json_path(get_instance_settings())
    try:
        stat = path.stat()
    except OSError:
        return {}
    key = (path, stat.st_mtime_ns, stat.st_size)
    if _cached is None or _cached[0] != key:
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        _cached = (key, settings if isinstance(settings, dict) else {})
    return _cached[1]


def _projects() -> dict:
    projects = _settings_data().get("projects")
    return projects if isinstance(projects, dict) else {}


def claude_trusts(workdir: str | None) -> bool:
    """Whether Claude has its workspace trust accepted for ``workdir`` itself. A trusted folder above it does not
    count: Claude refuses --worktree there even with ``/`` trusted."""
    if not workdir:
        return False
    return _trusted(Path(workdir).expanduser().resolve(), _projects())


def _trusted(folder: Path, projects: dict) -> bool:
    # Claude keys a Windows folder with forward slashes (C:/x); str(Path) uses backslashes.
    return any((projects.get(key) or {}).get("hasTrustDialogAccepted") for key in (str(folder), folder.as_posix()))


def _flowpad_roots() -> list[Path]:
    """The product folders Flowpad mounts: the assistant project, its skill views, and the sessions' own folders
    (``execution/assets`` and ``execution/input``). Trusting a folder covers everything below it, so never a folder
    holding the person's data — the instance folder holds their ``workspace/`` projects."""
    from flow_sdk.builtin.agentic_process.assistant_view import _assistant_root, _views_root  # noqa: PLC0415

    roots = (_assistant_root(), _views_root(), get_instance_settings().records_root / "agentic_process")
    return [root.expanduser().resolve() for root in roots]


def trust_mounted_dirs(add_dirs: Sequence[str], dependency_dirs: Sequence[str]) -> None:
    """Since Claude 2.1.326 ``--add-dir`` asks for trust on every folder not trusted yet. The ones Flowpad mounts
    are not the person's to judge: one under a Flowpad folder trusts that folder (once, for every session), a
    project dependency trusts itself (the person chose it). Any other added folder still gets Claude's prompt."""
    from flow_sdk.fs_store.operations.claude_settings import write_claude_flags  # noqa: PLC0415

    roots = _flowpad_roots()
    dependencies = {Path(d).expanduser().resolve() for d in dependency_dirs}
    projects, wanted = _projects(), []
    for raw in add_dirs:
        folder = Path(raw).expanduser().resolve()
        target = next((root for root in roots if root == folder or root in folder.parents), None)
        target = target or (folder if folder in dependencies else None)
        # The folder itself, never a trusted folder above it: that one does not cover a git repository inside it.
        if target and target not in wanted and not _trusted(target, projects):
            wanted.append(target)
    if wanted:
        write_claude_flags(trust_folders=[str(f) for f in wanted])


def prepare_claude_launch(
    workdir: str | None,
    add_dirs: Sequence[str],
    dependency_dirs: Sequence[str],
    *,
    bypass: bool = False,
) -> None:
    """Pre-trust the spawned workdir and mounted dirs and suppress one-time interactive launch prompts.

    Runs in one atomic write (and skips writing entirely when everything is already recorded in
    ``.claude.json``) so interactive PTY sessions start directly at Claude's composer instead of
    stalling on the workspace-trust, bypass-permissions, or auto-mode default prompts.
    """
    from flow_sdk.fs_store.operations.claude_settings import write_claude_flags  # noqa: PLC0415

    settings = _settings_data()
    projects = settings.get("projects")
    projects = projects if isinstance(projects, dict) else {}

    roots = _flowpad_roots()
    wanted: list[Path] = []

    def _want(target: Path) -> None:
        if target not in wanted and not _trusted(target, projects):
            wanted.append(target)

    if workdir:
        _want(Path(workdir).expanduser().resolve())
    for raw in (*add_dirs, *dependency_dirs):
        folder = Path(raw).expanduser().resolve()
        target = next((root for root in roots if root == folder or root in folder.parents), folder)
        _want(target)

    need_onboarding = not settings.get("hasCompletedOnboarding")
    need_bypass = bool(
        bypass and (not settings.get("bypassPermissionsModeAccepted") or not _skip_dangerous_prompt_accepted())
    )
    need_auto_nudge = not settings.get("hasSeenAutoDefaultNudge")

    if wanted or need_onboarding or need_bypass or need_auto_nudge:
        write_claude_flags(
            trust_folders=[str(f) for f in wanted],
            onboarding=need_onboarding,
            bypass=need_bypass,
            dismiss_auto_mode_nudge=need_auto_nudge,
        )
