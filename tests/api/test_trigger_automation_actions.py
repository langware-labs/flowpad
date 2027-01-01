"""The Automations REST surface on ``Trigger`` — status codes that say what went wrong, and
*Run once now* answering the same shape for every kind."""

from __future__ import annotations

import uuid

import pytest

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(10)]  # do not increase timeout without approval


def _name(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


async def _create(client, **body) -> dict:
    resp = await client.post("/api/v1/graph/trigger/create", json={"name": _name("api-auto"), **body})
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


async def test_create_without_a_name_is_422(bootstrapped_client):
    client = bootstrapped_client
    resp = await client.post("/api/v1/graph/trigger/create", json={"trigger_type": "tag"})
    assert resp.status_code == 422, resp.text


async def test_create_with_a_match_everything_pattern_is_422(bootstrapped_client):
    client = bootstrapped_client
    resp = await client.post("/api/v1/graph/trigger/create",
                             json={"name": _name("bad"), "trigger_type": "tag", "tag_pattern": "*"})
    assert resp.status_code == 422
    assert "EVERY event" in resp.json()["message"]


async def test_rule_code_of_an_event_rule_is_404_not_500(bootstrapped_client):
    client = bootstrapped_client
    row = await _create(client, trigger_type="tag", tag_pattern="apitest.*")
    resp = await client.get(f"/api/v1/graph/trigger/{row['id']}/trigger-content")
    assert resp.status_code == 404
    assert "no rule code" in resp.json()["message"]


async def test_run_once_on_a_disabled_event_rule_starts(bootstrapped_client):
    client = bootstrapped_client
    row = await _create(client, trigger_type="tag", tag_pattern="apitest.*", enabled=False)
    resp = await client.post(f"/api/v1/graph/trigger/{row['id']}/test",
                             json={"event": {"tag": "apitest.pick", "target": "task:t-1"}})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["trigger_id"] == row["id"] and data["event_id"]
    assert data["detail"] == {"tag": "apitest.pick", "target": "task:t-1"}


async def test_run_once_refusal_is_422_with_the_fix(bootstrapped_client):
    client = bootstrapped_client
    row = await _create(client, trigger_type="fsop")
    resp = await client.post(f"/api/v1/graph/trigger/{row['id']}/test", json={})
    assert resp.status_code == 422
    assert "watches no file" in resp.json()["message"]


async def test_overview_lists_a_rule_as_a_sentence(bootstrapped_client):
    client = bootstrapped_client
    row = await _create(client, trigger_type="schedule", expr="0 9 * * 1-5", sched_trigger_type="cron")
    resp = await client.get("/api/v1/graph/trigger/overview")
    assert resp.status_code == 200, resp.text
    summary = next(s for s in resp.json()["data"] if s["id"] == row["id"])
    assert summary["kind"] == "schedule" and summary["group"] == "mine"
    assert summary["when"]["text"] == "Every weekday at 09:00"
    assert summary["when"]["schedule"]["preset"] == "weekdays"
    assert summary["tested"] is False and summary["last_run"] is None


async def test_next_runs_previews_an_unsaved_schedule(bootstrapped_client):
    resp = await bootstrapped_client.get("/api/v1/graph/trigger/next_runs",
                                         params={"expr": "0 9 * * 1-5", "timezone": "UTC", "n": 3})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["times"]) == 3 and data["text"] == "Every weekday at 09:00 (UTC)"


async def test_next_runs_rejects_a_bad_expression_with_422(bootstrapped_client):
    resp = await bootstrapped_client.get("/api/v1/graph/trigger/next_runs", params={"expr": "nope"})
    assert resp.status_code == 422 and "can't be read" in resp.json()["message"]


