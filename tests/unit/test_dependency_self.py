"""A project whose ``flow.json`` names its own repository (FLOWPAD-2446): nothing to bring in and nothing
to warn about, whether the project is the repository's root or a subfolder of it.
No network: ``origin`` is only read, never fetched.

# do not increase timeout without approval
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from flow_sdk.builtin import project_dependencies
from flow_sdk.builtin.project import Project
from flow_sdk.fs_store.origin.git_origin import GitOrigin
from flow_sdk.fs_store.path_utils import canonical_posix_path
from flow_sdk.schema.data_spec.flow_json_spec import DependencyState
from tests.unit._project_names import unique_project_name

pytestmark = pytest.mark.timeout(10)  # do not increase timeout without approval

REPO_URL = "https://github.com/flowpad-tests/self-dependency.git"


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A checkout of ``REPO_URL`` where Flowpad keeps its clones."""
    monkeypatch.setattr("flow_sdk.fs_store.origin.git_origin._workspace", lambda: tmp_path)
    origin = GitOrigin.from_url(REPO_URL)
    assert origin is not None
    root = Path(origin.next_clone_target())
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True, timeout=5)
    subprocess.run(["git", "remote", "add", "origin", REPO_URL], cwd=root, check=True, timeout=5)
    return root


async def _project(folder: Path, flow_json: dict) -> Project:
    folder.mkdir(exist_ok=True)
    (folder / "flow.json").write_text(json.dumps(flow_json), encoding="utf-8")
    project = Project(name=unique_project_name("self"), fs_storage_mount_path=str(folder))
    await project.save()
    return project


async def _resolve(folder: Path, notes: Path) -> tuple[Project, dict[str, DependencyState]]:
    """Resolve a project at ``folder`` that names its own repository and an unrelated folder, as opening it does."""
    notes.mkdir()
    project = await _project(folder, {"dependencies": {"q": f"git+{REPO_URL}", "notes": f"file:{notes}"}})
    states = await project_dependencies.resolve(project, fetch=True)
    return project, {state.name: state for state in states}


@pytest.mark.parametrize("place", [".", "qa_developer"])
async def test_a_project_that_names_its_own_repository_is_no_error(checkout: Path, tmp_path: Path, place: str) -> None:
    (checkout / "flow.json").write_text("{}", encoding="utf-8")  # the repository's root is a Flowpad project too
    project, states = await _resolve(checkout / place, tmp_path / "notes")
    assert (states["q"].state, states["q"].local_path) == ("ready", None), states["q"]
    assert project_dependencies.warnings_for(str(project.id), list(states.values())) == []
    assert project.include_dirs == [canonical_posix_path(str(tmp_path / "notes"))], "the other dependency still links"


async def test_a_subfolder_project_that_names_itself_by_path_is_no_error(checkout: Path) -> None:
    itself = {"source": f"git+{REPO_URL}", "path": "qa_developer"}
    project = await _project(checkout / "qa_developer", {"dependencies": {"q": itself}})
    [state] = await project_dependencies.resolve(project, fetch=False)
    assert (state.state, state.local_path) == ("ready", None), state


async def test_an_optional_dependency_on_its_own_repository_needs_no_install(checkout: Path) -> None:
    project = await _project(checkout / "qa_developer", {"optionalDependencies": {"q": f"git+{REPO_URL}"}})
    [state] = await project.dependencies()
    assert state.state == "ready", state
