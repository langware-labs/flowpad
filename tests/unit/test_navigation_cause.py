"""Every tab says why it is there (``Tab.opened_by`` / ``tab_events``), and every backend path that opens,
reopens or moves one names who did it. Real DB, no mocks."""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

import flow_sdk
from flow_sdk.builtin import tab as tabs
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.tab import MAX_TAB_EVENTS, Tab, ensure_tab
from flow_sdk.notifications.ui_command import build_ui_command
from flow_sdk.request_context.calling_process import called_by
from flow_sdk.request_context.navigation_cause import caused_by, current_cause
from flow_sdk.schema.data_spec.navigation_cause_spec import NavigationCause

from ._graph_client import call_local

pytestmark = [pytest.mark.timeout(5), pytest.mark.asyncio]  # do not increase timeout without approval

CLICK = {"id": str(uuid.uuid4()), "actor": "user", "trigger": "click", "source": "Open report", "window": "desktop:1b8509f5"}


def _file() -> str:
    return json.dumps({"viewType": "assets", "pointer": f"editor/markdown/typeid/markdown-{uuid.uuid4()}"})


async def _session(tmp_path, view: str = "shell") -> tuple[AgenticProcess, Tab]:
    process = AgenticProcess(workdir=str(tmp_path), pty_mode=False)
    await process.save()
    sub = f"agentic_process-{process.id}"
    pointer = json.dumps({"viewType": view, "pointer": sub, "tabHash": f"shell|{sub}"})
    return process, await ensure_tab(pointer, target_type="agentic_process", target_id=process.id)


async def _record(tab_id: str) -> tuple[tuple, list[tuple]]:
    row = await Tab.get_one({"id": tab_id})
    return (row.opened_by.actor, row.opened_by.trigger), [(e.event, e.cause.actor, e.cause.trigger) for e in row.tab_events]


# ── the gate: a new path has to be added here, with a cause ───────────────────

#: Every call that opens, reopens or moves a tab or a window, by file. ``tab.py`` is the writer itself.
CALLERS = {
    "ensure_tab": {"builtin/agent_auto_open.py": 2, "builtin/tab.py": 4},
    "on_show": {
        "builtin/agent_auto_open.py": 1, "builtin/agentic_process/agentic_process.py": 5, "builtin/webapp_load.py": 1,
        "core/navigate.py": 3, "icons/drafts.py": 1,
    },
    "reopen_process_tab": {"builtin/agentic_process/agentic_process.py": 1},
    "open_auto_tabs": {"builtin/agent.py": 1},
    "navigate_command": {"core/navigate.py": 3, "core/wizard/start.py": 1},
}
CALLS = {
    "ensure_tab": r"await ensure_tab(?:_created)?\(", "on_show": r"\.on_show\(", "reopen_process_tab": r"await reopen_process_tab\(",
    "open_auto_tabs": r"await open_auto_tabs\(", "navigate_command": r'"navigate_(?:dock|entity|vfs)",',
}


def test_no_path_opens_a_tab_without_being_listed() -> None:
    root = Path(flow_sdk.__file__).parent
    found: dict[str, dict[str, int]] = {call: {} for call in CALLS}
    for folder, folders, files in os.walk(root):
        folders[:] = [name for name in folders if name not in ("system_projects", "node_modules", "__pycache__")]
        for file in (Path(folder, name) for name in files if name.endswith(".py") and name != "ui_command.py"):
            code = file.read_text()
            if not any(name in code for name in ("ensure_tab", "on_show", "process_tab", "auto_tabs", "navigate_")):
                continue
            code = "\n".join(line for line in code.splitlines() if "``" not in line)
            for call, pattern in CALLS.items():
                if n := len(re.findall(pattern, code)):
                    found[call][str(file.relative_to(root))] = n
    assert found == CALLERS, "a new path that opens a tab: give it a cause, a row and a test here"


