"""Where a ``flow show`` is presented is decided in the backend (``tab.show_placement``).

The calling process → its one Tab row (every presentation of a process folds onto
``shell|agentic_process-<id>``) → is that row a HOST (Vibe) tab? The answer is
stamped on the show so every client agrees; it used to be each frontend's guess
from the one app-wide view mode, which two sessions shown two ways cannot share.

Real DB, no mocks (session SQLite fixture from tests/conftest.py).
"""

from __future__ import annotations

import json
import uuid

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.tab import Tab, _http_transition, ensure_tab, show_placement
from flow_sdk.responses.response import ApiFailResponse

from ._graph_client import call_local

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval


def _pointer(view_type: str, process_id: str) -> str:
    """The stored pointer the frontend writes: the real viewType, the folded tabHash."""
    sub = f"agentic_process-{process_id}"
    return json.dumps({"viewType": view_type, "pointer": sub, "tabHash": f"shell|{sub}"})


async def _open(view_type: str, process_id: str) -> Tab:
    return await ensure_tab(_pointer(view_type, process_id), target_type="agentic_process", target_id=process_id)


@pytest.mark.asyncio
async def test_a_vibe_tab_is_a_host() -> None:
    pid = str(uuid.uuid4())
    tab = await _open("vibe", pid)

    assert await show_placement(pid) == {"tab_id": tab.id, "host": True, "project_id": None}


async def _transition(tab: Tab, mode: str, intent: str = "switch", status: int = 200) -> Tab:
    response = await _http_transition(tab, mode, intent, tab.workspace_revision)
    assert (response.status_code if isinstance(response, ApiFailResponse) else 200) == status
    return await Tab.get_one({"id": tab.id})


async def test_only_an_explicit_transition_or_first_show_changes_a_session(tmp_path) -> None:
    proc = AgenticProcess(workdir=str(tmp_path), pty_mode=False)
    await proc.save()
    tab = await _open("shell", proc.id)
    assert (await show_placement(proc.id))["enter"]
    assert (await _open("vibe", proc.id)).vibe_mode == "auto"  # stale address
    host = await _transition(tab, "vibe", "auto")
    assert host.id == tab.id and (await show_placement(proc.id))["host"]
    await _transition(tab, "advanced", status=409)  # stale revision
    assert (await _open("shell", proc.id)).vibe_mode == "on"
    plain = await _transition(host, "standard")
    assert plain.vibe_mode == "off" and "enter" not in await show_placement(proc.id)
    await _transition(plain, "vibe", "auto", status=409)
    assert (await AgenticProcess.get_by_id(proc.id)).last_mode == "standard"


async def test_reentry_restores_pairing_when_document_also_open_independently(tmp_path) -> None:
    proc = AgenticProcess(workdir=str(tmp_path))
    await proc.save()
    host = await _open("vibe", proc.id)
    sub = f"editor/markdown/vfs/compute_node-@local{tmp_path}/doc.md"
    own = await ensure_tab(json.dumps({"viewType": "assets", "pointer": sub}))
    nested = json.dumps({"viewType": "assets", "pointer": sub, "tabHash": f"assets|{sub}|@agentic_process-{proc.id}"})
    child = await ensure_tab(nested, parent_tab_id=host.id)
    plain = await _transition(host, "advanced")
    assert not (await Tab.get_one({"id": child.id})).visible
    await _transition(plain, "vibe")
    assert (await Tab.get_one({"id": child.id})).visible
    assert (await Tab.get_one({"id": own.id})).parent_tab_id is None


async def test_shared_file_stays_available_when_the_first_of_two_workspaces_returns(tmp_path) -> None:
    from flow_sdk.builtin.agent_auto_open import workspace_tab_pointer

    project = Project(name="shared document", fs_storage_mount_path=str(tmp_path))
    await project.save()
    pointer = json.dumps({"viewType": "assets", "pointer": f"editor/markdown/vfs/compute_node-@local{tmp_path}/a.md"})
    pairs = []
    for _ in range(2):
        proc = AgenticProcess(workdir=str(tmp_path), project_id=project.id)
        await proc.save()
        host = await _open("vibe", proc.id)
        child = await ensure_tab(
            workspace_tab_pointer(pointer, f"agentic_process-{proc.id}"), parent_tab_id=host.id, project_id=project.id,
        )
        pairs.append((await _transition(host, "advanced"), child.id))
    for plain, child_id in pairs:
        child = await Tab.get_one({"id": child_id})
        assert child.visible and child.parent_tab_id is None
        await _transition(plain, "vibe")
        assert (await Tab.get_one({"id": child_id})).parent_tab_id == plain.id


