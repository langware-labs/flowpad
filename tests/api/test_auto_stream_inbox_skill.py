"""The auto-stream-inbox skill's helper against the real router and database: tag, check, create — on, and not run here."""

import asyncio
import importlib.util
import json
from argparse import Namespace
from pathlib import Path

import pytest
import pytest_asyncio

import flow_sdk
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.trigger import Trigger
from flow_sdk.server.builtin_triggers import set_service_triggers

pytestmark = pytest.mark.asyncio

CTL = Path(flow_sdk.__file__).parent / "system_projects/flowpad_assistant/.claude/skills/auto-stream-inbox/scripts/auto_stream_inbox_ctl.py"
SETTINGS = "/api/v1/graph/flow_message/classification-settings"
TAG = "stream_inbox.autotest.review"


@pytest_asyncio.fixture
async def ctl(client, monkeypatch):
    """The helper's verbs, its HTTP calls carried by the in-process client."""
    spec = importlib.util.spec_from_file_location("auto_stream_inbox_ctl", CTL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    loop = asyncio.get_running_loop()

    async def request(method, path, body):
        resp = await client.request(method, f"/api/v1{path}", json=body)
        envelope = resp.json()
        if resp.status_code >= 400 or str(envelope.get("status")).lower() == "fail":
            raise RuntimeError(f"HTTP {resp.status_code}: {envelope.get('message')}")
        return envelope.get("data")

    monkeypatch.setattr(module, "_call", lambda method, path, body=None: asyncio.run_coroutine_threadsafe(
        request(method, path, body), loop).result())
    return lambda verb, **args: asyncio.to_thread(module.VERBS[verb][0], Namespace(**args))


async def test_tag_check_create_leaves_it_on_and_does_not_run_on_the_example(client, ctl, tmp_path):
    await set_service_triggers()   # the classifier's own rule, whose switch the settings move
    original = (await client.get(SETTINGS)).json()["data"]
    message = await FlowMessage(text="Please review hub PR #1349").save()
    file = tmp_path / "rule.json"
    rule = {"name": "PR reviews → mark read", "message_tags": [TAG], "then": {"steps": [{"id": "read", "ref": "mark-message-read"}]}}
    file.write_text(json.dumps(rule), encoding="utf-8")
    ref = f"flow_message/{message.id}"
    try:
        await client.post(SETTINGS, json={"enabled": True})
        await ctl("define", tag=TAG, meaning="Asks to review a pull request")
        refused = await ctl("check", file=str(file), message=ref)
        assert not refused["works"] and "carries none of its tags" in refused["problems"][0]

        assert TAG in (await ctl("tag", message=ref, tag=TAG, instead=None))["tags"]
        assert await ctl("check", file=str(file), message=ref) == {"works": True, "problems": [], "sure": None}

        created = await ctl("create", file=str(file), message=ref)
        row = await Trigger.get_by_id(created["id"])
        assert row.enabled and row.message_tags == [TAG]
        assert created["id"] in [a["id"] for a in (await ctl("ground", message=ref))["automations"]]
        stored = await FlowMessage.get_by_id(message.id)
        assert created["id"] not in [entry.trigger_id for entry in stored.message_processing.queue]

        # With the classifier off a tag never reaches a new message, so a rule on tags alone is refused.
        await client.post(SETTINGS, json={"enabled": False})
        off = await ctl("check", file=str(file), message=ref)
        assert not off["works"] and "classifier is off" in off["problems"][0]

        # An agent is given by its name and saved by its id; an unknown one is refused.
        agent = (await client.post("/api/v1/graph/agent", json={"name": "auto-stream-inbox-runner"})).json()["data"]
        step = {"run_agent": {"agent": "auto-stream-inbox-runner", "prompt": "Summarize it."}}
        await client.post(SETTINGS, json={"enabled": True})
        file.write_text(json.dumps({**rule, "then": step}), encoding="utf-8")
        assert (await ctl("check", file=str(file), message=ref))["works"]
        by_name = await ctl("create", file=str(file), message=ref)
        assert agent["id"] in json.dumps((await Trigger.get_by_id(by_name["id"])).model_dump(mode="json")["then"])
        step["run_agent"]["agent"] = "no-such-agent"
        file.write_text(json.dumps({**rule, "then": step}), encoding="utf-8")
        with pytest.raises(ValueError, match="no agent is named"):
            await ctl("check", file=str(file), message=ref)

        # An update goes through the same row, not a second one.
        file.write_text(json.dumps({**rule, "name": "Renamed"}), encoding="utf-8")
        await client.post(SETTINGS, json={"enabled": True})
        await ctl("update", id=f"trigger-{created['id']}", file=str(file), message=ref)
        assert (await Trigger.get_by_id(created["id"])).name == "Renamed"
    finally:
        await client.post(SETTINGS, json=original and {k: original[k] for k in ("enabled", "include_flow_tags", "root")})


async def test_a_misspelled_field_is_refused(ctl, tmp_path):
    file = tmp_path / "rule.json"
    file.write_text(json.dumps({"name": "x", "tags": ["a"], "then": {"run_script": "true"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="not a field of a message automation: tags"):
        await ctl("check", file=str(file), message="flow_message/x")
