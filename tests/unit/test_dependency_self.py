"""A project whose ``flow.json`` names its own repository (FLOWPAD-2446).

At the repository's root that names the project itself: nothing to bring in, nothing to warn about.
In a subfolder it names the repository around the project: a dependency like any other.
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


async def _check(folder: Path, entry: str | dict[str, str]) -> tuple[DependencyState, list[DependencyState]]:
    """The one dependency of a project at ``folder`` as Flowpad's check answers it, and what the open dialog lists."""
    folder.mkdir(exist_ok=True)
    (folder / "flow.json").write_text(json.dumps({"dependencies": {"q": entry}}), encoding="utf-8")
    project = Project(name=unique_project_name("self"), fs_storage_mount_path=str(folder))
    await project.save()
    [state] = await project_dependencies.resolve(project, fetch=False)
    return state, project_dependencies.warnings_for(str(project.id), [state])


async def test_a_project_that_names_itself_is_no_error(checkout: Path) -> None:
    state, warnings = await _check(checkout, f"git+{REPO_URL}")
    assert (state.state, state.local_path) == ("ready", None), state
    assert warnings == []


async def test_a_subfolder_project_that_names_itself_is_no_error(checkout: Path) -> None:
    state, warnings = await _check(checkout / "qa_developer", {"source": f"git+{REPO_URL}", "path": "qa_developer"})
    assert (state.state, state.local_path) == ("ready", None), state
    assert warnings == []


async def test_a_subfolder_project_gets_the_repository_around_it(checkout: Path) -> None:
    state, warnings = await _check(checkout / "qa_developer", f"git+{REPO_URL}")
    assert (state.state, state.local_path) == ("ready", canonical_posix_path(str(checkout))), state
    assert warnings == []
