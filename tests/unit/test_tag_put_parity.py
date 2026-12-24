"""`flow tag put|drop` and the `tag` entity's `put` and `drop` actions are the same write: each case runs through
both, on two identical projects, and the doc's bytes, the problems and the removed exceptions must be equal."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.assets.document import content_revision
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.tag import Tag
from flow_sdk.cli.commands.tag_cmd import tag_app
from flow_sdk.schema.data_spec.lw_spec import TagDropSpec, TagPutSpec
from flow_sdk.tags.bindings import all_doc_bindings

DOC = f"""---
id: {mint_uuid()}
tags: [parity.base, --parity--.rules]
---
# Machines

```statements
tag: parity.base
statements:
  - text: A machine has one id.
    exceptions:
      - text: A test machine may have two.
```

```statements
tag: --parity--.rules
depends_on: [parity.base]
statements:
  - text: A test names its rules.
```
"""
ONE = {"statements": [{"text": "One id.", "basis": "stated"}]}


async def _create_stub_project(root: Path, doc: str | None = DOC) -> Project:
    root.mkdir()
    if doc:
        (root / "docs").mkdir()
        (root / "docs" / "machines.md").write_bytes(doc.encode())
    return await Project(id=mint_uuid(), name=f"parity-{mint_uuid()}", fs_storage_mount_path=str(root)).save()


@pytest.mark.parametrize(("tag", "kind", "block", "ok"), [
    ("parity.base", "statements", ONE, True),  # loses an exception
    ("--parity--.rules", "statements", {**ONE, "requirements": [{"text": "x"}]}, True),
    ("parity.base", "statements", {"statements": [{"id": "S1", "text": "x"}, {"text": " "}], "extra": 1}, False),
    ("parity.base", "statements", {**ONE, "depends_on": ["nobody.has.this"]}, False),
    ("parity.base", "test_debug", ONE, False),
])
async def test_tag_put_parity_server_action_and_cli(tmp_path, tag, kind, block, ok):
    project = await _create_stub_project(tmp_path / "action")
    (tmp_path / "command" / "docs").mkdir(parents=True)
    by_action, by_command = (tmp_path / side / "docs" / "machines.md" for side in ("action", "command"))
    by_command.write_bytes(DOC.encode())

    command = CliRunner().invoke(tag_app, ["put", "--doc", str(by_command), "--kind", kind, "--tag", tag,
                                           "--json", json.dumps(block), "--root", str(by_command.parent)])
    body = TagPutSpec(project_id=project.id, kind=kind, block=block, expected_revision=content_revision(DOC.encode()))
    answer = await Tag(name=tag).put_action(body)

    assert (command.exit_code == 0) == (answer.status == "SUCCESS") == ok, command.output
    assert by_action.read_bytes() == by_command.read_bytes()
    printed = command.output.replace(str(by_command.resolve()), str(by_action.resolve())).splitlines()
    if ok:
        assert [line.split('": ', 1)[1] for line in printed[1:]] == [
            json.dumps(e.model_dump(exclude_defaults=True)) for e in answer.data.removed_exceptions]
    else:
        assert printed == [*answer.data["problems"], "REFUSED: nothing written"]


@pytest.mark.parametrize(("tag", "ok"), [("--parity--.rules", True), ("parity.base", False)])  # base is depended on
async def test_tag_drop_parity_server_action_and_cli(tmp_path, tag, ok):
    project = await _create_stub_project(tmp_path / "action")
    (tmp_path / "command" / "docs").mkdir(parents=True)
    by_action, by_command = (tmp_path / side / "docs" / "machines.md" for side in ("action", "command"))
    by_command.write_bytes(DOC.encode())

    command = CliRunner().invoke(tag_app, ["drop", "--doc", str(by_command), "--tag", tag, "--root", str(by_command.parent)])
    stale = await Tag(name=tag).drop_action(TagDropSpec(project_id=project.id, expected_revision="sha256:old"))
    assert stale.status_code == 409 and by_action.read_bytes() == DOC.encode()
    revision = (await Tag(name=tag).statements_action(project.id)).data.revision
    answer = await Tag(name=tag).drop_action(TagDropSpec(project_id=project.id, expected_revision=revision))

    assert (command.exit_code == 0) == (answer.status == "SUCCESS") == ok, command.output
    assert by_action.read_bytes() == by_command.read_bytes()
    if not ok:
        printed = command.output.replace(str(by_command.resolve()), str(by_action.resolve())).splitlines()
        assert printed == [*answer.data["problems"], "REFUSED: nothing removed"]


async def test_the_first_put_creates_the_doc_and_a_stale_one_is_refused(tmp_path):
    project = await _create_stub_project(tmp_path / "new", doc=None)
    tag = Tag(name="--parity_new--.rules")

    async def put(block, revision=None):
        return await tag.put_action(TagPutSpec(project_id=project.id, block=block, expected_revision=revision))

    assert (await put({"statements": []})).status_code == 400
    assert not (tmp_path / "new" / "docs").exists()
    assert set((await tag.statements_action(project.id)).data.model_dump().values()) == {None}
    first = (await put(ONE)).data
    assert [Path(d["asset_ref"]) for d in await all_doc_bindings(tag.name)] == [Path(first.path)]
    second = (await put({"statements": [{"text": "Two."}]}, first.revision)).data
    written = Path(second.path).read_bytes()
    for stale in (first.revision, None):
        refused = await put(ONE, stale)
        assert refused.status_code == 409 and refused.data["current_revision"] == second.revision
    assert Path(second.path).read_bytes() == written
    read = (await tag.statements_action(project.id)).data
    assert (read.kind, read.path, read.revision) == ("statements", second.path, second.revision)
    assert [s.text for s in read.block.statements] == ["Two."]


async def test_a_new_doc_does_not_hide_blocks_kept_outside_docs(tmp_path):
    project = await _create_stub_project(tmp_path / "flat", doc=None)
    (tmp_path / "flat" / "design.md").write_bytes(DOC.encode())
    body = TagPutSpec(project_id=project.id, block={**ONE, "depends_on": ["parity.base"]})
    first = await Tag(name="parity.flat").put_action(body)
    again = await Tag(name="parity.flat").put_action(body.model_copy(update={"expected_revision": first.data.revision}))
    assert again.status == "SUCCESS", again.message


async def test_a_write_during_indexing_is_not_in_the_answered_revision(tmp_path, monkeypatch):
    from flow_sdk.fs_store import reindex

    project = await _create_stub_project(tmp_path / "raced")
    tag, indexing = Tag(name="parity.base"), reindex.reindex_paths

    async def raced(paths):
        doc = Path(paths[0])
        doc.write_bytes(doc.read_bytes() + b"\nSomeone else's line.\n")
        return await indexing(paths)

    monkeypatch.setattr(reindex, "reindex_paths", raced)
    body = TagPutSpec(project_id=project.id, block=ONE, expected_revision=content_revision(DOC.encode()))
    first = await tag.put_action(body)
    assert (await tag.put_action(body.model_copy(update={"expected_revision": first.data.revision}))).status_code == 409


def test_the_dispatcher_can_build_the_typed_body():
    """It reads the annotation as it is: a string one (``from __future__ import annotations``) gets no body."""
    assert Tag.put_action.__annotations__["body"] is TagPutSpec
    assert Tag.drop_action.__annotations__["body"] is TagDropSpec
