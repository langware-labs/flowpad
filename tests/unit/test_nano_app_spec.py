"""A nano-app is one ``.html`` file: its manifest is read from the file, its header is text."""
import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

import flow_sdk.models.entities  # noqa: F401 -- registers the entity classes
from flow_sdk.api.api_types.identifier import is_valid_entity_id, mint_uuid
from flow_sdk.builtin.faas.micro_app import WebApp
from flow_sdk.builtin.faas.webapp_spec import CONVERSATION_KIND, VIEWER_KIND, WEBAPP_KIND
from flow_sdk.builtin.skill import Skill
from flow_sdk.builtin.webapp_placement import prune_delivery_rows
from flow_sdk.core.display_target import resolve_display_target
from flow_sdk.core.webapp import coordinator
from flow_sdk.core.webapp.nano import app_at, read_nano_app, render_header
from flow_sdk.db import get_db_driver
from flow_sdk.fs_store.path_utils import canonical_posix_path
from flow_sdk.schema.data_spec.nano_app_spec import NanoAppSpec
from flow_sdk.server.search_filters import ScopeFilter, apply_scope_filter

APP = """<!doctype html><html><head>
<script type="application/json" id="nano-app">{"name": "review", "title": "Review", "input": "crm.lead", "vendor": 1}</script>
</head><body>
<template data-slot="header">{{status}} ·
  {{counts.rows}} rows {{missing}}</template>
<template data-slot="block"><p>block</p></template>
<main data-slot="page"><script>1 < 2</script></main>
</body></html>"""


def test_the_file_says_what_it_is():
    app = read_nano_app(APP)
    assert app == NanoAppSpec(name="review", title="Review", input="crm.lead")


def test_an_ordinary_page_is_not_a_nano_app():
    assert read_nano_app("<html><body><main data-slot='page'>hi</main></body></html>") is None


@pytest.mark.parametrize("manifest", ["{not json", "[]", '{"title": "No name"}'])
def test_a_manifest_that_cannot_name_the_app_is_refused(manifest):
    with pytest.raises(ValueError):
        read_nano_app(f'<script type="application/json" id="nano-app">{manifest}</script>')


def test_the_header_is_one_line_of_text_filled_from_the_data():
    assert render_header(APP, {"status": "Needs <b>review</b>", "counts": {"rows": 6}}) == "Needs <b>review</b> · 6 rows"


def test_a_file_with_no_header_slot_answers_its_title():
    page = '<script type="application/json" id="nano-app">{"name": "review", "title": "Review"}</script><main>x</main>'
    assert render_header(page, {}) == "Review"


def test_the_kind_is_registered():
    from flow_sdk.fs_store.schema_registry import SchemaRegistry
    from flow_sdk.schema.data_spec._kinds import register_builtin_kinds

    register_builtin_kinds()
    assert SchemaRegistry.kind_for(NanoAppSpec) == "nano_app"


async def test_an_app_an_agent_shows_opens_on_the_value_beside_it(tmp_path):
    """The page's key names the shown file, so the app reads and saves in that folder and in no other."""
    from flow_sdk.builtin.faas.desktop_actions import _app_launcher
    from flow_sdk.core.display_target import resolve_display_target
    from flow_sdk.core.navigate import with_state_key
    from flow_sdk.core.webapp import page_key
    from flow_sdk.core.webapp.nano import read_app_data, save_app_data

    page = tmp_path / "app.html"
    page.write_text(APP, encoding="utf-8")
    shown = lambda path: page_key.lookup(with_state_key({"kind": "vfs", "path": str(path)}, None)["state_key"]).context  # noqa: E731
    assert shown(page) == {}, "no value beside it: an ordinary page"

    (tmp_path / "crm.lead.value.json").write_text(json.dumps({"spec_kind": "crm.lead", "name": "Dana"}), encoding="utf-8")
    assert shown(page) == {"app": str(page)}
    assert (await resolve_display_target(path=str(page)))["name"] == read_nano_app(APP).title, "not app.html"
    assert "state=" in Path(_app_launcher(str(page), "http://localhost:1")).read_text(encoding="utf-8")
    (tmp_path / "other.html").write_text(APP, encoding="utf-8")
    assert shown(tmp_path / "other.html") == {}

    assert (read_app_data(page).input, read_app_data(page).saved) == ({"spec_kind": "crm.lead", "name": "Dana"}, None)
    save_app_data(page, {"rejected": ["a"]})
    assert read_app_data(page).saved == {"rejected": ["a"]}

    page.write_text(APP.replace("crm.lead", "../crm.lead"), encoding="utf-8")
    with pytest.raises(ValueError):
        read_app_data(page)


