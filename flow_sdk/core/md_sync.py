"""Run ``syncmd`` on a project folder and answer with a :class:`MdSyncStatusSpec`.

``syncmd`` is an optional command-line tool. Everything that can go wrong with it — not
installed, too old, not a git repository, a failed run — is a ``state`` of the answer, never an
exception: a missing tool is a warning in the footer, not a broken screen.
"""

from __future__ import annotations

import asyncio
import difflib
import itertools
import json
import logging
import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from flow_sdk.schema.data_spec.md_sync_spec import (
    MdSyncProjectSpec,
    MdSyncProjectsSpec,
    MdSyncStaleSpec,
    MdSyncState,
    MdSyncStatusSpec,
    MdSyncUnsyncedSpec,
)
from flow_sdk.utils.git import find_project_root
from flow_sdk.utils.semver import Semver, compare_semver, string2semver

if TYPE_CHECKING:
    from flow_sdk.builtin.project import Project

logger = logging.getLogger(__name__)

EXECUTABLE = "syncmd"
#: The first version with ``sync --group`` and the synced ``sources`` in its report.
MIN_VERSION = Semver(0, 4, 0, "")
#: Scoped: npm refuses the bare name "syncmd" as too close to "syncso".
INSTALL_HINT = "npm install -g @langware/syncmd"

_STALE = {"propagated", "diverged_resolved", "conflict"}
_WRITES = {"write", "create", "delete"}

#: The installed executable's version, kept until the file changes: ``(path, mtime) → output``.
_version: tuple[tuple[str, float], str] | None = None


