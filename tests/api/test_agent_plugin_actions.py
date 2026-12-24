"""A plugin over the API, the way its page drives it: made, put right, released, tried in a session, taken back."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.project import Project
from flow_sdk.plugins import checks
from tests.api.conftest import _seed_usable_worker_source
from tests.unit._project_names import unique_project_name
from tests.unit.conftest import git_cmd, git_remote  # noqa: F401  (a fixture)
from tests.utils import support_kit
from tests.utils.harness_installed import declare_harnesses_installed

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

GRAPH = "/api/v1/graph"


@pytest.fixture
async def kit(git_remote, bootstrapped_client, monkeypatch):  # noqa: F811
    """The sample project, "on GitHub", with a key left in its server and no plugin yet."""
    monkeypatch.setattr(checks, "_validate", lambda tree: [])
    root = git_remote.make_checkout("support-kit", github_url="https://github.com/northwind/support-kit.git", seed=False)
    support_kit.write_project(root, key=support_kit.KEY)
    git_cmd(root, "add", ".")
    git_cmd(root, "commit", "-qm", "Start")
    git_cmd(root, "push", "-qu", "origin", "main")
    project = Project(name=unique_project_name("support-kit"), fs_storage_mount_path=str(root))
    await project.save()

    async def call(path, body=None, status=200):
        url = f"{GRAPH}/{path}"
        answer = await (bootstrapped_client.get(url) if body is None else bootstrapped_client.post(url, json=body))
        assert answer.status_code == status, answer.text
        assert support_kit.KEY not in answer.text
        return answer.json()["data"]

    async def released(plugin):
        while (newest := (await call(f"agent_plugin/{plugin}/releases"))["releases"][0])["running"]:
            await asyncio.sleep(0.02)
        assert newest["error"] == newest["error_code"] == ""
        return newest

    return SimpleNamespace(id=str(project.id), root=root, call=call, released=released)


async def _make(kit):
    parts = [{"kind": p["kind"], "name": p["name"]} for p in (await kit.call(f"project/{kit.id}/plugin-parts"))["parts"] if p["fits"]]
    made = await kit.call(f"project/{kit.id}/create-plugin", {"name": "support-kit", "parts": parts})
    return made["id"], parts


@pytest.mark.long  # real git, several releases
async def test_a_plugin_from_its_first_file_to_a_version_taken_back(kit):
    plugin, parts = await _make(kit)
    of = f"agent_plugin/{plugin}"
    (row,) = (await kit.call(f"project/{kit.id}/plugins"))["plugins"]
    assert (row["id"], row["state"], row["to_fix"]) == (plugin, "not_released", 1)
    assert (await kit.call(f"project/{kit.id}/create-plugin", {"name": "Support Kit", "parts": parts}, 422))["code"] == "name_invalid"

    codes = [c["code"] for c in (await kit.call(f"{of}/checks"))["checks"] if c["fixable"]]
    assert "key_in_file" in codes
    fixed = await kit.call(f"{of}/fix", {})
    assert not [c for c in fixed["checks"] if c["fixable"]]
    assert "${HELPDESK_KEY}" in (kit.root / ".mcp.json").read_text()
    key = next(f for f in fixed["fixed"] if f["code"] == "key_in_file")
    await kit.call(f"{of}/undo", {"code": key["code"], "path": key["path"]})
    assert support_kit.KEY in (kit.root / ".mcp.json").read_text()
    await kit.call(f"{of}/fix", {})

    await kit.call(f"{of}/settings", {"settings": {"description": "Triage tickets.", "places": {"flowpad": False, "claude": False, "codex": True}}})
    await kit.call(f"{of}/release", {"version": "1.0.0", "notes": "First one."})
    first = await kit.released(plugin)
    assert [(p["id"], p["state"]) for p in first["places"]] == [("github", "live"), ("codex", "needs_you")]
    package = await kit.call(f"{of}/package", {"version": "1.0.0"})
    assert package["name"] == "support-kit-1.0.0.zip"
    await kit.call(f"{of}/mark", {"version": "1.0.0", "place": "codex", "live": True})
    assert (await kit.call(f"{of}/view"))["state"] == "live"
    assert (await kit.call(f"{of}/release", {"version": "1.0.0", "notes": ""}, 409))["code"] == "version_taken"

    support_kit.write_skill(kit.root, "draft-reply", "Use to answer a customer, politely.")
    await kit.call(f"{of}/release", {"version": "1.0.1", "notes": "Politer."})
    await kit.released(plugin)
    assert (await kit.call(f"{of}/withdraw", {"version": "1.0.0", "why": "It is old"}, 409))["code"] == "not_newest"
    await kit.call(f"{of}/withdraw", {"version": "1.0.1", "why": "Too polite"})
    back = await kit.released(plugin)
    assert (back["version"], back["withdraws"], back["same_as"]) == ("1.0.2", "1.0.1", "1.0.0")
    tree = lambda v: git_cmd(kit.root, "ls-tree", "-r", f"v{v}:claude/skills").strip()  # noqa: E731
    assert tree("1.0.2") == tree("1.0.0") != tree("1.0.1")


@pytest.mark.long  # 2.1s, two real releases to a bare repository
async def test_a_part_taken_away_is_brought_back(kit):
    support_kit.write_server(kit.root, "Bearer ${HELPDESK_KEY}")
    plugin, parts = await _make(kit)
    of = f"agent_plugin/{plugin}"
    await kit.call(f"{of}/fix", {})
    await kit.call(f"{of}/settings", {"settings": {"places": {"flowpad": False, "claude": False, "codex": False}}})
    await kit.call(f"{of}/release", {"version": "1.0.0", "notes": "First one."})
    await kit.released(plugin)

    await kit.call(f"{of}/parts", {"parts": [p for p in parts if p["name"] != "triage"]})
    plan = await kit.call(f"{of}/release-plan")
    assert (plan["suggested"], plan["versions"]["gone"], [p["name"] for p in plan["gone"]]) == ("gone", "2.0.0", ["triage"])
    await kit.call(f"{of}/keep", {"kind": "command", "name": "triage"})
    assert not (await kit.call(f"{of}/view"))["changes"]
    assert (await kit.call(f"{of}/keep", {"kind": "command", "name": "nobody"}, 404))["code"] == "not_there"


async def test_a_trial_runs_in_a_folder_of_its_own_with_the_plugin_beside_it(kit, monkeypatch):
    declare_harnesses_installed(monkeypatch)
    await _seed_usable_worker_source("claude")
    plugin, _parts = await _make(kit)
    tried = {"id": plugin, "name": "support-kit", "changes": 0, "agents": ["claude"]}
    context = {"project_id": str(kit.id), "worker_type": "claude_code", "plugin": tried}
    made = await kit.call("compute_node/@local/createProcess", {"context": context, "pty_mode": False, "title": "Trying support-kit"})
    process = await AgenticProcess.get_by_id(made["id"])
    assert process.context_data["plugin"]["id"] == plugin
    assert Path(process.workdir).name == "try" and not Path(process.workdir).is_relative_to(kit.root)
    await process.prepare_process_assets()
    (loaded,) = process.__dict__["_plugins"]
    assert (loaded.root / "skills/triage-ticket/SKILL.md").is_file() and loaded.plugin_dirs == (str(loaded.root),)