# ── who and why, path by path ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"why": "the report is ready"}, ("session", "show")),
        ({"trigger": "process_open"}, ("session", "process_open")),
        ({"link": True}, ("user", "link")),
    ],
)
async def test_a_show_names_the_session_and_keeps_one_id(tmp_path, body, expected) -> None:
    process, _ = await _session(tmp_path)
    file = tmp_path / "a.txt"
    file.write_text("hi")
    await call_local("POST", f"agentic_process/{process.id}/show", json={**body, "link" if body.get("link") else "path": str(file)})
    cause = NavigationCause(**(await AgenticProcess.get_by_id(process.id)).context_data["show_placement"]["cause"])
    assert (cause.actor, cause.trigger) == expected
    assert cause.why == body.get("why", "")

    # The window opens the tab with the show's own cause: one id, in three windows, is one record.
    pointer = _file()
    for _ in range(3):
        await call_local("POST", "tab/new_tab", json={"pointer": pointer, "cause": cause.model_dump(mode="json")})
    tab = await Tab.get_one({"pointer": pointer})
    assert tab.opened_by == cause and tab.tab_events == []


async def test_other_shows_name_their_trigger(tmp_path) -> None:
    process, _ = await _session(tmp_path)
    placement = await process.on_show({"kind": "url", "url": "https://example.com"}, trigger="app")
    assert (placement["cause"]["actor"], placement["cause"]["trigger"]) == ("session", "app")
    assert placement["cause"]["source"] == str(process.typeid)


async def test_a_command_to_a_window_carries_the_navigation_it_is() -> None:
    with called_by(CLICK["id"]):
        frame = json.loads(build_ui_command("navigate_dock", view_type="home"))
        script = json.loads(build_ui_command("run_script", code=""))
    assert (frame["cause"]["actor"], frame["cause"]["source"]) == ("session", f"agentic_process-{CLICK['id']}")
    assert script["cause"]["trigger"] == "script"
    assert "cause" not in json.loads(build_ui_command("desktop_notification"))


async def test_a_callback_and_an_agents_own_pages_are_the_systems_doing(tmp_path) -> None:
    from flow_sdk.builtin.agent import Agent
    from flow_sdk.builtin.agent_auto_open import AutoOpenPlan, AutoOpenTab

    process, tab = await _session(tmp_path)
    await tab.close()
    await process.deliver_when_idle("Check the deploy", source="callback")
    assert (await _record(tab.id))[1] == [("reopened", "system", "callback")]
    cause = (await Tab.get_one({"id": tab.id})).tab_events[0].cause
    assert (cause.source, cause.why) == ("callback", "Check the deploy")

    pointer = _file()
    agent = AsyncMock(typeid="agent-1", auto_open_plan=AsyncMock(return_value=AutoOpenPlan()))
    agent.auto_open_tabs.return_value = [AutoOpenTab(pointer=pointer)]
    await Agent._open_auto_tabs(agent, process)
    assert (await _record((await Tab.get_one({"pointer": pointer})).id))[0] == ("system", "auto_open")


async def test_leaving_and_entering_vibe_closing_and_reopening_move_the_children(tmp_path) -> None:
    process, host = await _session(tmp_path, "vibe")
    pointer = json.dumps({**json.loads(_file()), "tabHash": f"assets|x|@agentic_process-{process.id}"})
    child = await ensure_tab(pointer, parent_tab_id=host.id)
    for mode in ("standard", "vibe"):
        row = await Tab.get_one({"id": host.id})
        body = {"mode": mode, "intent": "switch", "expected_revision": row.workspace_revision, "cause": {**CLICK, "id": str(uuid.uuid4())}}
        assert (await call_local("POST", f"tab/{host.id}/transition", json=body)).status_code == 200
    await (await Tab.get_one({"id": host.id})).close()
    with caused_by({**CLICK, "id": str(uuid.uuid4())}) as reopening:
        await ensure_tab(host.pointer, target_type="agentic_process", target_id=process.id)
    assert (await _record(child.id))[1] == [
        ("moved_out", "user", "click"), ("moved_in", "user", "click"), ("reopened", "user", "click"),
    ]
    assert (await Tab.get_one({"id": child.id})).tab_events[-1].cause.id == reopening.id


