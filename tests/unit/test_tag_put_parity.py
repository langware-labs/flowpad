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
from tests.unit.agent._seed import seed_project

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
ONE = {"statements": [{"text": "One id."}]}


async def _create_stub_project(root: Path, doc: str | None = DOC) -> Project:
    if doc:
        (root / "docs").mkdir(parents=True)
        (root / "docs" / "machines.md").write_bytes(doc.encode())
    return await seed_project(root)


async def _seed_files(root: Path, files: dict[str, str]) -> Project:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(text.encode())
    return await seed_project(root)


@pytest.mark.parametrize(("tag", "kind", "block", "ok"), [
    ("parity.base", "statements", ONE, True),  # loses an exception
    ("--parity--.rules", "statements", {**ONE, "requirements": [{"text": "x"}]}, True),
    ("parity.base", "statements", {"statements": [{"id": "S1", "text": "x"}, {"text": " "}], "extra": 1}, False),
    ("parity.base", "statements", {**ONE, "depends_on": ["nobody.has.this"]}, False),
    ("parity.base", "test_debug", ONE, False),
    ("parity.base", "statements", {"statements": [{"text": "One id.", "basis": "stated"}]}, False),  # the owner's to say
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


@pytest.mark.parametrize("statements", [
    [{"text": "Reworded.", "basis": "stated"}],
    [{"text": "Another."}],  # removed
    [{"text": "A test names its rules.", "basis": "proposed"}],  # no longer stated
    None,  # the whole block dropped
])
async def test_a_stated_statement_is_refused_by_server_action_and_cli(tmp_path, statements):
    tag, rule = "--parity--.rules", "  - text: A test names its rules.\n"
    doc = DOC.replace(rule, f"{rule}    basis: stated\n")
    assert doc != DOC
    project = await _create_stub_project(tmp_path / "action", doc)
    (tmp_path / "command" / "docs").mkdir(parents=True)
    by_action, by_command = (tmp_path / side / "docs" / "machines.md" for side in ("action", "command"))
    by_command.write_bytes(doc.encode())
    target = ["--doc", str(by_command), "--tag", tag, "--root", str(by_command.parent)]
    at = {"project_id": project.id, "expected_revision": content_revision(doc.encode())}

    if statements is None:
        command = CliRunner().invoke(tag_app, ["drop", *target])
        answer = await Tag(name=tag).drop_action(TagDropSpec(**at))
    else:
        block = {"statements": statements}
        command = CliRunner().invoke(tag_app, ["put", *target, "--kind", "statements", "--json", json.dumps(block)])
        answer = await Tag(name=tag).put_action(TagPutSpec(**at, kind="statements", block=block))

    assert command.exit_code != 0 and answer.status_code == 400, command.output
    assert by_action.read_bytes() == by_command.read_bytes() == doc.encode()
    printed = command.output.replace(str(by_command.resolve()), str(by_action.resolve())).splitlines()
    assert "A test names its rules." in printed[0]
    assert printed == [*answer.data["problems"], f"REFUSED: nothing {'removed' if statements is None else 'written'}"]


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
    second = (await put({"statements": [*ONE["statements"], {"text": "Two."}]}, first.revision)).data
    written = Path(second.path).read_bytes()
    for stale in (first.revision, None):
        refused = await put(ONE, stale)
        assert refused.status_code == 409 and refused.data["current_revision"] == second.revision
    assert Path(second.path).read_bytes() == written
    read = (await tag.statements_action(project.id)).data
    assert (read.kind, read.path, read.revision) == ("statements", second.path, second.revision)
    assert [s.text for s in read.block.statements] == ["One id.", "Two."]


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


BLOCK = "```statements\ntag: p.x\nstatements:\n  - text: a.\n```\n"
BAD_DATE = "```test_debug\ntag: o.y\nproven: 2026-99-99\nstatements:\n  - text: a.\n```\n"


@pytest.mark.parametrize(("files", "expected"), [
    ({"docs/k.md": f"---\ntags: [p.x]\n---\n{BLOCK}\n<!-- flowpad:capsule identity\nid: a\n"}, "docs/k.md"),  # unclosed capsule
    ({"docs/k.md": f"---\ntags: [p.x]\ndate: 2026-01-01\n---\n{BLOCK}"}, "docs/k.md"),  # indexing rewrites the date
    ({"design.md": "---\ntag: design\n---\n# D\n"}, "p.x.md"),  # ``docs`` would hide design.md
    ({"docs/p.x.md": "# Not listing the tag\n"}, "docs/p.x.md"),
    ({"docs/aaa.md": "---\ntags: [p.x]\n---\n", "docs/own.md": "---\ntag: p.x\n---\n"}, "docs/own.md"),
    ({"docs/other.md": BAD_DATE}, "docs/p.x.md"),
])
async def test_what_was_read_can_be_put_and_put_again(tmp_path, files, expected):
    tag, project = Tag(name="p.x"), await _seed_files(tmp_path, files)
    block = {**ONE, "depends_on": ["design"]} if "design.md" in files else ONE
    revision = (await tag.statements_action(project.id)).data.revision
    for text in ("One.", "Two."):
        body = TagPutSpec(project_id=project.id, block={**block, "statements": [{"text": text}]}, expected_revision=revision)
        answer = await tag.put_action(body)
        assert answer.status == "SUCCESS", answer.message
        assert Path(answer.data.path) == (tmp_path / expected).resolve()
        revision = answer.data.revision
        assert revision == content_revision((tmp_path / expected).read_bytes())


@pytest.mark.parametrize("doc", [
    BLOCK.replace("statements:", "statments:"),  # the tag's own block is not valid
    "---\nid: x\nid: y\n---\n# Two ids\n",
    "---\ntitle: unclosed\n# T\n",
])
async def test_a_doc_that_cannot_take_the_block_is_a_refusal_naming_it(tmp_path, doc):
    tag, project = Tag(name="p.x"), await _seed_files(tmp_path, {"docs/p.x.md" if "tag:" not in doc else "docs/k.md": doc})
    read = (await tag.statements_action(project.id)).data
    answer = await tag.put_action(TagPutSpec(project_id=project.id, block=ONE, expected_revision=read.revision))
    assert answer.status_code == 400 and Path(read.path).name in answer.data["problems"][0]
    assert [p.read_bytes() for p in (tmp_path / "docs").glob("*.md")] == [doc.encode()]


def test_the_dispatcher_can_build_the_typed_body():
    """It reads the annotation as it is: a string one (``from __future__ import annotations``) gets no body."""
    assert Tag.put_action.__annotations__["body"] is TagPutSpec
    assert Tag.drop_action.__annotations__["body"] is TagDropSpec
