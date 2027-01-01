"""A local deployment starts: its command, typed into its own terminal, runs its file.

The terminal is the machine's real shell (PowerShell on Windows, the user's shell elsewhere), so the
typed line must be one that shell runs — FLOWPAD-2255: a POSIX-quoted line never ran in PowerShell.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from flow_sdk.builtin import deployment_process
from flow_sdk.builtin.deployment import Deployment
from flow_sdk.builtin.shell import Shell

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


@pytest.mark.asyncio
async def test_a_started_local_deployment_runs_its_file_in_its_terminal(bootstrapped_client, tmp_path):
    loop = tmp_path / "loop.py"
    loop.write_text("import time\ntime.sleep(25)\n")
    row = Deployment(
        name=f"start-{uuid.uuid4().hex[:6]}",
        parent_type_id=f"project-{uuid.uuid4()}",
        target={"provider": "local", "scope": "machine", "location": "here"},
        snippet=str(loop),
    )
    await row.save()
    try:
        await deployment_process.start(row)

        shell = await Shell.find_belonging_to(f"deployment:{row.id}")
        typed = (await shell.read()).decode(errors="replace")
        assert deployment_process.alive(row), f"the typed command never ran the deployment's file:\n{typed}"
    finally:
        deployment_process.stop(row)
        shell = await Shell.find_belonging_to(f"deployment:{row.id}")
        if shell is not None:
            await shell.close()
        await row.delete()


@pytest.mark.asyncio
async def test_standby_waits_for_the_answer_being_given_and_changes_nothing_when_it_goes_on(
    bootstrapped_client, tmp_path, monkeypatch
):
    monkeypatch.setattr(deployment_process, "_home", lambda: tmp_path)
    monkeypatch.setattr("flow_sdk.builtin.deployment.STANDBY_WAIT_SECONDS", 0)
    answering = [True]
    monkeypatch.setattr(deployment_process, "alive", lambda _d: answering[0])
    row = Deployment(
        name=f"standby-{uuid.uuid4().hex[:6]}",
        parent_type_id=f"project-{uuid.uuid4()}",
        target={"provider": "local", "scope": "machine", "location": "here"},
    )
    await row.save()
    own, url = str(row.id), f"/api/v1/graph/deployment/{row.id}/standby"
    try:
        refused = await bootstrapped_client.post(url, json={"on": True})
        assert refused.json()["data"] == {"code": "answering"} and not deployment_process.in_standby(own)

        answering[0] = False
        assert (await bootstrapped_client.post(url, json={"on": True})).json()["data"] == {"on": True}
        assert deployment_process.in_standby(own)
        assert (await bootstrapped_client.post(url, json={"on": False})).json()["data"] == {"on": False}
        assert not deployment_process.in_standby(own)
    finally:
        await row.delete()


@pytest.mark.asyncio
async def test_a_check_is_started_and_its_answer_read_and_the_next_one_is_judged_by_it(bootstrapped_client):
    row = Deployment(
        name=f"check-{uuid.uuid4().hex[:6]}",
        parent_type_id=f"project-{uuid.uuid4()}",
        target={"provider": "local", "scope": "machine", "location": "here"},
    )
    await row.save()
    url = f"/api/v1/graph/deployment/{row.id}"

    async def check(before):
        call = (await bootstrapped_client.post(f"{url}/check", json={"before": before})).json()["data"]
        while call["state"] == "running":
            await asyncio.sleep(0.05)
            read = await bootstrapped_client.get(f"{url}/check_result", params={"call_id": call["call_id"]})
            call = read.json()["data"]
        assert call["state"] == "completed", call
        return call["result"]["value"]

    try:
        first = await check(None)
        assert first["verdict"] is None and first["facts"]["problems"] == {}
        answered = {**first["facts"], "agent": "helper", "answered": True}
        assert (await check(answered))["verdict"]["works"] is False
    finally:
        await row.delete()


@pytest.mark.asyncio
async def test_a_message_to_an_open_chat_waits_for_the_standby_to_end(bootstrapped_client, tmp_path, monkeypatch):
    """An upgrade changes the code in standby: a chat turn started then would be answered by a half-changed agent."""
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process import agentic_process as module
    from flow_sdk.schema.data_spec.returned_value_spec import PromptResult

    ran, done = [], asyncio.Event()

    async def _turn(_self, text):
        ran.append(text)
        done.set()
        return PromptResult.satisfied("taken")

    monkeypatch.setattr(AgenticProcess, "send_turn", _turn)
    monkeypatch.setattr(deployment_process, "_home", lambda: tmp_path)
    monkeypatch.setattr(deployment_process, "alive", lambda _d: False)
    monkeypatch.setattr("flow_sdk.builtin.deployment.STANDBY_WAIT_SECONDS", 0)
    row = Deployment(
        name=f"chat-{uuid.uuid4().hex[:6]}",
        parent_type_id=f"project-{uuid.uuid4()}",
        target={"provider": "local", "scope": "machine", "location": "here"},
    )
    await row.save()
    chat = AgenticProcess(deployment_id=str(row.id), pty_mode=False)
    await chat.save()
    prompt = f"/api/v1/graph/agentic_process/{chat.id}/prompt"
    try:
        token = module.try_admit_prompt(str(chat.id))
        assert not await row.stand_by(True), "a chat in the middle of its answer is waited for"
        module.release_prompt_admission(str(chat.id), token)

        assert await row.stand_by(True)
        sent = await bootstrapped_client.post(prompt, json={"message": "hello"})
        assert sent.status_code == 200 and not sent.text, sent.text
        assert (
            await bootstrapped_client.post(prompt, json={"message": "x", "permission_mode": "plan"})
        ).status_code == 409
        await chat._maybe_drain_queue("test")
        assert ran == [] and [e["prompt"] for e in chat.queue.entries] == ["hello"]

        await row.stand_by(False)
        await asyncio.wait_for(done.wait(), 5)
        assert ran == ["hello"] and chat.queue.is_empty
    finally:
        await chat.delete()
        await row.delete()
