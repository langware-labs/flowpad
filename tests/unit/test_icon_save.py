"""An icon somebody makes: where it is proposed to be saved, and what saving it changes."""

import json

import pytest

import flow_sdk.models.entities  # noqa: F401 -- registers the entity classes
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.annotation import Annotation
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.tag import Tag
from flow_sdk.fs_store.resolve import index_one, resolve_asset
from flow_sdk.icons.registry import IconRegistry
from flow_sdk.icons.save import icon_places, save_icon
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.schema.type_info import register_all

register_all()

SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M4 4h9"/></svg>'


@pytest.fixture(autouse=True)
def registry(monkeypatch) -> IconRegistry:
    reg = IconRegistry(discover_shipped=False)
    for module in ("flow_sdk.icons.registry", "flow_sdk.icons.save", "flow_sdk.assets.types.icon_pack"):
        monkeypatch.setattr(f"{module}.icons", reg)
    return reg


@pytest.fixture
async def project(tmp_path) -> Project:
    return await Project(name=f"{tmp_path.name} Board!", fs_storage_mount_path=str(tmp_path)).save()


@pytest.fixture
async def agent(project, tmp_path) -> Agent:
    folder = tmp_path / "agentic-assets" / "agent" / "helper"
    folder.mkdir(parents=True)
    (folder / "agent.json").write_text(json.dumps({"type": "agent", "name": "helper", "avatar": "Rocket"}))
    record = await index_one(await resolve_asset(folder, write=True, type_name="agent"))
    return await Agent.get_by_id(record.id)


async def _places(entity, **kw) -> list[str]:
    return [place.to for place in await icon_places(entity, **kw)]


@pytest.mark.asyncio
async def test_the_default_place_follows_what_the_icon_is_for(agent, project):
    prompt = Annotation(subkind="quick_prompt", target_type="project", target_id=project.id)
    assert await _places(agent) == ["project", "mine"]
    assert await _places(agent, tab=True) == ["mine", "project"]
    assert await _places(prompt) == ["mine", "project"]
    assert await _places(Tag(name="--ic--.idea")) == ["mine"]


@pytest.mark.asyncio
async def test_a_saved_icon_is_in_the_pack_and_on_the_agent(agent, tmp_path, registry):
    first = await save_icon(agent, SVG, "Paper Plane!")
    second = await save_icon(agent, SVG.replace("currentColor", "#E34A5F"), "paper plane")

    [pack] = [pack for pack in registry.packs if pack.kind.endswith("-board-icons")]
    assert (first["icon"], second["icon"]) == (f"{pack.kind}.paper-plane", f"{pack.kind}.paper-plane-2")
    assert [icon.tintable for icon in pack.icons] == [True, False]
    document = tmp_path / "agentic-assets" / "agent" / "helper" / "agent.json"
    assert json.loads(document.read_text())["avatar"] == (await Agent.get_by_id(agent.id)).avatar == second["icon"]


@pytest.mark.asyncio
async def test_a_tab_keeps_its_one_mark_and_its_colour(agent):
    await Annotation(
        subkind="note", target_type="agent", target_id=agent.id, data={"tab_color": True, "color": "pink"}
    ).save()
    saved = await save_icon(agent, SVG, "bolt", tab=True)

    [mark] = await Annotation.get_all({"match": {"target_id": agent.id}})
    assert (mark.data["icon"], mark.data["color"]) == (saved["icon"], "pink")
    assert saved["folder"].startswith(str(get_instance_settings().user_asset_root))
    assert (await Agent.get_by_id(agent.id)).avatar == "Rocket"


@pytest.mark.asyncio
async def test_a_tag_has_no_file_so_its_row_takes_the_icon():
    tag = await Tag(name="--ic--.saved").save()
    saved = await save_icon(tag, SVG, "receipt")
    assert (await Tag.get_by_id(tag.id)).icon_key == saved["icon"]


@pytest.mark.asyncio
async def test_a_tab_without_a_mark_gets_one(project):
    saved = await save_icon(project, SVG, "bolt", tab=True)
    [mark] = await Annotation.get_all({"match": {"target_id": project.id}})
    assert (mark.data["icon"], mark.data["tab_color"]) == (saved["icon"], True)


@pytest.mark.asyncio
@pytest.mark.parametrize("svg", [
    SVG.replace("<path", "<script>x()</script><path"),
    SVG.replace("<path", '<path fill="#E34A5F"'),
    SVG.replace('viewBox="0 0 24 24"', ""),
    "not a drawing",
])
async def test_a_drawing_that_cannot_be_an_icon_writes_nothing(agent, tmp_path, svg):
    with pytest.raises(ValueError):
        await save_icon(agent, svg, "bad")
    assert not (tmp_path / "agentic-assets" / "icon_pack").exists()
