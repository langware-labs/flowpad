"""The actions the hub upgrades a deployed project with, over HTTP: keep a delivered version, run it, go back."""

from __future__ import annotations

import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

NODE = "/api/v1/graph/compute_node/@local"


def _commit(repo: Path, text: str) -> None:
    (repo / "agent.md").write_text(text)
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", text]):
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=repo, check=True)


async def test_a_delivered_version_is_kept_run_and_undone(bootstrapped_client, tmp_path):
    async def call(action: str, **body):
        return (await bootstrapped_client.post(f"{NODE}/{action}", json=body)).json()

    async def kept() -> list:
        answer = (await bootstrapped_client.get(f"{NODE}/project-versions?project_id={project_id}")).json()
        return [(v["number"], v["state"]) for v in answer["data"]["versions"]]

    repo, project_id = tmp_path / "repo", str(uuid.uuid4())
    repo.mkdir()
    _commit(repo, "one")
    first = shutil.copytree(repo, tmp_path / "first")
    placed = await call("materialize-project", staging_path=str(first), name="upgraded", project_id=project_id)
    agent = Path(placed["data"]["path"]) / "agent.md"
    assert await kept() == []

    _commit(repo, "two")
    second = shutil.copytree(repo, tmp_path / "second")
    saved = await call("save-project-version", staging_path=str(second), project_id=project_id)
    assert saved["data"]["number"] == 2, saved
    assert await kept() == [(1, "running"), (2, "saved")]
    assert agent.read_text() == "one" and not second.exists()

    await call("switch-project-version", project_id=project_id, number=2)
    assert agent.read_text() == "two" and await kept() == [(1, "replaced"), (2, "running")]

    await call("switch-project-version", project_id=project_id, number=1)
    assert agent.read_text() == "one" and await kept() == [(1, "running"), (2, "replaced")]

    missing = await call("switch-project-version", project_id=project_id, number=9)
    assert missing["status"] == "FAIL" and "is not on this machine" in missing["message"]


async def test_an_action_the_machine_does_not_have_says_so(bootstrapped_client):
    """The words the hub tells an older Flowpad by (``compute_node_tools.deliver_version``)."""
    answer = (await bootstrapped_client.get(f"{NODE}/no-such-action?project_id=x")).json()
    assert answer["status"] == "FAIL" and answer["message"].startswith("Unknown action")
