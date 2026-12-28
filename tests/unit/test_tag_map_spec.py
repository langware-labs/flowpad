"""A tag map: the tags that cover a subject, as ``langit map`` proposes them."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from flow_sdk.fs_store.schema_registry import SchemaRegistry
from flow_sdk.schema.data_spec._kinds import register_builtin_kinds
from flow_sdk.schema.data_spec.tag_map_spec import TagMapSpec


def test_the_kind_is_registered():
    register_builtin_kinds()
    assert SchemaRegistry.kind_for(TagMapSpec) == "tags.map"


@pytest.mark.parametrize(("tags", "says"), [
    ([{"name": "Debt Tests"}], "tag"),
    ([{"name": "--acme--.debt"}], "as its own project writes it"),
    ([{"name": "debt"}, {"name": "debt"}], "in the map twice"),
    ([{"name": "debt", "items": ["markdown-1", "markdown-1"]}], "the same thing twice"),
    ([{"name": "debt", "color": "red"}], "should match pattern"),
    ([{"name": "debt", "status": "stated"}], "status"),
])
def test_what_a_map_cannot_hold(tags, says):
    """The last one is the rule that matters: a map never says what a tag's status is, a person does."""
    with pytest.raises(ValidationError, match=says):
        TagMapSpec(subject="What is left", tags=tags)


def test_what_a_person_did_in_an_open_map_stops_nothing(tmp_path, monkeypatch):
    """A tag they added has no description and no document. In a new map that is the agent's mistake; in the open one it is
    a note, and the tag stays."""
    script = Path(__file__).parents[2] / "flow_sdk/system_projects/flowpad_assistant/.claude/skills/langit/scripts/tag_map_ctl.py"
    spec = importlib.util.spec_from_file_location("tag_map_ctl", script)
    ctl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ctl)
    doc = "11111111-1111-4111-8111-111111111111"
    server = {
        f"/graph/markdown/{doc}": {"type": "markdown", "id": doc, "project_id": "p"},
        "/graph/tag/tree?project=p": {"tags": [{"name": "debt", "was": [], "color": "#111111", "status": "stated"}]},
        "/graph/agentic_process/s": {"id": "s", "project_id": "p", "assets_folder": {"path": str(tmp_path / "assets")}},
    }
    shown = []
    monkeypatch.setattr("flow_sdk.cli.commands._common.current_process_id", lambda: "s")
    monkeypatch.setattr(ctl, "_call", lambda method, path, body=None: shown.append(body) if method == "POST" else server[path])

    made = tmp_path / "leftovers.json"
    tags = [{"name": "debt", "items": [f"markdown-{doc}"]}, {"name": "debt.test", "title": "T", "description": "D", "items": [f"markdown-{doc}"]}]
    made.write_text(json.dumps({"subject": "What is left", "tags": tags}), encoding="utf-8")
    report = ctl.cmd_show(SimpleNamespace(file=str(made)))
    opened = Path(report["map"])
    assert (report["problems"], report["new"], shown) == ([], 1, [{"path": str(opened)}])

    said = json.loads(opened.read_text(encoding="utf-8"))
    assert [tag["items"] for tag in said["tags"]] == [[], [f"markdown-{doc}"]]   # a tag there is: read live
    said["tags"].append({"name": "debt.mine", "color": None, "items": []})
    for file in (made, opened):
        file.write_text(json.dumps(said), encoding="utf-8")
    assert len(ctl.cmd_check(SimpleNamespace(file=str(made)))["problems"]) == 2
    report = ctl.cmd_show(SimpleNamespace(file=str(opened)))
    assert (report["problems"], len(report["notes"])) == ([], 2)
    assert json.loads(opened.read_text(encoding="utf-8"))["tags"][-1]["name"] == "debt.mine"