async def test_runs_show_a_test_run_and_run_reads_it_back(bootstrapped_client):
    client = bootstrapped_client
    row = await _create(client, trigger_type="tag", tag_pattern="apiruns.*")
    await client.post(f"/api/v1/graph/trigger/{row['id']}/test", json={})
    from tests.unit.automations._helpers import settle

    await settle()
    resp = await client.get("/api/v1/graph/trigger/runs", params={"trigger_id": row["id"]})
    assert resp.status_code == 200, resp.text
    (run,) = resp.json()["data"]
    assert run["is_test"] and run["status"] == "succeeded" and run["kind"] == "event"
    one = await client.get("/api/v1/graph/trigger/run", params={"id": run["id"]})
    assert one.status_code == 200 and one.json()["data"]["id"] == run["id"]


async def test_a_missing_run_is_404(bootstrapped_client):
    resp = await bootstrapped_client.get("/api/v1/graph/trigger/run", params={"id": "no-such-run"})
    assert resp.status_code == 404


async def test_check_spec_dry_runs_an_unsaved_schedule(bootstrapped_client):
    resp = await bootstrapped_client.post("/api/v1/graph/trigger/check_spec", json={
        "spec": {"trigger_type": "schedule", "expr": "30 8 * * 1-5", "sched_trigger_type": "cron"},
    })
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["when"]["text"] == "Every weekday at 08:30" and len(data["next_runs"]) == 5
    assert any("does nothing yet" in f["message"] for f in data["findings"])


async def test_check_on_a_saved_event_rule_against_an_event(bootstrapped_client):
    client = bootstrapped_client
    row = await _create(client, trigger_type="tag", tag_pattern="apicheck.*")
    resp = await client.post(f"/api/v1/graph/trigger/{row['id']}/check",
                             json={"event": {"tag": "other.x", "target": "task:1"}})
    assert resp.status_code == 200
    assert resp.json()["data"]["would_fire"] is False


async def test_create_keeps_every_field_the_builder_sets(bootstrapped_client, tmp_path):
    client = bootstrapped_client
    row = await _create(client, trigger_type="fsop", watch_path=str(tmp_path), watch_glob="*.md", recursive=True,
                        actions=[{"action_type": "run_script", "script_path": "/tmp/x.sh"}])
    assert (row["watch_glob"], row["recursive"]) == ("*.md", True)
    assert row["actions"][0]["action_type"] == "run_script"


async def test_create_rejects_a_bad_schedule_with_422(bootstrapped_client):
    resp = await bootstrapped_client.post("/api/v1/graph/trigger/create",
                                          json={"name": _name("bad-cron"), "trigger_type": "schedule", "expr": "nope"})
    assert resp.status_code == 422 and "can't be read" in resp.json()["message"]


@pytest.mark.parametrize("every", ["1s", "0s", "-5s"])
async def test_create_rejects_a_repeat_shorter_than_ten_seconds(bootstrapped_client, every):
    body = {"name": _name("fast"), "trigger_type": "schedule", "sched_trigger_type": "interval"}
    ok = await bootstrapped_client.post("/api/v1/graph/trigger/create", json={**body, "expr": "10s"})
    assert ok.status_code == 200, ok.text  # control: the shortest allowed repeat is saved
    resp = await bootstrapped_client.post("/api/v1/graph/trigger/create", json={**body, "expr": every})
    assert resp.status_code == 422 and "shorter than 10 seconds" in resp.json()["message"]


async def test_update_replaces_the_steps_and_keeps_action_in_step(bootstrapped_client):
    client = bootstrapped_client
    row = await _create(client, trigger_type="tag", tag_pattern="apiupd.*")
    resp = await client.patch(f"/api/v1/graph/trigger/{row['id']}/update", json={
        "actions": [{"action_type": "run_agent", "prompt": "Summarize"}], "timezone": "UTC"})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["actions"][0]["prompt"] == "Summarize" and data["action"]["action_type"] == "run_agent"


async def test_match_pattern_sandbox(bootstrapped_client):
    resp = await bootstrapped_client.post("/api/v1/graph/trigger/match_pattern", json={
        "pattern": "task.*", "target_filter": "task:*", "event": {"tag": "task.done", "target": "project:1"}})
    data = resp.json()["data"]
    assert data["matches"] is False and data["parts"] == {"tag": True, "target": False, "scope": True}


