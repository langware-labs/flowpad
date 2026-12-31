"""Agent ``auto_open`` — declared tabs, rebased onto this machine, opened by ``use()``.

Plan: ~/.claude/plans/crispy-gathering-brook.md (Part A).
"""

from __future__ import annotations

import json

import pytest

from flow_sdk.builtin.agent_auto_open import (
    AutoOpenTab,
    auto_open_commands,
    auto_open_prompt_block,
    open_auto_tabs,
    rebase_auto_open,
)
from flow_sdk.builtin.agent_run import AGENT_GAVE
from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.tab import Tab
from flow_sdk.core.webapp import page_key
from flow_sdk.schema.data_spec.dock_pointer_spec import DockPointerSpec
from flow_sdk.schema.data_spec.mcp_spec import McpSpec
from tests.unit.agent._seed import seed_agent, seed_project


def _file_tab(project_id: str, rel: str) -> DockPointerSpec:
    return DockPointerSpec(viewType="project", pointer=f"{project_id}/editor/html/vfs/project-{project_id}/{rel}")


def test_a_declared_tab_must_not_name_a_machine():
    with pytest.raises(ValueError, match="machine path"):
        DockPointerSpec(viewType="project", pointer="p/editor/html/vfs/compute_node-@local/Users/x/a.html")
    with pytest.raises(ValueError):
        DockPointerSpec(viewType="no-such-view", pointer="x")


def test_rebase_names_this_machine_and_drops_what_cannot_open(tmp_path):
    (tmp_path / "report.html").write_text("<title>R</title>")
    entries = [
        _file_tab("P", "report.html"),
        _file_tab("OTHER", "report.html"),
        _file_tab("P", "missing.html"),
        _file_tab("P", "../escape.html"),
    ]

    tabs = rebase_auto_open(entries, roots={"P": str(tmp_path)})

    abs_sub = str((tmp_path / "report.html").resolve()).lstrip("/")
    assert [json.loads(t.pointer) for t in tabs] == [
        {"viewType": "project", "pointer": f"P/editor/html/vfs/compute_node-@local/{abs_sub}"}
    ]
    assert tabs[0].path == (tmp_path / "report.html").resolve()


async def test_auto_open_round_trips_through_agent_json(tmp_path):
    project = await seed_project(tmp_path / "p")
    agent = await seed_agent(tmp_path / "p", "scrooge", auto_open=[_file_tab(project.id, "a.html")])

    text = (tmp_path / "p/agentic-assets/agent/scrooge/agent.json").read_text()
    assert json.loads(text)["auto_open"] == [{"viewType": "project", "pointer": agent.auto_open[0].pointer}]
    await seed_agent(tmp_path / "p", "plain")
    assert "auto_open" not in json.loads((tmp_path / "p/agentic-assets/agent/plain/agent.json").read_text())


async def test_every_entry_is_a_workspace_tab_and_the_first_is_shown(tmp_path):
    root = tmp_path / "p"
    project = await seed_project(root)
    for name in ("a.html", "b.html", "c.html"):
        (root / name).write_text(f"<title>{name}</title>")
    agent = await seed_agent(
        root, "scrooge", auto_open=[_file_tab(project.id, n) for n in ("a.html", "b.html", "c.html")]
    )
    process = AgenticProcess(project_id=project.id, pty_mode=False)
    await process.save()

    await open_auto_tabs(process, await agent.auto_open_tabs())

    tabs = [t for t in await Tab.get_all({"project_id": project.id}) if t.visible]
    anchor = next(t for t in tabs if t.target_id == str(process.id))
    assert json.loads(anchor.pointer)["viewType"] == "vibe"
    children = [t for t in tabs if t.parent_tab_id == anchor.id]
    assert sorted(t.name for t in children) == ["a.html", "b.html", "c.html"]
    # Tabs OF the workspace: keyed on it, so the same file's top-level tab is another row.
    assert all(json.loads(t.pointer)["tabHash"].endswith(f"|@agentic_process-{process.id}") for t in children)
    shown = (await AgenticProcess.get_by_id(process.id)).context_data["last_shown"]
    assert shown["path"].endswith("/a.html")
    assert page_key.lookup(shown["state_key"]).context["process"] == f"agentic_process-{process.id}", "it opens unasked"


async def test_a_page_has_its_key_however_the_session_shows_it_and_a_document_has_none():
    process = AgenticProcess(pty_mode=False)
    await process.save()
    for target, has_key in (
        ({"kind": "vfs", "path": "/a.html"}, True),
        ({"kind": "url", "url": "http://localhost:5099/"}, True),
        ({"kind": "url", "url": "http://localhost:5099/", "state_key": None}, False),  # an address a person clicked
        ({"kind": "url", "url": "https://example.com/"}, False),
        ({"kind": "vfs", "path": "/a.md"}, False),
    ):
        await process.on_show(target)
        assert bool(process.context_data["last_shown"].get("state_key")) is has_key, target


async def test_resume_opens_only_what_is_missing_and_keeps_the_display(tmp_path):
    root = tmp_path / "p"
    project = await seed_project(root)
    for name in ("a.html", "b.html"):
        (root / name).write_text(f"<title>{name}</title>")
    agent = await seed_agent(root, "scrooge", auto_open=[_file_tab(project.id, n) for n in ("a.html", "b.html")])
    process = AgenticProcess(project_id=project.id, pty_mode=False)
    await process.save()
    await open_auto_tabs(process, await agent.auto_open_tabs())
    tabs = [t for t in await Tab.get_all({"project_id": project.id}) if t.visible]
    closed = next(t for t in tabs if t.name == "b.html")
    closed.visible = False
    await closed.save()
    process = await AgenticProcess.get_by_id(process.id)
    await process.on_show({"kind": "vfs", "path": "/elsewhere.md"})  # the agent showed something else
    process = await AgenticProcess.get_by_id(process.id)

    await open_auto_tabs(process, await agent.auto_open_tabs())

    tabs = [t for t in await Tab.get_all({"project_id": project.id}) if t.visible]
    names = sorted(t.name for t in tabs if t.parent_tab_id)
    assert names == ["a.html", "b.html"], "the closed one is back, nothing doubled"
    shown = (await AgenticProcess.get_by_id(process.id)).context_data["last_shown"]
    assert shown["path"] == "/elsewhere.md", "a resume never moves the display"


