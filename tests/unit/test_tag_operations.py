"""The tag interface in Python: the shared contract, and what only shows between projects, files and people."""

import os
import subprocess
from pathlib import Path

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.assets.project_manifest import ensure_namespace, read_manifest
from flow_sdk.builtin.claude_memory_entities import Markdown
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.tag import Tag
from flow_sdk.builtin.task import Task
from flow_sdk.fs_store.reindex import reindex_paths
from flow_sdk.request_context.calling_process import called_by
from flow_sdk.tags.graph import build_tag_graph
from tests.utils.tag_ops_contract import SCENARIOS, run_scenario

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _storage(tmp_path, monkeypatch):
    from flow_sdk.config import default_service_config
    from flow_sdk.request_context import methods
    from flow_sdk.storage.local_fs_driver import LocalStorageDriver

    monkeypatch.setattr(default_service_config, "development", True)
    methods.set_default_test_storage_fallback(LocalStorageDriver(str(tmp_path / "blobs")))
    yield
    methods.set_default_test_storage_fallback(None)


async def _python(name, said, items):
    if name == "replace":
        return (await items[said["item"]].replace_tag(said["old"], said["new"])).tags
    if name == "edit":
        fields = dict(said)
        answer = await (await Tag.define(fields.pop("name"))).edit(**fields)
    elif name == "rename":
        answer = await Tag.rename(said["name"], said["new"])
    else:
        answer = await getattr(Tag, name)(**said)
    return answer.model_dump(mode="json") if answer is not None else None


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[s["name"] for s in SCENARIOS])
async def test_contract(scenario):
    await run_scenario(scenario, _python)


# ── two projects, with files ────────────────────────────────────────────────


@pytest.fixture
def root():
    return f"t{mint_uuid()[:8]}"


async def _project(folder: Path, files: dict[str, str]) -> Project:
    folder.mkdir()
    project = Project(name=f"p-{mint_uuid()[:8]}", fs_storage_mount_path=str(folder))
    await project.save()
    ensure_namespace(folder, f"ns{mint_uuid()[:8]}")
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    await reindex_paths([str(folder / name) for name in files if name.endswith(".md")])
    return project


def _doc(name: str) -> str:
    return (f"---\ntitle: Plan\ntags: [{name}, other]\n---\n# Plan\n\nWe use [[{name}]] and `{name}`.\n\n"
            f"```statements\ntag: {name}.deep\nstatements:\n  - text: Money comes back.\n    basis: stated\n```\n")


NOTE = "# flowpad:capsule tag\n# version: 1\n# data:\n#   tags:\n#     {name}: the {name} part\n# flowpad:endcapsule tag\nx = 1\n"


def _ns(project) -> str:
    return read_manifest(Path(project.fs_storage_mount_path)).ns


async def test_a_rename_stays_in_its_project(tmp_path, root):
    name, new = f"{root}.assets", f"{root}.things"
    one = await _project(tmp_path / "one", {"docs/plan.md": _doc(name)})
    marked = f"--{_ns(one)}--.{name}"
    two = await _project(tmp_path / "two", {"docs/plan.md": _doc(name), "docs/refers.md": _doc(marked)})
    task = await Task(title=f"{root} one", project_id=one.id).save()
    await task.set_tags([name])
    message = await FlowMessage(text="mine").save()
    await message.set_tags([name])
    await one.set_tags([name])

    assert (await Tag.usage(name, project=one)).places == {"markdown": 2, "project": 1, "task": 1}
    theirs = (tmp_path / "two/docs/plan.md").read_text()
    done = await Tag.rename(name, new, project=one)

    assert (done.name, done.changed, done.failed) == (new, 4, [])
    assert (tmp_path / "two/docs/plan.md").read_text() == theirs, "the same bare name there is another tag"
    changed = (tmp_path / "one/docs/plan.md").read_text()
    assert f"- {new}\n- other" in changed and f"[[{new}]]" in changed and f"tag: {new}.deep" in changed
    assert f"`{name}`" in changed, "code is not a mention"
    assert f"--{_ns(one)}--.{new}" in (tmp_path / "two/docs/refers.md").read_text(), "a reference follows"
    assert (await Task.get_by_id(task.id)).tags == (await Project.get_by_id(one.id)).tags == [new]
    assert (await (await Project.get_by_id(one.id)).add_tag(name)).tags == [new], "the old name is the new one now"
    assert (await FlowMessage.get_by_id(message.id)).tags == [name], "a message is the person's own"
    assert [row.tags for row in await Markdown.get_all() if str(row.project_id) == str(one.id)] == [[new, "other"]]
    assert name in {tag.name for tag in (await Tag.tree(project=two)).tags}