async def test_flowpads_window_names_the_conversation_an_app_keeps_something_in_and_a_page_never_does(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.core.webapp import page_key
    from flow_sdk.schema.data_spec.page_state_spec import PageState
    from flow_sdk.server.middleware.state_key_middleware import StateKeyMiddleware
    from flow_sdk.server.routes import pages

    monkeypatch.setattr(page_key, "enforced", lambda: True)
    one, two = [await Conversation(title=title).save() for title in ("one", "two")]
    app = FastAPI()
    app.include_router(pages.router)
    app.add_middleware(StateKeyMiddleware)
    client = TestClient(app, base_url="http://localhost:9007")
    window, page = ({page_key.HEADER: key} for key in (page_key.app_key(), page_key.mint(PageState(context={"app": str(tmp_path / "app.html")}))))

    def at(conversation, app="findings", headers=window, **body):
        call = {"params": {"conversation": str(conversation), "app": app}, "headers": headers}
        answer = client.post("/api/v1/nano-app/data", json=body, **call) if body else client.get("/api/v1/nano-app/data", **call)
        return answer.json()["data"].get("saved") if answer.status_code == 200 else answer.status_code

    at(one.id, saved={"seen": 2})
    assert (at(one.id), at(two.id), at(one.id, "other")) == ({"seen": 2}, None, None), "each app, in each conversation"
    assert (at(one.id, headers=page), at(one.id, headers=page, saved=1), at(one.id)) == (403, 403, {"seen": 2})
    at("", headers=page, saved="mine")
    assert at("", headers=page) == "mine" and (tmp_path / "app.saved.json").is_file(), "its key names its own"
    assert [at(one.id, bad, saved=1) for bad in ("../x", "a/b", "")] == [422, 422, 404]
    assert [at(bad, saved=1) for bad in ("../../x", "33333333-3333-4333-8333-333333333333")] == [404, 404]
    monkeypatch.setattr(pages, "KEPT_AT_MOST", 10)
    assert (at(one.id, saved="x" * 20), at(one.id)) == (413, {"seen": 2})


# ── which app a page is ──────────────────────────────────────────────────


def _page(at, name="usage", **manifest):
    at.parent.mkdir(parents=True, exist_ok=True)
    at.write_text(f'<script type="application/json" id="nano-app">{json.dumps({"name": name, **manifest})}</script>')
    return at


@pytest.mark.asyncio
async def test_one_page_is_one_app_however_often_and_at_once_it_is_opened(tmp_path):
    page, before = _page(tmp_path / "a.html", title="Usage"), (tmp_path / "a.html").read_bytes()
    apps = {(await opened)[0].id for opened in asyncio.as_completed([app_at(page) for _ in range(20)])}
    [app] = await WebApp.get_all({"match": {"page": canonical_posix_path(page)}})
    assert (apps, app.title, app.asset_ref) == ({app.id}, "Usage", "")
    assert page.read_bytes() == before, "opening a page never writes to it"
    assert (await resolve_display_target(path=str(page)))["kind"] == "vfs", "the path still opens the page"
    assert (await resolve_display_target(typeid=str(app.typeid)))["path"] == app.page, "and so does the app's id"
    assert await prune_delivery_rows() == 0 and await WebApp.get_by_id(app.id), "it is not a row left from before"


@pytest.mark.asyncio
@pytest.mark.parametrize("said, kind", [
    ("application.web.conversation", CONVERSATION_KIND), (None, WEBAPP_KIND), ("workload.job", WEBAPP_KIND), ("No Kind!", WEBAPP_KIND), (7, WEBAPP_KIND),
])
async def test_what_a_page_is_for_is_what_its_manifest_says(tmp_path, said, kind):
    app, _ = await app_at(_page(tmp_path / "a.html", kind=said))
    assert (app.kind, app.is_nano) == (kind, True)
    assert (await app_at(_page(tmp_path / "a.html", kind="application.web.viewer")))[0].kind == VIEWER_KIND, "and follows it"


@pytest.mark.asyncio
async def test_a_page_in_an_apps_folder_is_that_app_and_the_innermost_one(tmp_path):
    before, _ = await app_at(_page(tmp_path / "desk" / "docs" / "help.html"))
    outer, inner = [await WebApp(name=n, asset_ref=str(tmp_path / at)).save() for n, at in (("desk", "desk"), ("form", "desk/form"))]
    assert (await app_at(tmp_path / "desk" / "docs" / "help.html"))[0].id == outer.id
    assert not await WebApp.get_by_id(before.id), "the row it had before the folder was an app is gone"
    assert (await app_at(_page(tmp_path / "desk" / "form" / "a.html", id=mint_uuid())))[0].id == inner.id
    assert (await app_at(_page(tmp_path / "desk-2" / "a.html")))[0].is_nano, "a folder whose name starts the same is another"


@pytest.mark.asyncio
async def test_a_page_somebody_opened_is_in_no_list_of_apps(tmp_path):
    everything = ScopeFilter(user=True, projects=())
    counted = get_db_driver().count_entities_by_type
    before = await counted("micro_app", everything)
    app, _ = await app_at(_page(tmp_path / "a.html"))
    assert apply_scope_filter([app], everything) == [] and await counted("micro_app", everything) == before


@pytest.mark.asyncio
async def test_a_row_goes_once_its_page_is_gone(tmp_path):
    (kept, _), (gone, _) = await app_at(_page(tmp_path / "kept.html")), await app_at(_page(tmp_path / "gone.html"))
    (tmp_path / "gone.html").unlink()
    assert await prune_delivery_rows() >= 1
    assert await WebApp.get_by_id(kept.id) and not await WebApp.get_by_id(gone.id)


@pytest.mark.asyncio
async def test_copies_that_say_one_id_are_one_app_and_it_follows_the_file(tmp_path):
    said = mint_uuid()
    copies = [_page(tmp_path / str(n) / "app.html", id=said) for n in range(3)]
    assert {(await app_at(copy))[0].id for copy in copies} == {said}
    assert (await WebApp.get_by_id(said)).page == canonical_posix_path(copies[0]), "the first copy is the one it names"
    copies[0].unlink()
    assert (await app_at(copies[1]))[0].page == canonical_posix_path(copies[1])


@pytest.mark.asyncio
@pytest.mark.parametrize("said", ["not-an-id", "01890a5d-ac96-774b-bcce-b302099a8057"])  # a word, a v7
async def test_an_id_that_is_no_entity_id_names_nothing(tmp_path, said):
    app, _ = await app_at(_page(tmp_path / "a.html", id=said))
    assert app.id != said and is_valid_entity_id(app.id)


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", [WebApp, Skill])
async def test_a_page_never_takes_over_something_else_by_saying_its_id(tmp_path, owner):
    (tmp_path / "site").mkdir()
    where = {"asset_ref": str(tmp_path / "site")} if owner is WebApp else {}
    owned = await owner(name="site", **where).save()
    app, _ = await app_at(_page(tmp_path / "a.html", id=str(owned.id)))
    assert app.id != owned.id and (await owner.get_by_id(owned.id)).name == "site"


@pytest.mark.asyncio
async def test_a_nano_app_has_nothing_to_set_up_start_or_fix(tmp_path, monkeypatch):
    ladder = AsyncMock()
    monkeypatch.setattr(coordinator, "_ladder", ladder)  # what ends in a repair agent
    app, _ = await app_at(_page(tmp_path / "a.html"))
    for reason in ("open", "cli", "fix"):
        assert (await coordinator.bring_up(app, reason=reason, wait=True)).failure is None
    ladder.assert_not_awaited()
