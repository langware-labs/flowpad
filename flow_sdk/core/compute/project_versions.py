"""The versions of a deployed project kept on its machine, so an upgrade can be undone there.

``<instance dir>/versions/<project id>/v<N>/`` holds ``project.zip`` (the project's own files and its ``.git``) and
``version.json`` (:class:`ProjectVersionSpec`). A delivered version is SAVED first and laid over the project's folder
later (:func:`switch_to`); going back is the same switch to an older number. Files the agent wrote that git does not
track are its data: they are in no version, and a switch leaves them alone. Git is what tells the two apart, so a
project without it has no versions (the hub always delivers a clone).

Synchronous -- callers run it via ``asyncio.to_thread``.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from flow_sdk.schema.data_spec.project_version_spec import ProjectVersionSpec, ProjectVersionState

#: How many versions stay on the machine, the running one always among them.
KEPT = 5
ZIP_NAME = "project.zip"
SPEC_NAME = "version.json"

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
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _require_git(tree: Path) -> None:
    if not (tree / ".git").is_dir():
        raise ValueError(f"{tree} is not a git checkout, so it cannot be kept as a version")


def _own_files(tree: Path) -> list[Path]:
    """The project's own files, relative to *tree*: what git tracks and is there."""
    names = [Path(n) for n in _git(tree, "ls-files", "-z").split("\0") if n]
    return sorted(n for n in names if (tree / n).is_file() and not (tree / n).is_symlink())


def _zip_tree(tree: Path, target: Path) -> None:
    """Write *tree* to *target* whole or not at all."""
    part = target.with_suffix(".part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in _own_files(tree):
            zf.write(tree / name, name.as_posix())
        for path in sorted((tree / ".git").rglob("*")):
            name = path.relative_to(tree).as_posix()
            if path.is_file():
                zf.write(path, name)
            elif path.is_dir() and not any(path.iterdir()):
                zf.writestr(name + "/", "")  # a git dir without its empty ``refs/`` is not a repository
    part.replace(target)


def _write(spec: ProjectVersionSpec) -> ProjectVersionSpec:
    path = _folder(spec.project_id, spec.number) / SPEC_NAME
    part = path.with_suffix(".part")
    part.write_text(spec.model_dump_json(indent=2))
    part.replace(path)
    return spec


def _save(project_id: str, tree: Path, state: ProjectVersionState) -> ProjectVersionSpec:
    taken = [int(p.name[1:]) for p in versions_root(project_id).glob("v*") if p.name[1:].isdigit()]
    number = max(taken, default=0) + 1
    _folder(project_id, number).mkdir(parents=True)
    _zip_tree(tree, _folder(project_id, number) / ZIP_NAME)
    return _write(
        ProjectVersionSpec(
            project_id=project_id,
            number=number,
            commit=_git(tree, "rev-parse", "HEAD").strip(),
            state=state,
            saved_at=datetime.now(timezone.utc),
        )
    )


def save_delivered(project_id: str, delivered: Path, project_dir: Path) -> ProjectVersionSpec:
    """Keep the *delivered* tree as the next version, running nothing. The first one also keeps what runs now, as v1:
    without it there would be nothing to go back to. A tree at the running version's commit adds nothing: that
    version is answered."""
    _require_git(delivered)
    _require_git(project_dir)
    with _writing:
        current = running(project_id) or _save(project_id, project_dir, ProjectVersionState.RUNNING)
        if current.commit == _git(delivered, "rev-parse", "HEAD").strip():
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
    from flow_sdk.utils.archive import safe_extract_zip  # noqa: PLC0415

    _require_git(project_dir)
    with _writing:
        wanted = next((v for v in versions(project_id) if v.number == number), None)
        if wanted is None:
            raise LookupError(f"version {number} of project {project_id} is not on this machine")
        current = running(project_id)
        with tempfile.TemporaryDirectory(prefix="flowpad-version-") as tmp:
            tree = Path(tmp)
            safe_extract_zip(_folder(project_id, number) / ZIP_NAME, tree)
            if current is not None and current.number != number:
                if number > current.number:
                    _zip_tree(project_dir, _folder(project_id, current.number) / ZIP_NAME)
                _write(current.model_copy(update={"state": ProjectVersionState.REPLACED}))
            now = _write(wanted.model_copy(update={"state": ProjectVersionState.RUNNING}))
            _lay(tree, project_dir)
    return now


def _lay(tree: Path, project_dir: Path) -> None:
    """Make the project's own files in *project_dir* those of *tree*, its uncommitted edits included."""
    from flow_sdk.builtin.faas.compute_node import _refresh_tree  # noqa: PLC0415

    _refresh_tree(str(tree), str(project_dir))
    for name in _own_files(tree):
        (project_dir / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tree / name, project_dir / name)  # content only: git already set the file's mode
