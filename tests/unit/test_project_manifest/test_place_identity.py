"""Publishing an app, whose id is the place of its folder: another machine has it under another id."""

import json
from pathlib import Path

import pytest

import flow_sdk.models.entities  # noqa: F401 — full registry
from flow_sdk.assets.project_manifest import manifest_path, read_manifest
from flow_sdk.builtin.faas.micro_app import WebApp
from flow_sdk.builtin.flow_message_bundle import _reindex_root
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.project_manifest import install_published, published_view, set_published
from flow_sdk.fs_store.record_types import RecordType
from tests.unit._project_names import unique_project_name


async def _project(root: Path) -> Project:
    root.mkdir()
    project = Project(name=unique_project_name(root.name), fs_storage_mount_path=str(root))
    await project.save(notify=False)
    return project


async def _indexed(project: Project) -> None:
    await _reindex_root(Path(project.fs_storage_mount_path), RecordType.REAL_PROJECT_CWD, project_id=str(project.id))


async def test_a_published_app_is_the_same_app_in_a_clone_and_installs_into_another_project(tmp_path, tmp_records_root):
    maker = await _project(tmp_path / "maker")
    app = tmp_path / "maker/agentic-assets/webapp/board"
    app.mkdir(parents=True)
    (app / "webapp.json").write_text(json.dumps({"name": "board", "title": "Board"}))
    (app / "index.html").write_text("<p>board</p>")
    await _indexed(maker)
    [made] = await WebApp.get_all({"project_id": str(maker.id)})
    await set_published(made, published=True, project_id=str(maker.id))
    [published] = read_manifest(tmp_path / "maker").entries

    clone = await _project(tmp_path / "clone")
    for path in (app / "webapp.json", app / "index.html", manifest_path(tmp_path / "maker")):
        copy = tmp_path / "clone" / path.relative_to(tmp_path / "maker")
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(path.read_bytes())
        await _indexed(clone)
    [cloned] = await WebApp.get_all({"project_id": str(clone.id)})
    view = await published_view(clone)
    assert cloned.id != made.id and cloned.published
    assert [(r["typeid"], r["indexed"]) for r in view["rows"]] == [(published.typeid, True)]
    assert view["unpublished"] == [], "the clone's own copy is offered for publishing again"

    other = await _project(tmp_path / "other")
    row = {**published.model_dump(mode="json"), "source_project_id": str(maker.id)}
    done = await install_published(other, row)
    [installed] = await WebApp.get_all({"project_id": str(other.id)})
    assert done["id"] == str(installed.id) not in (made.id, cloned.id)
    assert (tmp_path / "other/agentic-assets/webapp/board/index.html").read_text() == "<p>board</p>"
    assert app.exists() and (await WebApp.get_one({"id": made.id})).asset_ref == made.asset_ref
