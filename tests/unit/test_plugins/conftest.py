"""The sample plugin project on a local "GitHub", and a way to release it."""
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.faas.git_repo import GitRepo
from flow_sdk.plugins import checks
from flow_sdk.plugins.ledger import Ledger
from flow_sdk.plugins.parts import PluginHome
from flow_sdk.plugins.release import Run
from flow_sdk.schema.data_spec.agent_plugin_spec import PlaceId, PluginReleaseSpec, ReleasePlaceSpec
from tests.unit.conftest import LocalNode, git_cmd
from tests.utils import support_kit

PLACES = {"flowpad": True, "claude": True, "codex": True}


@pytest.fixture
def kit(git_remote, tmp_path, monkeypatch):
    """The sample project, committed and on "GitHub", with somebody else's work half done in it."""
    monkeypatch.setattr(checks, "_validate", lambda tree: [])
    root = git_remote.make_checkout("support-kit", github_url="https://github.com/northwind/support-kit.git", seed=False)
    support_kit.write_project(root)
    support_kit.write_plugin(root, places=PLACES)
    git_cmd(root, "add", ".")
    git_cmd(root, "commit", "-qm", "Start")
    git_cmd(root, "push", "-qu", "origin", "main")
    published = []

    async def publish(spec):
        published.append(spec)

    async def changed():
        pass

    def home():
        return PluginHome.at(root / "plugin.json")

    ledger = Ledger(tmp_path / "record")

    async def go(release: PluginReleaseSpec, only=None, publish=publish):
        return await Run(home(), "agent_plugin", ledger, GitRepo(str(root), LocalNode()), publish, changed).go(release, only)

    def fresh(version, notes="Notes."):
        return PluginReleaseSpec(version=version, notes=notes, places=[ReleasePlaceSpec(id=p) for p in PlaceId])

    return SimpleNamespace(root=root, remote=git_remote.path, home=home, ledger=ledger, go=go, fresh=fresh, published=published)
