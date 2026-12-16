"""The versions of a deployed project kept on its machine, so an upgrade can be undone there.

``<instance dir>/versions/<project id>/v<N>/`` holds ``project.zip`` (the project's own files and its ``.git``) and
``version.json`` (:class:`ProjectVersionSpec`). A delivered version is SAVED first and laid over the project's folder
later (:func:`switch_to`); going back is the same switch to an older number. Files the agent wrote that git does not
track are its data: they are in no version, and a switch leaves them alone. When the version coming in has a file of its
own at such a path, the agent's is set aside in ``agent-files.zip`` beside the version being left, and is put back when
that version runs again. Git is what tells the two apart, so a project without it has no versions (the hub always
delivers a clone).

Synchronous -- callers run it via ``asyncio.to_thread``.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

from flow_sdk.schema.data_spec.project_version_spec import ProjectVersionSpec, ProjectVersionState

#: How many versions stay on the machine, the running one always among them.
KEPT = 5
ZIP_NAME = "project.zip"
SPEC_NAME = "version.json"
SET_ASIDE_NAME = "agent-files.zip"

_writing = threading.Lock()


def versions_root(project_id: str) -> Path:
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    return get_instance_settings().instance_dir / "versions" / project_id


def _folder(project_id: str, number: int) -> Path:
    return versions_root(project_id) / f"v{number}"


def versions(project_id: str) -> list[ProjectVersionSpec]:
    """The saved versions, oldest first. One whose save was cut short has no ``version.json`` and is not listed."""
    root = versions_root(project_id)
    found = [ProjectVersionSpec.model_validate_json(p.read_text()) for p in root.glob(f"v*/{SPEC_NAME}")]
    return sorted(found, key=lambda v: v.number)


def running(project_id: str) -> Optional[ProjectVersionSpec]:
    return next((v for v in versions(project_id) if v.state is ProjectVersionState.RUNNING), None)


def _git(cwd: Path, *args: str) -> str:
    # Git speaks UTF-8 on every platform; the locale of a Windows machine does not, and a Hebrew file name breaks it.
    run = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, encoding="utf-8")
    return run.stdout


def _head(tree: Path) -> str:
    return _git(tree, "rev-parse", "HEAD").strip()


def _require_git(tree: Path) -> None:
    if not (tree / ".git").is_dir():
        raise ValueError(f"{tree} is not a git checkout, so it cannot be kept as a version")


def _own_files(tree: Path) -> list[Path]:
    """The project's own files, relative to *tree*: what git tracks and is there."""
    names = [Path(n) for n in _git(tree, "ls-files", "-z").split("\0") if n]
    return sorted(n for n in names if (tree / n).is_file() and not (tree / n).is_symlink())


def _zip(tree: Path, names: Iterable[Path], target: Path) -> None:
    """Write *names* of *tree* to *target*, whole or not at all."""
    part = target.with_suffix(".part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in names:
            if (tree / name).is_dir():
                zf.writestr(name.as_posix() + "/", "")
            else:
                zf.write(tree / name, name.as_posix())
    part.replace(target)


def _zip_tree(tree: Path, target: Path) -> None:
    # A git dir without its empty ``refs/`` is not a repository: its empty folders are kept.
    git = [p for p in sorted((tree / ".git").rglob("*")) if p.is_file() or (p.is_dir() and not any(p.iterdir()))]
    _zip(tree, [*_own_files(tree), *(p.relative_to(tree) for p in git)], target)


def _unzip(source: Path, target: Path) -> None:
    from flow_sdk.utils.archive import safe_extract_zip  # noqa: PLC0415

    # Made here from a project this machine already holds: the caps are for a sender's archive.
    safe_extract_zip(source, target, max_bytes=sys.maxsize, max_members=sys.maxsize)


def _write(spec: ProjectVersionSpec) -> ProjectVersionSpec:
    from flow_sdk.instances.atomic import write_json_atomic  # noqa: PLC0415

    write_json_atomic(_folder(spec.project_id, spec.number) / SPEC_NAME, json.loads(spec.model_dump_json()))
    return spec


def _save(project_id: str, tree: Path, state: ProjectVersionState) -> ProjectVersionSpec:
    for cut_short in versions_root(project_id).glob("v*"):
        if not (cut_short / SPEC_NAME).is_file():
            shutil.rmtree(cut_short)
    number = max((v.number for v in versions(project_id)), default=0) + 1
    folder = _folder(project_id, number)
    folder.mkdir(parents=True)
    try:
        _zip_tree(tree, folder / ZIP_NAME)
        return _write(
            ProjectVersionSpec(
                project_id=project_id,
                number=number,
                commit=_head(tree),
                state=state,
                saved_at=datetime.now(timezone.utc),
            )
        )
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)  # what may have failed is a full disk
        raise