@pytest.mark.parametrize("already_open", [False, True])
async def test_detached_path_and_indexed_document_share_one_top_level_slot(tmp_path, already_open) -> None:
    from flow_sdk.builtin.claude_memory_entities import Docs

    proc = AgenticProcess(workdir=str(tmp_path))
    await proc.save()
    host = await _open("vibe", proc.id)
    file = tmp_path / "report.md"
    sub = f"editor/markdown/vfs/compute_node-@local{file}"
    child = await ensure_tab(json.dumps({
        "viewType": "assets", "pointer": sub, "tabHash": f"assets|{sub}|@agentic_process-{proc.id}",
    }), parent_tab_id=host.id)
    doc = Docs(name="report", asset_ref=str(file))
    await doc.save()
    pointer = json.dumps({"viewType": "assets", "pointer": f"editor/markdown/typeid/{doc.typeid}"})
    if already_open:
        await ensure_tab(pointer, target_type=doc.type, target_id=doc.id)
    plain = await _transition(host, "advanced")
    indexed = await ensure_tab(pointer, target_type=doc.type, target_id=doc.id)
    assert not (await Tab.get_one({"id": child.id})).visible
    assert indexed.visible
    await _transition(plain, "vibe")
    assert (await Tab.get_one({"id": child.id})).visible
    assert (await Tab.get_one({"id": indexed.id})).visible == already_open


@pytest.mark.asyncio
async def test_no_open_tab_means_no_anchor() -> None:
    """A background agent (no tab ever) and a closed tab both answer the same:
    nothing to pin into, nothing to sit beside."""
    never = str(uuid.uuid4())
    assert await show_placement(never) == {"tab_id": None, "host": False, "project_id": None}

    closed = str(uuid.uuid4())
    tab = await _open("vibe", closed)
    await tab.close()
    assert await show_placement(closed) == {"tab_id": None, "host": False, "project_id": None}


@pytest.mark.asyncio
async def test_a_show_carries_the_process_project(tmp_path) -> None:
    """The tab minted for a shown file no project owns belongs to the SHOWING
    process's project — through the real ``/show`` action, the route both the
    worker and the user's terminal reach. Proven missing on prod 2026-10-13: a
    snippet shown from a project chat was minted project-less, so the project's
    strip had no chip to light."""
    project = Project(name="show project", fs_storage_mount_path=str(tmp_path))
    await project.save()
    process = AgenticProcess(workdir=str(tmp_path), project_id=project.id, pty_mode=False)
    await process.save()
    tab = await _open("shell", process.id)
    snippet = tmp_path.parent / "snippet.py"  # outside the project
    snippet.write_text("# %% flowpad:snippet\nprint('hi')\n")

    response = await call_local("POST", f"agentic_process/{process.id}/show", json={"path": str(snippet)})

    assert response.status_code == 200, response.text
    shown = await AgenticProcess.get_by_id(process.id)
    placement = {"tab_id": tab.id, "host": False, "project_id": project.id, "enter": True}
    cause = shown.context_data["show_placement"].pop("cause")
    assert shown.context_data["show_placement"] == placement
    assert (cause["actor"], cause["source"]) == ("session", str(process.typeid))


@pytest.mark.asyncio
@pytest.mark.parametrize("address", ["typeid", "path"])
async def test_an_indexed_item_whose_file_is_gone_is_not_shown(tmp_path, address) -> None:
    from flow_sdk.builtin.claude_memory_entities import Markdown

    file = tmp_path / "gone.md"
    doc = Markdown(name="gone", asset_ref=str(file))
    await doc.save()  # writes the file
    process = AgenticProcess(workdir=str(tmp_path), pty_mode=False)
    await process.save()
    file.unlink()

    target = {"typeid": str(doc.typeid), "path": str(file)}[address]
    response = await call_local("POST", f"agentic_process/{process.id}/show", json={address: target})

    answer = response.json()["data"]
    assert (answer["exit_code"], answer["verdict"], answer["delivered"]) == (4, "not_found", False)
    assert "last_shown" not in ((await AgenticProcess.get_by_id(process.id)).context_data or {})


@pytest.mark.asyncio
async def test_cross_project_show_tab_keeps_callers_project(tmp_path) -> None:
    from flow_sdk.builtin.claude_memory_entities import Docs

    caller = Project(name="caller", fs_storage_mount_path=str(tmp_path / "caller"))
    owner = Project(name="owner", fs_storage_mount_path=str(tmp_path / "owner"))
    await caller.save()
    await owner.save()
    doc = Docs(title="Gaps", project_id=owner.id)
    await doc.save()
    pointer = json.dumps({"viewType": "project", "pointer": f"{caller.id}/editor/markdown/typeid/markdown-{doc.id}"})
    response = await call_local("POST", "tab/new_tab", json={
        "pointer": pointer, "target_type": "markdown", "target_id": doc.id, "project_id": owner.id,
    })
    assert response.status_code == 200, response.text
    tab = await Tab.get_one({"pointer": pointer})
    assert tab.project_id == caller.id
    assert (await Docs.get_by_id(doc.id)).project_id == owner.id

    listed = await call_local("GET", "tab/list", params={"project": caller.id})
    assert tab.id in {row["id"] for row in listed.json()["data"]["tabs"]}
    from flow_sdk.builtin.tab import reconcile_tab_project

    await reconcile_tab_project("markdown", doc.id, owner.id)
    assert (await Tab.get_by_id(tab.id)).project_id == caller.id


