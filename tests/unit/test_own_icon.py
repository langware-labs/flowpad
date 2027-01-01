"""Every asset that can have an icon of its own: its file says it, an old file is unchanged, clearing gives the type's back."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import flow_sdk.models.entities  # noqa: F401 -- registers the entity classes
from flow_sdk.builtin.icon_pack import IconPack
from flow_sdk.builtin.project import Project
from flow_sdk.cloud_client.shared.errors import HubError
from flow_sdk.config import default_service_config
from flow_sdk.core import Entity
from flow_sdk.core.webapp.nano import app_at
from flow_sdk.db import get_db_driver
from flow_sdk.fs_store.resolve import index_one, resolve_asset
from flow_sdk.fs_store.schema_registry import SchemaRegistry
from flow_sdk.icons.own import icon_field, set_icon
from flow_sdk.icons.registry import IconRegistry
from flow_sdk.icons.save import save_icon
from flow_sdk.request_context import methods
from flow_sdk.schema.type_info import register_all
from flow_sdk.storage.local_fs_driver import LocalStorageDriver

register_all()

SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M4 4h9"/></svg>'
TREE = "agentic-assets"
#: type -> its main file, and the smallest document of that type. ``mine`` is a key no schema knows.
FILES: dict[str, tuple[str, dict | str]] = {
    "agent": (f"{TREE}/agent/x/agent.json", {"type": "agent", "name": "x"}),
    "chart": (f"{TREE}/chart/x/CHART.md", "---\nname: x\nmine: kept\nformat: mermaid\n---\n\n# x\n"),
    "compute_op": (f"{TREE}/compute_op/x/compute_op.json", {"name": "x", "subkind": "python", "exe_data": {}}),
    "data_schema": (f"{TREE}/data_schema/x/data_schema.json", {"type": "data_schema", "name": "x", "mine": "kept"}),
    "data_source": (f"{TREE}/data_source/x/data_source.json", {"name": "x", "data_driver_name": "rss", "data_driver_config": {}, "mine": "kept"}),
    "dataset": (f"{TREE}/dataset/x/dataset.json", {"metadata": {"name": "x", "mine": "kept"}, "data": {"n": 1}}),
    "deck": (f"{TREE}/deck/x/deck.json", {"title": "x", "mine": "kept", "slides": []}),
    "deck_template": (f"{TREE}/deck_template/x/template.json", {"metadata": {"title": "x", "mine": "kept"}, "data": {"n": 1}}),
    "markdown": ("docs/x.md", "---\ntitle: x\nmine: kept\n---\n\n# x\n"),
    "micro_app": (f"{TREE}/webapp/x/webapp.json", {"name": "x"}),
    "monitor": (f"{TREE}/monitor/p_monitor_x/monitor.json", {"name": "x", "agentic_process_id": "p", "cron": "0 * * * *"}),
    "plan": (".claude/plans/x.md", "---\nmine: kept\n---\n\n# x\n"),
    "skill": (".claude/skills/x/SKILL.md", "---\nname: x\ndescription: d\nmine: kept\n---\n\nBody.\n"),
    "spec": (f"{TREE}/spec/x/spec.md", "---\ntitle: x\nmine: kept\n---\n\n# x\n"),
    "subagent": (".claude/agents/x.md", "---\nname: x\ndescription: d\nmine: kept\n---\n\nBody.\n"),
    "task": ("tasks/x/task.md", "---\ntitle: x\n---\n\nBody.\n"),
    "trigger": (f"{TREE}/trigger/x/trigger.json", {"name": "x", "tag": {"on": "a.b"}}),
    "wizard": (f"{TREE}/wizard/x/wizard.json", {"name": "x", "steps": [{"id": "s", "ref": "an-op"}]}),
}


@pytest.fixture(autouse=True)
def blobs(tmp_path, monkeypatch):
    """Where a row keeps the body of a document, outside a running server."""
    monkeypatch.setattr(default_service_config, "development", True)
    methods.set_default_test_storage_fallback(LocalStorageDriver(str(tmp_path / "blobs")))
    yield
    methods.set_default_test_storage_fallback(None)


@pytest.fixture(autouse=True)
def registry(monkeypatch) -> IconRegistry:
    reg = IconRegistry(discover_shipped=False)
    for module in ("flow_sdk.icons.registry", "flow_sdk.icons.save", "flow_sdk.icons.own", "flow_sdk.assets.types.icon_pack"):
        monkeypatch.setattr(f"{module}.icons", reg)
    return reg


async def _asset(tmp_path: Path, type_name: str) -> tuple[Entity, Path]:
    await Project(name=f"{tmp_path.name} {type_name}", fs_storage_mount_path=str(tmp_path)).save()
    where, document = FILES[type_name]
    main = tmp_path / where
    main.parent.mkdir(parents=True, exist_ok=True)
    main.write_text(document if isinstance(document, str) else json.dumps(document))
    root = SchemaRegistry.get(type_name).storage_root_for(main)
    record = await index_one(await resolve_asset(root, write=True, type_name=type_name))
    return await _again(type_name, record.id), main


async def _again(type_name: str, entity_id: str) -> Entity:
    return await Entity.load_by_type(type_name, entity_id)


def test_every_type_with_an_icon_of_its_own_is_here():
    with_files = {t.type_name for t in SchemaRegistry._types.values() if t.icon_field} - {"tag", "project"}
    assert with_files == set(FILES)


@pytest.mark.asyncio
@pytest.mark.parametrize("type_name", FILES)
async def test_its_file_says_its_icon(tmp_path, type_name):
    entity, main = await _asset(tmp_path, type_name)
    field, before = icon_field(entity), main.read_text()
    assert not getattr(entity, field), "a file that says no icon has none"

    saved = await save_icon(entity, SVG, "leaf")
    entity = await _again(type_name, entity.id)
    [pack] = await IconPack.get_all({"name": saved.icon.split(".")[0]})
    assert (getattr(entity, field), entity.icon_pack) == (saved.icon, str(pack.typeid))
    assert ("kept" in before) == ("kept" in main.read_text()), "a key it did not know was lost"

    await entity.save()  # some types write their file again on every save
    assert saved.icon in main.read_text()

    [row] = [row for row in await get_db_driver().list_own_icons() if row["id"] == entity.id]
    assert (row["type"], row["path"], row["icon"]) == (type_name, entity.asset_ref, saved.icon)

    await set_icon(await _again(type_name, entity.id), "Rocket")
    entity = await _again(type_name, entity.id)
    assert (getattr(entity, field), entity.icon_pack or "") == ("Rocket", "")

    await set_icon(entity, None)
    assert not getattr(await _again(type_name, entity.id), field)
    assert "Rocket" not in main.read_text()


@pytest.mark.asyncio
async def test_a_nano_app_says_its_icon_in_its_own_page(tmp_path):
    project = await Project(name=f"{tmp_path.name} nano", fs_storage_mount_path=str(tmp_path)).save()
    page = tmp_path / "review.html"
    page.write_text('<title>R</title>\n<script type="application/json" id="nano-app">{"name": "r", "mine": "</b>"}</script>\n<p>x</p>'.replace("</b>", "<\\/b>"))
    (tmp_path / "plain.html").write_text("<p>no manifest</p>")
    assert await app_at(tmp_path / "plain.html") is None

    row, _ = await app_at(page)
    assert (row.type, row.project_id, row.asset_ref) == ("micro_app", project.id, "")
    saved = await save_icon(row, SVG, "leaf")
    row, app = await app_at(page)
    assert app.icon == row.icon == saved.icon and app.icon_pack == row.icon_pack != ""
    assert app.id == row.id, "from now on the file says which app it is"
    assert [own for own in await get_db_driver().list_own_icons() if own["id"] == row.id] == [
        {"id": row.id, "type": "micro_app", "path": row.page, "icon": saved.icon, "icon_pack": app.icon_pack, "color": ""}
    ]
    await set_icon(row, None)
    assert page.read_text() == (
        '<title>R</title>\n<script type="application/json" id="nano-app">{"name": "r", "mine": "<\\/b>", "id": "%s"}</script>\n<p>x</p>' % row.id
    )
    assert not (await app_at(page))[0].icon


@pytest.mark.asyncio
async def test_a_shipped_thing_and_a_broken_file_are_refused_in_words(tmp_path):
    entity, main = await _asset(tmp_path, "micro_app")
    main.write_text(json.dumps({"name": "x", "nobody": "knows this key"}))
    with pytest.raises(ValueError, match="webapp.json has a mistake"):
        await set_icon(entity, "Rocket")

    entity.scope = "system"
    before = main.read_text()
    with pytest.raises(ValueError, match="comes with Flowpad"):
        await set_icon(entity, "Rocket")
    assert main.read_text() == before


@pytest.fixture
async def project(tmp_path) -> Project:
    return await Project(name=tmp_path.name, fs_storage_mount_path=str(tmp_path)).save()


async def _look(project: Project) -> tuple[str, str]:
    row = await Project.get_by_id(project.id)
    return row.icon or "", row.icon_color or ""


@pytest.mark.asyncio
async def test_a_project_says_the_name_and_the_colour_of_its_icon(project):
    await set_icon(project, "Rocket", color="blue")
    assert await _look(project) == ("Rocket", "blue")
    [row] = [own for own in await get_db_driver().list_own_icons() if own["id"] == project.id]
    assert (row["type"], row["icon"], row["color"]) == ("project", "Rocket", "blue")
    kept = SchemaRegistry.get("project").meta_model.model_validate(project.model_dump())
    assert (kept.icon, kept.icon_color) == ("Rocket", "blue"), "a rebuilt database would lose it"

    saved = await save_icon(project, SVG, "leaf")  # drawn: an asset of the project, which keeps only its name
    assert saved.to == "project" and Path(saved.file).is_file()
    assert await _look(project) == (saved.icon, "blue"), "a new icon keeps the colour"

    with pytest.raises(ValueError, match="no color 'mauve'"):
        await set_icon(project, "Rocket", color="mauve")
    await set_icon(project, None)
    assert await _look(project) == ("", "")


@pytest.mark.asyncio
async def test_the_icon_of_a_shared_project_goes_to_the_hub_first(project, monkeypatch):
    sent: list[tuple] = []

    async def hub(method, type_name, entity_id, payload=None, **_):
        sent.append((method, type_name, entity_id, payload))
        if payload["icon"] == "Lock":
            raise HubError(403, "Missing request info(Action is not permitted)")

    monkeypatch.setattr("flow_sdk.cloud_client.hub_proxy.HubProxy.call", hub)
    monkeypatch.setattr("flow_sdk.cli.auth.hub_login.is_logged_in", lambda: True)
    monkeypatch.setattr("flow_sdk.instance_settings.privacy_mode.is_local_mode", lambda: False)
    await set_icon(project, "Star")
    assert not sent, "a project nobody shares stays here"

    project.remote = True
    await set_icon(project, "Rocket", color="red")
    look = {"icon": "Rocket", "icon_color": "red"}
    assert sent == [("PUT", "project", project.id, look)]
    assert look.items() <= project._hub_body().items() and Project.accepted_from_hub(look) == look
    with pytest.raises(ValueError, match="You can see this project, but not change it"):
        await set_icon(project, "Lock")
    assert await _look(project) == ("Rocket", "red")


@pytest.mark.asyncio
async def test_a_shipped_project_keeps_its_icon(project):
    project.system = True
    with pytest.raises(ValueError, match="comes with Flowpad"):
        await set_icon(project, "Rocket")
