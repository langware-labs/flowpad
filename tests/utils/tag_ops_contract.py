"""Runs ``tests/fixtures/tag_ops_contract.json`` against one door to the tag interface. The TS twin is in
``ui/tests/api/tag_operations.test.ts``."""

from __future__ import annotations

import json
from pathlib import Path

from flow_sdk.api.api_types.identifier import mint_uuid

SCENARIOS = json.loads((Path(__file__).parents[1] / "fixtures" / "tag_ops_contract.json").read_text())["scenarios"]


def _in_run(value, root: str):
    return json.loads(json.dumps(value).replace("$", root))


async def run_scenario(scenario: dict, call) -> None:
    """``call(name, with, items) -> answer`` is the door; it raises ``ValueError`` with the sentence a person sees."""
    from flow_sdk.builtin.flow_message import FlowMessage
    from flow_sdk.builtin.task import Task

    root = f"t{mint_uuid()[:8]}"
    said = _in_run(scenario, root)
    items = {}
    for tag in said.get("start", {}).get("tags", []):
        await call("define", tag, items)
    for name, tags in said.get("start", {}).get("items", {}).items():
        items[name] = await (FlowMessage(text=name) if name == "message" else Task(title=f"{root} {name}")).save()
        await items[name].set_tags(tags)
    for step in said["calls"]:
        try:
            answer = await call(step["call"], step["with"], items)
        except ValueError as exc:
            assert step.get("error") and step["error"] in str(exc), f"{step}: {exc}"
            continue
        assert "error" not in step, f"{step} was not refused: {answer}"
        expected = step["answer"]
        if isinstance(expected, dict):
            answer = {key: answer[key] for key in expected}
        assert answer == expected, step
    for name, tags in said.get("items", {}).items():
        assert (await type(items[name]).get_by_id(items[name].id)).tags == tags, name
    tree = {tag["name"]: tag for tag in (await call("tree", {}, items))["tags"]}
    for name, expected in said.get("tree", {}).items():
        if expected is None:
            assert name not in tree
        else:
            assert {key: tree[name][key] for key in expected} == expected, name