async def test_the_same_project_tag_from_a_shared_definition_becomes_its_own(tmp_path, root):
    name, new = f"{root}.a", f"{root}.b"
    await Tag.define(name, title="Shared", color="#123456")
    one = await _project(tmp_path / "one", {"plan.md": _doc(name)})
    two = await _project(tmp_path / "two", {"plan.md": _doc(name)})

    await Tag.rename(name, new, project=one)

    tree = {tag.name: tag for tag in (await Tag.tree(project=one)).tags}
    assert (tree[new].title, tree[new].color) == ("Shared", "#123456")
    assert {tag.name: tag.title for tag in (await Tag.tree(project=two)).tags}[name] == "Shared"
    [shown] = [node for node in (await build_tag_graph(root=new, tree_only=True))["nodes"] if node["id"] == new]
    assert shown["properties"]["full"] == f"--{_ns(one)}--.{new}", "what an edit in the tag browser changes"


async def test_notes_in_code_follow_and_a_failed_file_is_finished_by_a_second_run(tmp_path, root):
    name, new = f"{root}.old", f"{root}.new"
    project = await _project(tmp_path / "one", {
        "plan.md": _doc(name), "a.py": NOTE.format(name=name.upper()), "not-ours.py": NOTE.format(name=name),
        ".flowignore": "not-ours.py\n"})
    subprocess.run(["git", "init", "-q"], cwd=tmp_path / "one", check=True)
    locked = tmp_path / "one" / "sub"
    locked.mkdir()
    (locked / "b.py").write_text(NOTE.format(name=name))
    os.chmod(locked, 0o500)
    try:
        first = await Tag.rename(name, new, project=project)
    finally:
        os.chmod(locked, 0o700)
    assert [Path(failure.path).name for failure in first.failed] == ["b.py"]
    assert name in (locked / "b.py").read_text() and new in (tmp_path / "one/a.py").read_text()
    assert new not in (tmp_path / "one/not-ours.py").read_text(), "an ignored file is left alone"

    second = await Tag.rename(name, new, project=project)

    assert (second.changed, second.failed) == (1, [])
    assert (locked / "b.py").read_text() == NOTE.format(name=name).replace(f"{name}:", f"{new}:"), "its text stays"


async def test_a_tag_its_file_refused_can_be_added_again(tmp_path, root):
    folder = tmp_path / "p"
    await _project(folder, {"docs/a.md": f"---\ntags:\n- {root}.old\n---\n# A\n"})
    doc = await Markdown.get_one({"asset_ref": str(folder / "docs/a.md")})
    (folder / "docs").chmod(0o555)
    try:
        with pytest.raises(OSError):
            await doc.add_tag(f"{root}.new")
    finally:
        (folder / "docs").chmod(0o755)
    doc = await Markdown.get_by_id(doc.id)
    assert doc.tags == [f"{root}.old"]

    await doc.add_tag(f"{root}.new", f"{root}.old", f"{root}.more")
    assert doc.tags == [f"{root}.old", f"{root}.new", f"{root}.more"]
    assert f"{root}.more" in (folder / "docs/a.md").read_text(encoding="utf-8")
    await doc.remove_tag(f"{root}.old", f"{root}.more", f"{root}.never")
    assert doc.tags == [f"{root}.new"]


async def test_a_loosely_written_tag_is_renamed_too(tmp_path, root):
    project = await _project(tmp_path / "one", {"plan.md": f"---\ntags: [{root} Notes]\n---\n"})
    (tmp_path / "one/plan.md").write_text(f"---\ntags: [{root} Notes]\n---\n")

    assert (await Tag.rename(f"{root}-notes", f"{root}-minutes", project=project)).changed == 1
    assert f"{root}-minutes" in (tmp_path / "one/plan.md").read_text()


async def test_a_mention_that_leads_to_a_page_is_not_the_tag(tmp_path, root):
    project = await _project(tmp_path / "one", {
        f"{root}.md": "The page.\n",
        "plan.md": f"---\ntags: [{root}]\n---\nSee [[{root}]].\n"})

    await Tag.rename(root, f"{root}-new", project=project)

    header, body = (tmp_path / "one/plan.md").read_text().rsplit("---\n", 1)
    assert f"{root}-new" in header and body == f"See [[{root}]].\n"


# ── who says so ─────────────────────────────────────────────────────────────


async def test_an_agent_proposes_and_a_person_states(root):
    with called_by("agentic_process-x"):
        tag = await Tag.define(f"{root}.x")
        assert tag.status == "proposed"
        with pytest.raises(ValueError, match="Only a person"):
            await tag.edit(status="stated")
        with pytest.raises(ValueError, match="Only a person"):
            await Tag(name=f"{root}.y", status="stated").save()
    assert (await tag.edit(status="stated")).status == "stated"
    with called_by("agentic_process-x"):
        assert (await tag.edit(title="X")).status == "stated", "an agent may still say what the tag means"
