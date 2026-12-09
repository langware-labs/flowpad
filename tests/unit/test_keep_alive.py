"""Keep-alive — a hub sandbox reports "in use" once a minute, and only when it is.

"In use" is a person's input in the UI during the last minute, or an agent turn in
flight. An open tab nobody touches is not; that is the box that should pause.
"""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from flow_sdk.builtin.agentic_process import agentic_process
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.compute import keep_alive
from flow_sdk.instance_settings import runtime
from flow_sdk.stream_inbox._locks import keyed_loop_lock, new_registry

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

NODE_ID = "00000000-0000-4000-8000-0000000000aa"
NODE = f"compute_node-{NODE_ID}"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(keep_alive, "_last_user_activity", None)
    monkeypatch.setattr(keep_alive, "_cpu_at_last_tick", {})
    monkeypatch.setattr(agentic_process, "_PROMPT_ADMISSIONS", {})
    monkeypatch.setattr(agentic_process, "_PROMPT_WORKERS", {})
    monkeypatch.setattr(agentic_process, "_PROMPT_LOCKS", new_registry())


@pytest.fixture
def hub(monkeypatch):
    """The node the hub assigned, and a recorder in place of the hub."""
    sent: list = []

    async def _hub_post(method, entity_type, entity_id=None, action=None, *_, **__):
        assert method == "POST"
        sent.append((entity_type, entity_id, action))
        return {}

    monkeypatch.setattr(runtime.app_config, "get_config", lambda key: NODE if key == "compute_node_typeid" else None)
    monkeypatch.setattr(HubProxy, "call", staticmethod(_hub_post))
    monkeypatch.setattr(runtime, "get_node_key", lambda: None)
    return sent


async def test_an_untouched_machine_sends_nothing(hub):
    assert await keep_alive.send_keep_alive_if_in_use() is False
    assert hub == []


async def test_a_person_acting_in_the_ui_keeps_the_machine_alive(hub):
    keep_alive.note_user_activity()

    assert await keep_alive.send_keep_alive_if_in_use() is True
    assert hub == [("compute_node", NODE_ID, "keep-alive")]


def test_activity_older_than_a_minute_no_longer_counts():
    keep_alive.note_user_activity()
    later = time.monotonic() + keep_alive.KEEP_ALIVE_INTERVAL_S + 1

    assert keep_alive.is_in_use(now=later) is False


async def test_an_agent_turn_in_flight_keeps_the_machine_alive(hub, monkeypatch):
    """An agent working unattended must not be frozen mid-turn because nobody is watching."""
    agentic_process._PROMPT_WORKERS["proc-1"] = object()

    assert await keep_alive.send_keep_alive_if_in_use() is True
    assert hub == [("compute_node", NODE_ID, "keep-alive")]


async def test_a_held_prompt_lock_counts_as_a_turn_in_flight():
    lock = keyed_loop_lock(agentic_process._PROMPT_LOCKS, "proc-1")
    assert agentic_process.any_prompt_in_flight() is False
    async with lock:
        assert agentic_process.any_prompt_in_flight() is True


async def test_an_instance_the_hub_never_assigned_never_reports(monkeypatch):
    """A desktop install has no node id, so there is nobody to report to."""
    monkeypatch.setattr(runtime.app_config, "get_config", lambda key: None)
    keep_alive.note_user_activity()

    with patch.object(HubProxy, "call") as hub_call:
        assert await keep_alive.send_keep_alive_if_in_use() is False
    hub_call.assert_not_called()


async def test_the_ui_action_records_the_moment():
    """The UI reports input as the `keep-alive` action on the instance's ComputeNode."""
    from flow_sdk.builtin.faas.compute_node import ComputeNode

    resp = await ComputeNode(name="box").keep_alive_action()

    assert resp.status == "SUCCESS"
    assert keep_alive.is_in_use() is True


@pytest.mark.parametrize("bad", ["", "compute_node-nope", "user-00000000-0000-4000-8000-0000000000aa"])
def test_only_a_compute_node_typeid_is_accepted(bad, monkeypatch):
    monkeypatch.setattr(runtime.app_config, "set_config", lambda *a: pytest.fail("must not persist"))
    with pytest.raises(ValueError):
        runtime.set_assigned_compute_node(bad)


def test_the_assigned_node_round_trips(monkeypatch):
    stored: dict = {}
    monkeypatch.setattr(runtime.app_config, "set_config", lambda k, v: stored.__setitem__(k, v))
    monkeypatch.setattr(runtime.app_config, "get_config", lambda k: stored.get(k))

    runtime.set_assigned_compute_node(NODE)

    assert runtime.get_assigned_compute_node() == NODE