async def test_a_child_whose_parent_is_deleted_says_so() -> None:
    parent = await ensure_tab(_file())
    child = Tab(id=str(uuid.uuid4()), pointer=_file(), parent_tab_id=parent.id)
    await child.save()
    await tabs._reparent_children({parent.id: None})
    row = await Tab.get_one({"id": child.id})
    assert (row.parent_tab_id, row.tab_events[0].event, row.tab_events[0].cause.trigger) == (None, "moved_out", "parent_deleted")


# ── the record ────────────────────────────────────────────────────────────────


async def test_the_record_is_kept_short_and_a_stale_save_cannot_erase_it() -> None:
    pointer = _file()
    with caused_by(CLICK):
        tab = await ensure_tab(pointer)
    stale = await Tab.get_one({"id": tab.id})
    for _ in range(MAX_TAB_EVENTS + 3):
        await (await Tab.get_one({"id": tab.id})).close()
        with caused_by():
            await ensure_tab(pointer)
    stale.name = "renamed"
    await stale.save()
    row = await Tab.get_one({"id": tab.id})
    assert row.name == "renamed" and row.opened_by.id == CLICK["id"]
    assert len(row.tab_events) == MAX_TAB_EVENTS and {e.event for e in row.tab_events} == {"reopened"}


async def test_the_record_is_never_sent_with_the_tab() -> None:
    with caused_by(CLICK):
        tab = await ensure_tab(_file())
    listed = (await call_local("GET", "tab/list_all")).json()["data"]["tabs"]
    assert tab.id in {t["id"] for t in listed}
    assert not [t for t in listed if {"opened_by", "tab_events"} & set(t)]
    assert not [name for name in ("opened_by", "tab_events") if Tab.is_api_field(name)]  # what an update to a window carries


@pytest.mark.parametrize("cause", [None, "garbage", 7, {"actor": "nobody"}, {**CLICK, "extra": 1}, {**CLICK, "source": "x\n" * 5000}])
async def test_whatever_a_window_sends_the_tab_opens(cause) -> None:
    pointer = _file()
    response = await call_local("POST", "tab/new_tab", json={"pointer": pointer, "cause": cause})
    assert response.status_code == 200, response.text
    opened = (await Tab.get_one({"pointer": pointer})).opened_by
    assert opened.actor == ("user" if isinstance(cause, dict) and "\n" in cause.get("source", "") else "unknown")
    assert len(opened.source) <= 200 and "\n" not in opened.label()


async def test_a_record_of_another_version_never_hides_a_tab() -> None:
    tab = await ensure_tab(_file())
    from sqlalchemy import text

    async with Tab._db.write_transaction(), Tab._db._session_ctx() as session:
        data = json.dumps({"id": 1, "actor": "robot"})
        await session.execute(text(
            "UPDATE entities SET data = json_set(data, '$.opened_by', json(:d), '$.tab_events', json(:l)) WHERE id = :id"
        ), {"d": data, "l": f"[{data}]", "id": tab.id})
    row = await Tab.get_one({"id": tab.id})
    assert row.opened_by is None and row.tab_events == []
    row.name = "still saves"
    await row.save()
    assert (await Tab.get_one({"id": tab.id})).name == "still saves"


async def test_without_a_cause_it_is_the_calling_session_or_unknown() -> None:
    assert current_cause().actor == "unknown"
    with called_by("p1"):
        assert current_cause(actor="system", trigger="navigate").label().startswith("nav=")
        assert (current_cause(actor="system", trigger="navigate").actor, current_cause().source) == ("session", "agentic_process-p1")