def save_delivered(project_id: str, delivered: Path, project_dir: Path) -> ProjectVersionSpec:
    """Keep the *delivered* tree as the next version, running nothing. The first one also keeps what runs now, as v1:
    without it there would be nothing to go back to. A tree at the running version's commit adds nothing: that
    version is answered."""
    _require_git(delivered)
    _require_git(project_dir)
    with _writing:
        current = running(project_id) or _save(project_id, project_dir, ProjectVersionState.RUNNING)
        if current.commit == _head(delivered):
            return current
        saved = _save(project_id, delivered, ProjectVersionState.SAVED)
        _prune(project_id, keep=saved.number)
    return saved


def _prune(project_id: str, *, keep: int) -> None:
    rows = versions(project_id)
    spare = [v for v in rows if v.state is not ProjectVersionState.RUNNING and v.number != keep]
    for old in spare[: max(len(rows) - KEPT, 0)]:
        shutil.rmtree(_folder(project_id, old.number))


def switch_to(project_id: str, number: int, project_dir: Path) -> ProjectVersionSpec:
    """Lay version *number* over the project's folder and mark it the running one.

    Moving forward zips the outgoing version again first, so going back returns the project's files as they were at the
    switch. Moving back does not: what is being left may be broken or half laid. The mark is written before the files
    are, so a switch cut short is undone by switching back, and finished by asking for the same number again.
    """
    _require_git(project_dir)
    with _writing:
        wanted = next((v for v in versions(project_id) if v.number == number), None)
        if wanted is None:
            raise LookupError(f"version {number} of project {project_id} is not on this machine")
        current = running(project_id)
        with tempfile.TemporaryDirectory(prefix="flowpad-version-") as tmp:
            tree = Path(tmp)
            _unzip(_folder(project_id, number) / ZIP_NAME, tree)
            if current is not None and current.number != number:
                _set_aside(tree, project_dir, _folder(project_id, current.number) / SET_ASIDE_NAME)
                if number > current.number:
                    _zip_tree(project_dir, _folder(project_id, current.number) / ZIP_NAME)
                _write(current.model_copy(update={"state": ProjectVersionState.REPLACED}))
            now = _write(wanted.model_copy(update={"state": ProjectVersionState.RUNNING}))
            _lay(tree, project_dir)
        if (aside := _folder(project_id, number) / SET_ASIDE_NAME).is_file():
            _unzip(aside, project_dir)
            aside.unlink()  # back in place: asking for this version again must not bring older data over newer
    return now


def refresh(project_id: str, delivered: Path, project_dir: Path) -> str:
    """Run the *delivered* tree now; the commit the folder is at afterwards. A project that has versions gets it as its
    next one, so what is recorded as running is what the folder holds."""
    current = running(project_id)
    if current is None or not (delivered / ".git").is_dir() or current.commit == _head(delivered):
        return refresh_tree(delivered, project_dir)
    switch_to(project_id, save_delivered(project_id, delivered, project_dir).number, project_dir)
    return _head(project_dir)


def _set_aside(tree: Path, project_dir: Path, target: Path) -> None:
    """Keep in *target* what the agent wrote where *tree* has a file of its own: git overwrites it without a word."""
    incoming = set(_own_files(tree))
    folders = {parent for name in incoming for parent in name.parents}
    # ``ls-files --others`` is every file git does not track, the ignored ones too; "x/" is a repository inside.
    written = [Path(n) for n in _git(project_dir, "ls-files", "--others", "-z").split("\0") if n and n[-1] != "/"]
    lost = [
        name
        for name in written
        if (name in incoming or name in folders or not incoming.isdisjoint(name.parents))
        and not (project_dir / name).is_symlink()
    ]
    target.unlink(missing_ok=True)
    if lost:
        _zip(project_dir, lost, target)


def refresh_tree(staging: Path, target: Path) -> str:
    """Lay a delivered tree over an existing project folder; the commit it lands on, or "".

    With git on both sides the folder MOVES to the delivered commit (``fetch`` +
    ``reset --hard``): files deleted upstream go, and files this node wrote that
    git does not track stay. ``--update-shallow`` because the hub's clone may be
    shallow. Without git, the delivered files are copied over the folder.
    """
    if (staging / ".git").is_dir() and (target / ".git").is_dir():
        _git(target, "fetch", "--quiet", "--update-shallow", str(staging), "HEAD")
        _git(target, "reset", "--hard", "--quiet", "FETCH_HEAD")
        return _head(target)
    shutil.copytree(staging, target, dirs_exist_ok=True)
    return _head(target) if (target / ".git").is_dir() else ""


def _lay(tree: Path, project_dir: Path) -> None:
    """Make the project's own files in *project_dir* those of *tree*, its uncommitted edits included."""
    refresh_tree(tree, project_dir)
    for name in _own_files(tree):
        (project_dir / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tree / name, project_dir / name)  # content only: git already set the file's mode