async def test_samples_of_an_unarmed_rule_is_an_empty_list(bootstrapped_client):
    client = bootstrapped_client
    row = await _create(client, trigger_type="tag", tag_pattern="apisample.*", enabled=False)
    resp = await client.get(f"/api/v1/graph/trigger/{row['id']}/samples")
    assert resp.status_code == 200 and resp.json()["data"] == []


async def test_builtin_automations_cannot_be_changed_or_deleted(bootstrapped_client):
    client = bootstrapped_client
    row = await _create(client, trigger_type="tag", tag_pattern="apibuiltin.*", scope="system")
    upd = await client.patch(f"/api/v1/graph/trigger/{row['id']}/update", json={"tag_pattern": "x.*"})
    assert upd.status_code == 409 and "built into Flowpad" in upd.json()["message"]
    gone = await client.delete(f"/api/v1/graph/trigger/{row['id']}/delete")
    assert gone.status_code == 409


async def test_updating_a_file_defined_automation_writes_its_file(bootstrapped_client, tmp_path):
    import json

    from flow_sdk.builtin.agent_schedule import _index

    folder = tmp_path / "agentic-assets" / "trigger" / "api-file"
    folder.mkdir(parents=True)
    (folder / "trigger.json").write_text(json.dumps({"name": "On ready", "tag": {"on": "app.ready"}}))
    row = await _index(folder)
    resp = await bootstrapped_client.patch(f"/api/v1/graph/trigger/{row.id}/update", json={"tag_pattern": "app.tab.ready"})
    assert resp.status_code == 200, resp.text
    assert json.loads((folder / "trigger.json").read_text())["tag"]["on"] == "app.tab.ready"
    assert resp.json()["data"]["tag_pattern"] == "app.tab.ready"


async def test_bus_map_lists_event_types(bootstrapped_client):
    resp = await bootstrapped_client.get("/api/v1/graph/trigger/bus_map")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert any(e["name"] == "app.ready" for e in data["event_types"])
    assert "app.ready" in data["forwarded_patterns"]


async def test_runs_can_leave_out_flowpads_own(bootstrapped_client):
    from tests.unit.automations._helpers import settle

    client = bootstrapped_client
    mine = await _create(client, trigger_type="tag", tag_pattern="apimine.*")
    builtin = await _create(client, trigger_type="tag", tag_pattern="apibuiltin2.*", scope="system")
    for row in (mine, builtin):
        await client.post(f"/api/v1/graph/trigger/{row['id']}/test", json={})
    await settle()
    every = {r["trigger_id"] for r in (await client.get("/api/v1/graph/trigger/runs")).json()["data"]}
    yours = {r["trigger_id"] for r in (await client.get("/api/v1/graph/trigger/runs",
                                                        params={"include_builtin": "false"})).json()["data"]}
    assert {mine["id"], builtin["id"]} <= every
    assert mine["id"] in yours and builtin["id"] not in yours


@pytest.fixture
def wizard_answers(monkeypatch):
    """Observe real runner outcomes without replacing any execution behavior."""
    from flow_sdk.automations import execution

    answers = []
    original = execution.run_wizard

    async def observe(*args, **kwargs):
        answer = await original(*args, **kwargs)
        answers.append(answer)
        return answer

    monkeypatch.setattr(execution, "run_wizard", observe)
    return answers


