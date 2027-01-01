"""An icon somebody makes: where it is proposed to be saved, and what saving it changes."""

import json

import pytest

import flow_sdk.models.entities  # noqa: F401 -- registers the entity classes
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.annotation import Annotation
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.tag import Tag
from flow_sdk.fs_store.resolve import index_one, resolve_asset
from flow_sdk.icons.registry import IconRegistry
from flow_sdk.icons.drafts import add_drafts, drafts_of, save_draft, undo_draft
from flow_sdk.icons.save import icon_places, save_icon, undo_save
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.schema.data_spec.icon_draft_spec import IconDraftSpec
from flow_sdk.schema.type_info import register_all

register_all()

SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M4 4h9"/></svg>'


@pytest.fixture(autouse=True)
def registry(monkeypatch) -> IconRegistry:
    reg = IconRegistry(discover_shipped=False)
    for module in ("icons.registry", "icons.own", "icons.save", "icons.drafts", "assets.types.icon_pack"):
        monkeypatch.setattr(f"flow_sdk.{module}.icons", reg)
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
    assert (first.icon, second.icon) == (f"{pack.kind}.paper-plane", f"{pack.kind}.paper-plane-2")
    assert [icon.tintable for icon in pack.icons] == [True, False]
    document = tmp_path / "agentic-assets" / "agent" / "helper" / "agent.json"
    assert json.loads(document.read_text())["avatar"] == (await Agent.get_by_id(agent.id)).avatar == second.icon


@pytest.mark.asyncio
async def test_a_tab_keeps_its_one_mark_and_its_colour(agent):
    await Annotation(
        subkind="note", target_type="agent", target_id=agent.id, data={"tab_color": True, "color": "pink"}
    ).save()
    saved = await save_icon(agent, SVG, "bolt", tab=True)

    [mark] = await Annotation.get_all({"match": {"target_id": agent.id}})
    assert (mark.data["icon"], mark.data["color"]) == (saved.icon, "pink")
    assert saved.file.startswith(str(get_instance_settings().user_asset_root))
    assert (await Agent.get_by_id(agent.id)).avatar == "Rocket"


@pytest.mark.asyncio
async def test_a_tag_has_no_file_so_its_row_takes_the_icon():
    tag = await Tag(name="--ic--.saved").save()
    saved = await save_icon(tag, SVG, "receipt")
    assert (await Tag.get_by_id(tag.id)).icon_key == saved.icon


@pytest.mark.asyncio
async def test_a_tab_without_a_mark_gets_one(project):
    saved = await save_icon(project, SVG, "bolt", tab=True)
    [mark] = await Annotation.get_all({"match": {"target_id": project.id}})
    assert (mark.data["icon"], mark.data["tab_color"]) == (saved.icon, True)
    await undo_save(project, saved, tab=True)
    assert not await Annotation.get_all({"match": {"target_id": project.id}}), "a mark that says nothing goes"


@pytest.mark.asyncio
async def test_a_folder_that_cannot_be_written_says_so(agent, tmp_path):
    assets = tmp_path / "agentic-assets"
    assets.chmod(0o555)
    try:
        with pytest.raises(ValueError, match="folder is read-only"):
            await save_icon(agent, SVG, "bolt")
    finally:
        assets.chmod(0o755)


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


@pytest.fixture
async def chat(project) -> AgenticProcess:
    return await AgenticProcess(project_id=project.id, pty_mode=False).save()


def _drawing(name: str) -> IconDraftSpec:
    return IconDraftSpec(name=name, svg=SVG)


@pytest.mark.asyncio
async def test_a_page_keeps_every_choice_until_it_is_for_another_thing(chat, agent):
    await add_drafts(chat, [_drawing("robot"), _drawing("bolt")], target=str(agent.typeid))
    await add_drafts(chat, [_drawing("round robot")])
    chat = await AgenticProcess.get_by_id(chat.id)
    assert [d.name for d in drafts_of(chat).drafts] == ["robot", "bolt", "round robot"]
    shown = chat.context_data["last_shown"]
    assert (shown["view_type"], shown["options"]) == ("icon-builder", {"for": str(agent.typeid)})

    await add_drafts(chat, [_drawing("tab")], target=str(agent.typeid), tab=True)
    assert [d.name for d in drafts_of(chat).drafts] == ["tab"]
    with pytest.raises(ValueError):
        await add_drafts(chat, [_drawing("bad").model_copy(update={"svg": SVG.replace("<path", "<script/><path")})])


@pytest.mark.asyncio
async def test_undo_puts_the_old_icon_back_and_removes_the_file(chat, agent, tmp_path, registry):
    await add_drafts(chat, [_drawing("robot"), _drawing("bolt")], target=str(agent.typeid))
    first = await save_draft(chat, 1)
    assert await save_draft(chat, 1) == first, "saying it twice saves it once"
    assert (first.to, (await Agent.get_by_id(agent.id)).avatar) == ("project", first.icon)

    await undo_draft(chat)
    assert (await Agent.get_by_id(agent.id)).avatar == "Rocket"
    assert drafts_of(chat).saved is None
    assert first.icon.split(".")[0] not in {pack.kind for pack in registry.packs}
    assert not list((tmp_path / "agentic-assets" / "icon_pack").iterdir())

    second = await save_draft(chat, 2, "mine")
    assert second.file.startswith(str(get_instance_settings().user_asset_root))


@pytest.mark.asyncio
async def test_an_icon_flowpad_has_is_put_on_and_never_copied(chat, agent, tmp_path):
    await add_drafts(chat, [IconDraftSpec(name="Slack", icon="Bot")], target=str(agent.typeid))
    saved = await save_draft(chat, 1)
    assert (saved.icon, saved.file, (await Agent.get_by_id(agent.id)).avatar) == ("Bot", "", "Bot")
    assert not (tmp_path / "agentic-assets" / "icon_pack").exists()
    await undo_draft(chat)
    assert (await Agent.get_by_id(agent.id)).avatar == "Rocket"


@pytest.mark.asyncio
async def test_an_icon_that_cannot_be_put_on_leaves_no_file(agent, tmp_path):
    document = tmp_path / "agentic-assets" / "agent" / "helper" / "agent.json"
    document.write_text("{ not json")
    with pytest.raises(ValueError, match="fix the file first"):
        await save_icon(agent, SVG, "bolt")
    assert document.read_text() == "{ not json"
    assert not list((tmp_path / "agentic-assets" / "icon_pack").iterdir())