async def test_resume_goes_on_with_the_agent_as_it_is_defined_now(tmp_path):
    """The last chat runs the edited instructions and model, and keeps what is the person's and the chat's own."""
    agent = await seed_agent(tmp_path / "p", "scrooge", system_prompt="Say bah.", model="sm", worker_type="claude")
    chat = await agent.use()
    chat.additional_dirs = [*chat.additional_dirs, str(tmp_path / "attached")]
    await chat.save()
    agent.system_prompt, agent.model = "Say humbug.", "lg"
    await agent.save()

    await agent.resume(await AgenticProcess.get_by_id(chat.id))

    now = await AgenticProcess.get_by_id(chat.id)
    assert "Say humbug." in now.instructions and "Say bah." not in now.instructions
    assert (now.cli_config["model"], now.cli_config["output_format"]) == ("lg", "stream-json")
    assert str(tmp_path / "attached") in now.additional_dirs

    now.cli_config = {**now.cli_config, "model": "md"}  # the person's own pick, in this chat
    await now.save()
    agent.system_prompt = "Say nothing."
    await agent.save()
    await agent.resume(now)
    assert (now.instructions, now.cli_config["model"]) == ("Say nothing.", "md")


@pytest.mark.parametrize("says_what_it_gave", [True, False], ids=["", "chat-from-before"])
async def test_resume_never_turns_full_trust_back_on(tmp_path, says_what_it_gave):
    """What the person switched in the chat stays when the agent changed: also in a chat that does not say what its
    agent gave it. What they left alone follows the agent."""
    agent = await seed_agent(tmp_path / "p", "scrooge", system_prompt="Say bah.", worker_type="claude")
    chat = await agent.use()
    assert chat.cli_config["permission_mode"] == "bypassPermissions"
    chat.cli_config = {**chat.cli_config, "permission_mode": "askUser"}
    chat.load_flowpad_assistant = True
    await chat.add_mcp(McpSpec(name="mine", command="mine-server"))
    if not says_what_it_gave:
        chat.context_data.pop(AGENT_GAVE)
        await chat.save()
    agent.system_prompt = "Say humbug."
    await agent.save()

    await agent.resume(await AgenticProcess.get_by_id(chat.id))

    now = await AgenticProcess.get_by_id(chat.id)
    assert "Say humbug." in now.instructions
    assert (now.cli_config["permission_mode"], now.load_flowpad_assistant) == ("askUser", True)
    assert [s.name for s in now.mcp_servers] == ["mine"]


async def test_resume_follows_the_agent_where_the_person_changed_nothing(tmp_path):
    agent = await seed_agent(tmp_path / "p", "scrooge", worker_type="claude", permission_mode="bypassPermissions")
    chat = await agent.use()
    agent.permission_mode = "askUser"
    await agent.save()

    await agent.resume(await AgenticProcess.get_by_id(chat.id))

    assert (await AgenticProcess.get_by_id(chat.id)).cli_config["permission_mode"] == "askUser"


def test_auto_open_commands_reopen_a_file_and_a_screen(tmp_path):
    report = tmp_path / "report.html"
    tabs = [
        AutoOpenTab(pointer=json.dumps({"viewType": "project", "pointer": "P/editor/html/x"}), path=report),
        AutoOpenTab(pointer=json.dumps({"viewType": "automations", "pointer": ""})),
    ]

    assert auto_open_commands(tabs) == [f"flow show file {report}", "flow show view automations"]


def test_prompt_block_lists_what_opened_and_alerts_only_on_failures():
    assert auto_open_prompt_block({}) == ""
    assert auto_open_prompt_block({"auto_open_results": [{"entry": "op:x", "ok": False}]}) == ""

    block = auto_open_prompt_block(
        {
            "auto_open": ["flow show file /p/a.html"],
            "auto_open_results": [
                {"entry": "op:serve", "ok": True, "detail": "usable"},
                {"entry": "op:dev", "ok": False, "verdict": "not_running", "detail": "connection refused"},
            ],
        }
    )

    assert "- `flow show file /p/a.html`" in block
    assert "op:serve" not in block
    assert [line for line in block.splitlines() if line.startswith("⚠")] == [
        "⚠ op:dev did not open: connection refused — tell the user if it matters."
    ]


async def test_a_new_session_leaves_the_apps_own_tab_alone(tmp_path):
    root = tmp_path / "p"
    project = await seed_project(root)
    (root / "a.html").write_text("<title>a</title>")
    agent = await seed_agent(root, "scrooge", auto_open=[_file_tab(project.id, "a.html")])
    tabs = await agent.auto_open_tabs()
    from flow_sdk.builtin.tab import ensure_tab

    own = await ensure_tab(tabs[0].pointer, project_id=project.id)
    process = AgenticProcess(project_id=project.id, pty_mode=False)
    await process.save()

    await open_auto_tabs(process, tabs)

    assert (await Tab.get_one({"id": own.id})).parent_tab_id is None