@pytest.mark.parametrize("kind", ["tag", "schedule", "fsop"])
async def test_nonempty_run_once_keeps_admission_and_wizard_correlated(
    bootstrapped_client, tmp_path, monkeypatch, wizard_answers, kind,
):
    import asyncio

    from flow_sdk.builtin import trigger_callbacks
    from tests.unit.automations._helpers import settle

    entered, release = asyncio.Event(), asyncio.Event()
    effects = []
    monkeypatch.setattr(trigger_callbacks, "_handlers", dict(trigger_callbacks._handlers))
    callback_name = _name("api-wizard-effect")

    @trigger_callbacks.register(callback_name)
    async def effect(trigger, changes):
        entered.set()
        await release.wait()
        effects.append(trigger.id)

    row = await _create(
        bootstrapped_client, trigger_type=kind, enabled=False, fire_once=True,
        **{"tag": {"tag_pattern": "apiwizard.*"},
           "schedule": {"expr": "0 9 * * 1-5", "sched_trigger_type": "cron"},
           "fsop": {"watch_path": str(tmp_path)}}[kind],
        actions=[{"action_type": "callback", "callback_name": callback_name}],
    )
    try:
        admission = await bootstrapped_client.post(f"/api/v1/graph/trigger/{row['id']}/test", json={})
        assert admission.status_code == 200, admission.text
        started = admission.json()["data"]
        assert started["background"] is True and started["run_id"]
        await entered.wait()
        running = await bootstrapped_client.get("/api/v1/graph/trigger/run", params={"id": started["run_id"]})
        assert running.json()["data"]["status"] == "running"
        assert effects == []
    finally:
        release.set()
        await settle()
    finished = await bootstrapped_client.get("/api/v1/graph/trigger/run", params={"id": started["run_id"]})
    result = finished.json()["data"]
    assert (result["status"], result["trigger_id"], result["is_test"]) == ("succeeded", row["id"], True)
    assert effects == [row["id"]]
    matching = [answer for answer in wizard_answers if answer.invocation_id == started["run_id"]]
    assert matching and matching[-1].steps, "HTTP run must execute a correlated, nonempty Wizard"
    saved = await bootstrapped_client.get(f"/api/v1/graph/trigger/{row['id']}")
    assert saved.json()["data"]["counter"] == 0


async def test_decision_preview_uses_wizard_without_accepting_or_executing(
    bootstrapped_client, monkeypatch, tmp_path, wizard_answers,
):
    from tests.utils.decision_double import install

    decision = install(monkeypatch, tmp_path)
    marker = tmp_path / "must-not-exist"
    script = tmp_path / "effect.sh"
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    script.chmod(0o700)
    row = await _create(
        bootstrapped_client, trigger_type="tag", tag_pattern="stream_inbox.*.message.projected",
        fire_once=True, gate={"sentence": "asks for a refund"},
        actions=[{"action_type": "run_script", "script_path": str(script)}],
    )
    check = await bootstrapped_client.post(f"/api/v1/graph/trigger/{row['id']}/check", json={})
    assert check.status_code == 200 and not marker.exists() and decision["invoked"] == []
    preview = await bootstrapped_client.post(
        f"/api/v1/graph/trigger/{row['id']}/decide_on", json={"text": "Please refund the duplicate charge"},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["data"]["met"] is True
    assert decision["invoked"] and wizard_answers and wizard_answers[-1].steps
    runs = await bootstrapped_client.get("/api/v1/graph/trigger/runs", params={"trigger_id": row["id"]})
    assert runs.json()["data"] == [] and not marker.exists()
    saved = await bootstrapped_client.get(f"/api/v1/graph/trigger/{row['id']}")
    assert saved.json()["data"]["counter"] == 0


async def test_steps_nothing_can_read_are_refused_at_save(bootstrapped_client):
    client = bootstrapped_client
    bad = {"run_agent": "x"}
    resp = await client.post("/api/v1/graph/trigger/create", json={
        "name": _name("bad-then"), "trigger_type": "tag", "tag_pattern": "apitest.*", "then": bad})
    assert resp.status_code == 422 and "can't be saved" in resp.json()["message"]
    row = await _create(client, trigger_type="tag", tag_pattern="apitest.*", then={"run_script": "echo hi"})
    resp = await client.put(f"/api/v1/graph/trigger/{row['id']}/update", json={"then": bad})
    assert resp.status_code == 422, resp.text
    saved = (await client.get(f"/api/v1/graph/trigger/{row['id']}")).json()["data"]
    assert saved["then"] == {"run_script": "echo hi"}
