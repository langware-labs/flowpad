"""The `tag` entity's statement actions over HTTP: what they add to `flow tag put|drop`.

The write itself is held to the command by `tests/unit/test_tag_statements_parity.py`."""

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.tag import Tag

pytestmark = pytest.mark.asyncio

FIRST = {"statements": [{"text": "A test names its rules.", "basis": "stated"}]}


@pytest.fixture()
async def project(tmp_path, client):
    project = await Project(id=mint_uuid(), name=f"statements-{mint_uuid()}", fs_storage_mount_path=str(tmp_path)).save()
    yield project
    await project.delete()


async def _tag(client, name):
    tag = await Tag(name=name, title="Rules: of a test").save()

    async def call(method, action, **fields):
        url = f"/api/v1/graph/tag/{tag.id}/{action}"
        return await (client.get(url, params=fields) if method == "get" else client.post(url, json=fields))

    return call


@pytest.mark.parametrize("name", ["qa.first", "--qa_one_test--.rules.first"])
async def test_the_first_statement_creates_the_doc_and_the_context_lists_it(client, project, tmp_path, name):
    call = await _tag(client, name)
    empty = (await call("get", "statements", project_id=project.id)).json()["data"]
    assert (empty["block"], empty["path"], empty["revision"]) == (None, None, None)

    written = await call("post", "put-statements", project_id=project.id, block=FIRST, expected_revision=None)
    assert written.status_code == 200, written.text
    data = written.json()["data"]
    doc = tmp_path / "docs" / f"{name}.md"
    assert [s["text"] for s in data["block"]["statements"]] == ["A test names its rules."]
    context = (await client.post("/api/v1/tags/context", json={"name": name, "parts": ["docs"]})).json()["data"]
    assert [f"markdown-{d['id']}" for d in context["docs"]] == [data["typeid"]]
    assert context["docs"][0]["title"] == "Rules: of a test"

    # The answered revision is the one the next write needs, and what was read can be sent back.
    again = await call("post", "put-statements", project_id=project.id, block=data["block"], expected_revision=data["revision"])
    assert again.status_code == 200, again.text
    dropped = await call("post", "drop-statements", project_id=project.id, expected_revision=again.json()["data"]["revision"])
    assert dropped.status_code == 200, dropped.text
    assert dropped.json()["data"]["block"] is None and "```" not in doc.read_text(encoding="utf-8")


async def test_a_refused_write_writes_nothing(client, project, tmp_path):
    call = await _tag(client, "qa.refused")
    bad = {"statements": [{"id": "S1", "text": "x"}]}
    refused = await call("post", "put-statements", project_id=project.id, block=bad)
    assert refused.status_code == 400 and refused.json()["data"]["code"] == "statements_refused"
    assert "a statement has no id" in refused.json()["data"]["problems"][0]["message"]
    assert not (tmp_path / "docs").exists()

    old = (await call("post", "put-statements", project_id=project.id, block=FIRST)).json()["data"]["revision"]
    doc = tmp_path / "docs" / "qa.refused.md"
    doc.write_bytes(doc.read_bytes() + b"\nSomeone else's line.\n")
    now = doc.read_bytes()
    current = (await call("get", "statements", project_id=project.id)).json()["data"]["revision"]
    for revision in (old, None):  # an older version, and "there was no doc"
        for action, fields in (("put-statements", {"block": FIRST}), ("drop-statements", {})):
            stale = await call("post", action, project_id=project.id, expected_revision=revision, **fields)
            assert stale.status_code == 409, stale.text
            assert stale.json()["data"] == {"code": "stale_document", "current_revision": current}
    assert doc.read_bytes() == now


async def test_a_new_doc_does_not_take_over_one_with_its_name(client, project, tmp_path):
    call = await _tag(client, "qa.taken")
    other = tmp_path / "docs" / "qa.taken.md"
    other.parent.mkdir()
    other.write_text("# Something else\n", encoding="utf-8")
    written = await call("post", "put-statements", project_id=project.id, block=FIRST)
    assert written.status_code == 200, written.text
    assert (tmp_path / "docs" / "qa.taken-2.md").is_file() and other.read_text(encoding="utf-8") == "# Something else\n"