async def _run(exe: str, *args: str) -> tuple[int, str, str]:
    """Run ``exe`` with an argument list (no shell). ``-1`` when it could not be started."""
    try:
        proc = await asyncio.create_subprocess_exec(
            exe, *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except OSError as e:
        return -1, "", str(e)
    out, err = await proc.communicate()
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _error(code: int, out: str, err: str) -> MdSyncStatusSpec:
    return MdSyncStatusSpec(state=MdSyncState.ERROR, detail=(err or out).strip() or f"syncmd exited with {code}")


async def _version_of(exe: str) -> str:
    """What ``exe --version`` prints ("" when it fails), asked once per installed file."""
    global _version
    key = (exe, os.stat(exe).st_mtime)
    if _version and _version[0] == key:
        return _version[1]
    code, out, _ = await _run(exe, "--version")
    if code != 0:
        return ""
    _version = (key, out)
    return out


async def _tool(root: str | None) -> tuple[str, MdSyncStatusSpec | None]:
    """The executable to run, or the status that says why there is nothing to run."""
    if not root or not Path(root).is_dir() or not find_project_root(root):
        return "", MdSyncStatusSpec(state=MdSyncState.NOT_A_REPO)
    # ``which`` applies the platform's rules: ``syncmd.exe`` and npm's ``syncmd.cmd`` on Windows.
    exe = shutil.which(EXECUTABLE)
    if not exe:
        return "", MdSyncStatusSpec(state=MdSyncState.UNAVAILABLE, install_hint=INSTALL_HINT)
    found = string2semver(await _version_of(exe))
    if not found:
        return "", MdSyncStatusSpec(state=MdSyncState.ERROR, detail="syncmd --version gave no version")
    if compare_semver(found, MIN_VERSION) < 0:
        version = f"{found.major}.{found.minor}.{found.patch}"
        return "", MdSyncStatusSpec(state=MdSyncState.OUTDATED, version=version, install_hint=INSTALL_HINT)
    return exe, None


async def _report(exe: str, *args: str) -> dict | MdSyncStatusSpec:
    """A syncmd JSON report, or the error status when it gave none."""
    code, out, err = await _run(exe, *args, "--json")
    try:
        report = json.loads(out)
    except ValueError:
        report = None
    if not isinstance(report, dict):
        logger.warning("syncmd %s failed (exit %s): %s", args[0], code, err.strip())
        return _error(code, out, err)
    return report


#: How many changed lines a stale group's preview shows.
_PREVIEW_LINES = 6


def _preview(root: Path, source: str, target: str) -> list[str]:
    """The first changed lines between ``target`` (as it is) and ``source`` (what it becomes)."""
    def lines(path: str) -> list[str]:
        try:
            return (root / path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []

    if not source or not target:
        return []
    diff = difflib.unified_diff(lines(target), lines(source), lineterm="", n=0)
    changed = (line for line in diff if line[:1] in "+-" and not line.startswith(("+++", "---")))
    return list(itertools.islice(changed, _PREVIEW_LINES))


def _status(report: dict, root: str) -> MdSyncStatusSpec:
    stale = []
    for group in report.get("groups") or []:
        if group.get("status") not in _STALE:
            continue
        targets = [m.get("path", "") for m in group.get("mounts") or [] if m.get("action") in _WRITES]
        source = str(group.get("winner_path") or "")
        stale.append(
            MdSyncStaleSpec(
                name=str(group.get("name") or ""),
                kind=str(group.get("type") or ""),
                source=source,
                targets=targets,
                preview=_preview(Path(root), source, targets[0] if targets else ""),
            )
        )
    unsynced = [
        MdSyncUnsyncedSpec(
            source=str(u.get("source") or ""), kind=str(u.get("kind") or ""), paths=list(u.get("paths") or [])
        )
        for u in report.get("unconfigured") or []
    ]
    active = [str(s) for s in report.get("sources") or []]
    return MdSyncStatusSpec(state=MdSyncState.OK, stale=stale, unsynced=unsynced, active=active)


async def _plan(exe: str, root: str) -> MdSyncStatusSpec:
    report = await _report(exe, "plan", root)
    # The preview reads the repository's files: off the loop.
    return await asyncio.to_thread(_status, report, root) if isinstance(report, dict) else report


async def status(root: str | None) -> MdSyncStatusSpec:
    """What a sync of the project at ``root`` would do. Writes nothing."""
    exe, refused = await _tool(root)
    return refused or await _plan(exe, str(root))


class Repo(NamedTuple):
    """One repository to ask about: the open project's, or a package's it uses."""

    name: str
    root: str
    package: bool = False


#: How many repositories are asked about at once.
_AT_ONCE = 4


async def repos_of(project: "Project | None") -> list[Repo]:
    """The project's own repository, then one per package it uses, each repository once.

    syncmd always works on a whole repository, so a package is its repository: two packages in one
    show once, and one inside the project's own adds nothing.
    """
    from flow_sdk.builtin.project_dependencies import package_folders  # noqa: PLC0415

    if project is None:
        return [Repo("", "")]
    mount = project.fs_storage_mount_path or ""
    try:
        packages = await package_folders(project)
    except Exception:  # noqa: BLE001 — the project's own repository is still answered for
        logger.warning("md sync: reading the packages of %s failed", project.id, exc_info=True)
        packages = []
    # Walking up to each ``.git`` reads the disk: off the loop, in one go.
    own, *roots = await asyncio.to_thread(lambda: [find_project_root(p) if p else None for p in [mount, *(f for _, f in packages)]])
    repos = [Repo(project.name, own or mount)]
    seen = {repos[0].root}
    for (name, _folder), root in zip(packages, roots):
        if root and root not in seen:
            seen.add(root)
            repos.append(Repo(name, root, package=True))
    return repos


async def projects_status(project: "Project | None") -> MdSyncProjectsSpec:
    """What a sync would do in the project (always first) and in each package it uses. Writes nothing.
    A repository that fails is its own ``error``, never the others'."""
    gate = asyncio.Semaphore(_AT_ONCE)

    async def one(repo: Repo) -> MdSyncProjectSpec:
        async with gate:
            try:
                answer = await status(repo.root)
            except Exception as e:  # noqa: BLE001 — one repository never hides the rest
                logger.warning("md sync status of %s failed", repo.root, exc_info=True)
                answer = MdSyncStatusSpec(state=MdSyncState.ERROR, detail=str(e))
        return MdSyncProjectSpec(name=repo.name, root=repo.root, package=repo.package, status=answer)

    return MdSyncProjectsSpec(projects=list(await asyncio.gather(*(one(repo) for repo in await repos_of(project)))))


async def root_to_write(project: "Project | None", asked: str) -> str | None:
    """The repository a sync or an added source goes to: the project's own when none is ``asked`` for,
    else ``asked`` when it is one of the project's. ``None`` for any other folder."""
    repos = await repos_of(project)
    if not asked:
        return repos[0].root
    return asked if any(repo.root == asked for repo in repos) else None


async def sync(root: str | None, group: str = "") -> MdSyncStatusSpec:
    """Bring the stale files together — only ``group``'s when one is named — then answer with the
    status as it is now."""
    exe, refused = await _tool(root)
    if refused:
        return refused
    # No ``.syncmd.bak`` files: the project is a git repository, which is the backup.
    report = await _report(exe, "sync", str(root), "--backup=false", *(["--group", group] if group else []))
    if not isinstance(report, dict):
        return report
    after = await _plan(exe, str(root))
    return after.model_copy(update={"written": int((report.get("summary") or {}).get("written") or 0)})


async def edit_source(root: str | None, verb: str, name: str) -> MdSyncStatusSpec:
    """Run ``syncmd source <verb> <name>`` on the repository, then answer with its status.

    ``add`` starts syncing the source (saved in the project's ``syncmd.toml``). ``delete`` deletes its
    files; syncmd refuses a file git cannot bring back (untracked or uncommitted). A refusal is the
    ``error`` state, in syncmd's words."""
    exe, refused = await _tool(root)
    if refused:
        return refused
    code, out, err = await _run(exe, "source", verb, name, "--path", str(root))
    return await _plan(exe, str(root)) if code == 0 else _error(code, out, err)
