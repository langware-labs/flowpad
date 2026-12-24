"""The auto-stream-inbox skill's helper against the real router and database: tag, check, create — on, and not run here."""

import asyncio
import importlib.util
import json
import uuid
from argparse import Namespace
from pathlib import Path

import pytest
import pytest_asyncio

import flow_sdk
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.trigger import Trigger
from flow_sdk.server.builtin_triggers import set_service_triggers
from tests.api.conftest import create_agentic_process, get_agentic_process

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
        assert not refused["works"] and "No qualifying message tag" in refused["problems"][0]

        assert TAG in (await ctl("tag", message=ref, tag=TAG, instead=None))["tags"]
        assert await ctl("check", file=str(file), message=ref) == {"works": True, "problems": [], "sure": 1.0}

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


# ── Beside an automation a person has open ────────────────────────────────────


@pytest_asyncio.fixture
async def page(client, monkeypatch):
    """``await page(form, automation=…, message=…)``: a session docked at the automation page, which said this."""
    async def open_page(form: dict, **state) -> str:
        shown = {"kind": "dock", "view_type": "automations"}
        pid = await create_agentic_process(client, visible=False, pty_mode=False,
                                           context_data={"last_shown": shown, "automation_form": {}})
        said = await client.post(f"/api/v1/graph/agentic_process/{pid}/set-display-context", json={"data": {"form": form, **state}})
        assert said.status_code == 200, said.text
        monkeypatch.setenv("FLOWPAD_EXECUTION_SCOPE", json.dumps([{"type": "agentic_process", "id": pid}]))
        return pid

    return open_page


def _file(tmp_path, **fields) -> str:
    path = tmp_path / "proposal.json"
    path.write_text(json.dumps(fields), encoding="utf-8")
    return str(path)


async def _proposed(client, pid: str) -> dict:
    return (await get_agentic_process(client, pid))["context_data"]["automation_form"]


ARCHIVE = {"steps": [{"id": "a", "ref": "archive-conversation"}]}


async def test_form_tells_the_unsaved_edits_from_what_is_saved_and_why_it_failed(client, ctl, page):
    from flow_sdk.fs_store.operations.trigger_log import append_entry

    rule = await Trigger(name=f"Draft a reply {uuid.uuid4().hex[:6]}", trigger_type="tag", tag_pattern="stream_inbox.*.message.projected",
                         message_tags=[TAG], then={"run_script": "./draft.sh"}, enabled=False).save()
    append_entry(rule.name, {"id": str(uuid.uuid4()), "trigger_id": rule.id, "hook_event": "tag_fire", "ts": "2026-12-23T10:00:00+00:00",
                             "outcome": "fail", "error": "No template for this topic"})
    await page({"name": rule.name, "message_tags": [TAG], "condition": "", "then": ARCHIVE}, automation={"id": rule.id}, unsaved=["then"])
    seen = await ctl("form")
    assert seen["form"]["then"] == ARCHIVE and seen["unsaved"] == ["then"]
    assert seen["saved"]["then"] == {"run_script": "./draft.sh"} and seen["saved"]["on"] is False
    assert [r["error"] for r in seen["last_runs"]] == ["No template for this topic"]
    assert (await ctl("run", run=seen["last_runs"][0]["id"]))["run"]["error"] == "No template for this topic"


async def test_a_proposal_changes_only_its_fields_and_saves_nothing(client, ctl, page, tmp_path):
    pid = await page({"name": "", "message_tags": [TAG], "condition": ""})
    before = {t.id for t in await Trigger.get_all()}
    prompt = {"run_agent": {"agent": "prompt-runner", "prompt": "Summarize it."}}
    done = await ctl("propose", file=_file(tmp_path, name="Summaries", then=prompt))
    assert done["in_the_form"] == ["name", "then"] and done["saved"] is False
    await ctl("propose", file=_file(tmp_path, then=ARCHIVE))
    proposed = await _proposed(client, pid)
    assert proposed["form"] == {"name": "Summaries", "then": ARCHIVE}, "a field not named again stays as proposed"
    assert proposed["at"] == {"name": 1, "then": 2}
    assert {t.id for t in await Trigger.get_all()} == before
    # The page has not taken them yet, and `form` already shows them: asked again at once, it does not propose twice.
    seen = await ctl("form")
    assert seen["form"]["name"] == "Summaries" and seen["form"]["then"] == ARCHIVE and seen["form"]["message_tags"] == [TAG]
    assert set(seen["unsaved"]) == {"name", "then"}

    for wrong in ({"enabled": True}, {"then": {"ref": "some-wizard"}}):
        with pytest.raises((RuntimeError, ValueError)):
            await ctl("propose", file=_file(tmp_path, **wrong))
    assert await _proposed(client, pid) == proposed

    # A turn that held the row from before the proposal saves it at its end: the proposal stays.
    stale = await AgenticProcess.get_by_id(pid)
    stale.context_data = {**stale.context_data, "automation_form": {}}
    await stale.save()
    assert await _proposed(client, pid) == proposed

    cleared = await client.post("/api/v1/graph/trigger/propose", json={"process_id": pid, "form": None})
    assert cleared.status_code == 200 and (await _proposed(client, pid))["form"] == {}


async def test_beside_an_open_automation_only_the_person_saves(client, ctl, page, tmp_path):
    await page({"message_tags": [TAG]})
    file = _file(tmp_path, name="x", message_tags=[TAG], then=ARCHIVE)
    for verb, args in (("create", {"file": file, "message": "m"}), ("update", {"id": "t", "file": file, "message": "m"}),
                       ("tag", {"message": "m", "tag": TAG, "instead": None}), ("define", {"tag": TAG, "meaning": "x"})):
        with pytest.raises(ValueError, match="press Save"):
            await ctl(verb, **args)


async def test_decide_says_what_keeps_the_form_from_catching_the_message(client, ctl, page):
    message = await FlowMessage(text="hello").save()
    await page({"message_tags": [TAG], "then": ARCHIVE}, message=message.id)
    answer = await ctl("decide", message=None)
    assert answer["would_run"] is False and any("No qualifying message tag" in why for why in answer["why_not"])


async def test_a_session_with_no_form_beside_it_cannot_propose(client, ctl, monkeypatch, tmp_path):
    pid = await create_agentic_process(client, visible=False, pty_mode=False)
    refused = await client.post("/api/v1/graph/trigger/propose", json={"process_id": pid, "form": {"name": "x"}})
    assert refused.status_code == 409
    monkeypatch.setenv("FLOWPAD_EXECUTION_SCOPE", json.dumps([{"type": "agentic_process", "id": pid}]))
    with pytest.raises(ValueError, match="no automation is open"):
        await ctl("form")
