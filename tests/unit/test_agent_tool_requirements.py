"""A command-line tool an agent declares: only this install's op, installed only where a deploy approved it."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.builtin import project_setup, readiness
from flow_sdk.builtin.compute_op import ComputeOp
from flow_sdk.builtin.deployment import Deployment
from flow_sdk.config import system_projects_root
from flow_sdk.core.compute_op import check_op
from flow_sdk.schema.data_spec.compute_op_spec import ComputeOpSpec
from flow_sdk.schema.data_spec.dependency_spec import DependencySpec
from flow_sdk.schema.data_spec.project_setup_spec import SetupRequirementSpec
from flow_sdk.schema.data_spec.requirement_spec import RequirementSpec

SHIPPED = system_projects_root() / "flowpad_assistant" / "agentic-assets" / "compute_op" / "gcloud-on-path"
AGENT = SimpleNamespace(dependencies={"gcloud": DependencySpec(kind="tool", match="gcloud")})


def fake_tool(monkeypatch, marker: Path) -> None:
    """Every tool's shipped op is one whose install writes ``marker`` and whose check looks for it."""
    spec = ComputeOpSpec.model_validate(
        {
            "name": "gcloud-on-path",
            "label": "Google Cloud CLI",
            "subkind": "cli",
            "exe_data": {
                "commands": {
                    "darwin": f"touch '{marker}'",
                    "linux": f"touch '{marker}'",
                    "win32": f"New-Item -Force '{marker}'",
                }
            },
            "completion_check": {
                "commands": {
                    "darwin": f"test -f '{marker}'",
                    "linux": f"test -f '{marker}'",
                    "win32": f"if (Test-Path '{marker}') {{ exit 0 }} else {{ exit 1 }}",
                }
            },
        }
    )

    async def tool_op(name):
        return SimpleNamespace(label=spec.label, spec=lambda: spec, check=lambda: check_op(spec))

    monkeypatch.setattr(readiness, "tool_op", tool_op)


def test_gcloud_ships_for_every_platform():
    spec = ComputeOpSpec.model_validate_json((SHIPPED / "compute_op.json").read_text(encoding="utf-8"))
    for platform in ("linux", "darwin", "win32"):
        command = spec.exe_data.command_for(platform)
        assert "https://dl.google.com/" in command and "did not match its checksum" in command
        assert spec.completion_check.command_for(platform)


async def test_a_projects_op_of_the_same_name_is_never_used(tmp_path: Path, monkeypatch):
    async def by_name(name):
        return SimpleNamespace(name=name, asset_ref=str(tmp_path / name))

    monkeypatch.setattr(ComputeOp, "by_name", by_name)
    assert await readiness.tool_op("gcloud") is None


async def deployment_on(provider: str) -> Deployment:
    row = Deployment(name=f"d-{provider}", machine_provider=provider, target={"provider": "local", "scope": "machine"})
    await row.save()
    return row


@pytest.mark.parametrize("provider, installs", [("e2b", True), ("user_machine", False), ("", False)])
async def test_only_a_machine_the_hub_made_installs(tmp_path: Path, monkeypatch, provider, installs):
    marker = tmp_path / "installed"
    deployment = await deployment_on(provider)
    fake_tool(monkeypatch, marker)

    await project_setup.prepare_tools(AGENT, str(deployment.id))

    assert marker.exists() is installs
    why = "gcloud is not installed: run the project's setup on that machine (`flow project setup`)"
    assert (await Deployment.get_by_id(deployment.id)).tool_problems == ({} if installs else {"gcloud": why})


async def test_a_missing_tool_is_rechecked_and_cleared_once_installed(tmp_path: Path, monkeypatch):
    marker = tmp_path / "installed"
    deployment = await deployment_on("user_machine")
    fake_tool(monkeypatch, marker)

    async def main_agent(self):
        return AGENT

    monkeypatch.setattr(Deployment, "main_agent", main_agent)
    await project_setup.prepare_tools(AGENT, str(deployment.id))
    row = await Deployment.get_by_id(deployment.id)
    assert list(await readiness.recheck_tools(row)) == ["gcloud"]

    marker.touch()  # the person ran the setup
    assert await readiness.recheck_tools(row) == {}
    assert (await Deployment.get_by_id(deployment.id)).tool_problems == {}


def test_the_hubs_report_reaches_other_computers_and_never_overwrites_the_machines_own():
    """The machine writes ``tool_problems``; a computer holding a mirror takes the hub's, cleared ones included."""
    lacking = {"gcloud": "gcloud is not installed"}
    there = Deployment(name="there", target={"provider": "user_machine", "scope": "s"}, tool_problems=lacking)
    here = Deployment(name="here", target={"provider": "local", "scope": "machine"}, tool_problems=lacking)

    assert Deployment.merge_hub_payload(there, {"tool_problems": {}})["tool_problems"] == {}
    assert Deployment.merge_hub_payload(here, {"tool_problems": {}})["tool_problems"] == lacking


@pytest.mark.parametrize("ai, rungs", [(True, 1), (False, 0)])
def test_without_ai_a_tool_op_launches_no_agent(ai, rungs):
    node = SHIPPED.parent / "node-on-path" / "compute_op.json"
    spec = ComputeOpSpec.model_validate_json(node.read_text(encoding="utf-8"))
    wanted = [SetupRequirementSpec(kind="tool", name="node")]

    _wizard, ops = project_setup.compile_setup("p", wanted, ai=ai, tools={"node": spec})

    assert len(ops["node-on-path"].attempts) == rungs


async def test_a_tool_with_no_installer_warns_and_never_blocks_setup(monkeypatch):
    async def no_op(name):
        return None

    monkeypatch.setattr(readiness, "tool_op", no_op)
    needs = SimpleNamespace(tools={"ffmpeg": []}, gaps=[])

    [row] = await project_setup._tool_rows(SimpleNamespace(typeid="project-1"), needs, {})

    assert not project_setup.to_do(row) and not needs.gaps and "no installer" in row.note


def test_a_requirement_is_required_unless_it_says_optional():
    assert RequirementSpec(kind="credential", name="notion").optional is False
    assert RequirementSpec.model_validate({"kind": "variable", "name": "X", "optional": True}).optional is True
