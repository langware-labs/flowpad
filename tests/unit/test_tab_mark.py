"""A tab's own icon and color: one row for both, and nothing written for a name that is not there."""

import re
from pathlib import Path

import pytest

import flow_sdk.models.entities  # noqa: F401 -- registers the entity classes
from flow_sdk.builtin.annotation import Annotation
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.tab_mark import TAB_COLORS, set_tab_look

PALETTE_TS = Path(__file__).resolve().parents[2] / "ui/src/components/notes/note-palette.ts"


@pytest.fixture
async def thing(tmp_path) -> Project:
    return await Project(name=tmp_path.name, fs_storage_mount_path=str(tmp_path)).save()


async def _marks(thing) -> list[dict]:
    return [mark.data for mark in await Annotation.get_all({"match": {"target_id": thing.id}})]


@pytest.mark.asyncio
async def test_icon_and_color_share_one_row_and_go_one_by_one(thing):
    assert await set_tab_look(thing) == await set_tab_look(thing, color="") == {"icon": "", "color": ""}
    assert not await _marks(thing), "reading, or taking away nothing, writes nothing"
    assert await set_tab_look(thing, icon="rocket") == {"icon": "rocket", "color": ""}
    assert await set_tab_look(thing, color="blue") == {"icon": "rocket", "color": "blue"}
    [mark] = await _marks(thing)
    assert mark == {"tab_color": True, "icon": "rocket", "color": "blue"}
    assert await set_tab_look(thing) == {"icon": "rocket", "color": "blue"}

    assert await set_tab_look(thing, icon="") == {"icon": "", "color": "blue"}
    assert await set_tab_look(thing, color="") == {"icon": "", "color": ""}
    assert not await _marks(thing), "a mark that says nothing goes"


@pytest.mark.asyncio
async def test_a_note_on_the_same_thing_is_not_its_tab_mark(thing):
    await Annotation(subkind="note", target_type="project", target_id=thing.id, content="hi", data={"color": "pink"}).save()
    await set_tab_look(thing, icon="🚀")
    await set_tab_look(thing, icon="")
    assert await _marks(thing) == [{"color": "pink"}]


@pytest.mark.asyncio
@pytest.mark.parametrize(("look", "said"), [
    ({"icon": "brands.no-such-brand"}, "not the name of an icon"),
    ({"icon": "a/b.svg"}, "not the name of an icon"),
    ({"icon": "!!!"}, "not the name of an icon"),
    ({"color": "purple"}, "violet"),
])
async def test_a_name_that_is_not_there_changes_nothing(thing, look, said):
    with pytest.raises(ValueError, match=said):
        await set_tab_look(thing, **look)
    assert not await _marks(thing)


def test_the_colors_are_the_pickers():
    block = re.search(r"NOTE_COLOR_TOKENS = \[(.*?)\]", PALETTE_TS.read_text(encoding="utf-8"), re.DOTALL)
    assert block and tuple(re.findall(r"'(\w+)'", block.group(1))) == TAB_COLORS