async def test_a_deployment_process_reports_its_own_turns(monkeypatch):
    """A local agent deployment runs its turns in its own process (``agent_loop``), out of the
    app's sight -- so that process runs the keep-alive loop for as long as it runs, and stops it after."""
    import asyncio

    from flow_sdk.builtin import agent_loop

    ran: list[str] = []

    async def _loop():
        ran.append("started")
        try:
            await asyncio.Event().wait()
        finally:
            ran.append("stopped")

    async def _no_longer_served(deployment_id):
        await asyncio.sleep(0)  # let the reporter start before the loop ends
        return None

    monkeypatch.setattr(keep_alive, "run_keep_alive_loop", _loop)
    monkeypatch.setattr(agent_loop, "_state", _no_longer_served)

    await agent_loop.run("deployment-1")
    await asyncio.sleep(0)

    assert ran == ["started", "stopped"]


def _detached(code: str):
    """A process started the way an agent detaches a job (``setsid nohup``): its own session,
    outside any turn's process tree."""
    import subprocess
    import sys

    return subprocess.Popen(
        [sys.executable, "-c", code], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )


def _look_at(job):
    """Only *job* -- whatever else this machine is doing must not decide the answer."""
    import psutil

    return lambda: keep_alive.detached_work_running(min_cpu_seconds=0.1, processes=[psutil.Process(job.pid)])


def test_a_detached_job_keeping_a_core_busy_counts_as_work():
    """A test run an agent launched with ``setsid nohup`` belongs to no turn -- its CPU is the signal."""
    job = _detached("while True: pass")
    sample = _look_at(job)
    try:
        assert sample() is False, "the first call is the baseline"
        time.sleep(0.4)
        assert sample() is True
    finally:
        job.kill()
        job.wait()


def test_a_detached_process_that_only_waits_is_not_work():
    """A dev server or a shell sitting idle must not hold the box up."""
    job = _detached("import time; time.sleep(30)")
    sample = _look_at(job)
    try:
        sample()
        time.sleep(0.4)
        assert sample() is False
    finally:
        job.kill()
        job.wait()


async def test_detached_work_keeps_the_machine_alive(hub, monkeypatch):
    monkeypatch.setattr(keep_alive, "detached_work_running", lambda: True)

    assert await keep_alive.send_keep_alive_if_in_use() is True
    assert hub == [("compute_node", NODE_ID, "keep-alive")]


# -- the machine's own key (hub ``machine_principal``) --------------------------------------------


@pytest.fixture
def machine_key_hub(hub, monkeypatch):
    """A box the hub gave its own key: what keep-alive presents."""
    seen: list = []

    async def _call(method, entity_type, entity_id=None, action=None, *_, bearer=None, quiet=False, **__):
        seen.append({"to": (entity_type, entity_id, action), "bearer": bearer, "quiet": quiet})
        return {}

    monkeypatch.setattr(runtime, "get_node_key", lambda: "fpk_live_machine")
    monkeypatch.setattr(HubProxy, "call", staticmethod(_call))
    return seen


async def test_keep_alive_presents_the_machines_own_key(machine_key_hub):
    keep_alive.note_user_activity()

    assert await keep_alive.send_keep_alive_if_in_use() is True
    assert machine_key_hub == [{"to": ("compute_node", NODE_ID, "keep-alive"), "bearer": "fpk_live_machine", "quiet": True}]


async def test_a_bearer_call_never_touches_the_login(monkeypatch):
    """``bearer`` goes out as the only Authorization, marked anonymous so the hooks neither add a login
    nor sign anyone out or record the key on the answer."""
    import httpx

    sent: list = []

    async def _send(method, url, **kwargs):
        sent.append(kwargs)
        return httpx.Response(200, json={"status": "SUCCESS", "data": {}}, request=httpx.Request(method, url))

    monkeypatch.setattr("flow_sdk.cloud_client.hub_proxy._require_url", lambda *a, **k: "https://hub.test/x")
    monkeypatch.setattr(HubProxy, "send", staticmethod(_send))

    await HubProxy.call("POST", "compute_node", NODE_ID, "keep-alive", payload={}, bearer="fpk_live_machine")

    assert sent[0]["headers"] == {"Authorization": "Bearer fpk_live_machine"} and sent[0]["anonymous"] is True


@pytest.fixture
def instance_dir(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from flow_sdk import instance_settings

    monkeypatch.setattr(instance_settings, "get_instance_settings", lambda: SimpleNamespace(instance_dir=tmp_path))
    return tmp_path


def test_the_node_key_round_trips_and_is_private(instance_dir):
    import os
    import stat

    assert runtime.get_node_key() is None
    runtime.set_node_key("fpk_live_one")
    runtime.set_node_key("fpk_live_two\n")

    assert runtime.get_node_key() == "fpk_live_two"
    assert stat.S_IMODE(os.stat(instance_dir / ".node_key").st_mode) == 0o600


@pytest.mark.parametrize("bad", ["", "   "])
def test_an_empty_node_key_is_refused(bad, instance_dir):
    with pytest.raises(ValueError):
        runtime.set_node_key(bad)