@pytest.mark.asyncio
async def test_show_placement_uses_the_open_tab_project(tmp_path) -> None:
    project = Project(name="presentation", fs_storage_mount_path=str(tmp_path))
    await project.save()
    process = AgenticProcess(pty_mode=False)
    await process.save()
    tab = await ensure_tab(_pointer("shell", process.id), target_type="agentic_process",
                           target_id=process.id, project_id=project.id)
    assert (await show_placement(process.id))["project_id"] == tab.project_id


@pytest.mark.asyncio
async def test_dataset_show_reports_failure_without_a_receiver(tmp_path) -> None:
    """flow show entity → /show. A saved session tab cannot receive a show by itself."""
    from flow_sdk.builtin.dataset import Dataset
    from flow_sdk.builtin.faas.micro_app import WebApp
    from flow_sdk.builtin.faas.webapp_spec import EDITOR_KIND
    from flow_sdk.server.routes.websocket import get_connection_infos
    from tests.unit.agent._seed import seed_project

    project = await seed_project(tmp_path)
    folder = tmp_path / "agentic-assets/dataset/companies"
    dataset = Dataset(name="companies", project_id=project.id, asset_ref=str(folder))
    await dataset.save()
    editor = WebApp(
        name="companies-editor", project_id=project.id, kind=EDITOR_KIND, edits=["dataset"],
        asset_ref=str(tmp_path / "agentic-assets/webapp/companies-editor"),
    )
    await editor.save()
    process = AgenticProcess(workdir=str(tmp_path), project_id=project.id, pty_mode=False)
    await process.save()
    host = await _open("vibe", process.id)
    assert (await _transition(host, "standard")).vibe_mode == "off"
    assert not get_connection_infos()

    response = await call_local("POST", f"agentic_process/{process.id}/show", json={"typeid": str(dataset.typeid)})
    assert response.status_code == 200, response.text
    answer = response.json()["data"]
    assert answer["value"]["editor_typeid"] == str(editor.typeid)
    assert answer["value"]["typeid"] == str(dataset.typeid)
    assert (answer["exit_code"], answer["verdict"], answer["delivered"]) == (1, "no_browser", False)
    assert "No Flowpad tab" in answer["detail"]


@pytest.mark.asyncio
async def test_show_rejects_an_entity_without_a_viewer_or_file() -> None:
    process = AgenticProcess(pty_mode=False)
    await process.save()
    tab = await _open("shell", process.id)
    response = await call_local("POST", f"agentic_process/{process.id}/show", json={"typeid": str(tab.typeid)})
    answer = response.json()["data"]
    assert (answer["exit_code"], answer["verdict"], answer["delivered"]) == (4, "no_editor", False)
    assert str(tab.typeid) in answer["detail"]


@pytest.mark.asyncio
async def test_only_the_selected_window_can_confirm_a_show() -> None:
    from flow_sdk.notifications.tab_script import tab_request
    from flow_sdk.server.routes.websocket import handle_json_message

    with tab_request("active") as (request_id, result):
        reply = {"message_type": "ui_command_result", "request_id": request_id, "ok": True}
        await handle_json_message("other", None, reply)
        assert not result.done()
        await handle_json_message("active", None, {**reply, "ok": False, "error": "No viewer"})
        assert result.result() == {"ok": False, "error": "No viewer"}


@pytest.mark.asyncio
async def test_a_tab_without_the_app_gets_the_show_without_waiting_for_an_answer(monkeypatch) -> None:
    """The SDK alone (a script, a jsdom test) reports a browser context but runs no show listener: waiting
    for its answer cost every show two seconds."""
    from flow_sdk.core import navigate
    from flow_sdk.server.routes import websocket

    monkeypatch.setattr(websocket, "_active_connections", {"sdk": websocket.ConnectionInfo(ws=None)})
    await websocket.handle_json_message("sdk", None, {"message_type": "browser_context", "context": {}})
    process = AgenticProcess(pty_mode=False)
    await process.save()

    answer = await navigate.deliver("preferences", {"kind": "dock", "view_type": "preferences"}, process=process)
    assert (answer.exit_code, answer.delivered) == (0, True)
