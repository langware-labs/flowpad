"""A live-session prompt cut short by a restart runs again when its host starts signed out and signs in later.

Until sign-in the machine does not know which sessions it hosts, so the recovery at startup finds none. Signing in
again, at any time, runs no prompt a second time.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from flow_sdk.app.actions import execute_prompt as ep
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.remote_worker_session import RemoteWorkerSession
from flow_sdk.builtin.remote_worker_session import RemoteWorkerSessionStatus as S
from flow_sdk.builtin.user import User
from flow_sdk.cli.auth import cloud_login
from flow_sdk.cloud_client.api.auth import LoginData
from flow_sdk.cloud_client.ws_client import hub_ws_manager
from flow_sdk.server import state
from flow_sdk.stream_inbox import catchup
from tests.api._session_helpers import make_conversation, make_session
from tests.api.test_run_session_turn import fake_worker  # noqa: F401 — the shared worker seam
from tests.api.test_session_turn_kinds import _turn

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

ALICE = "cloud-alice"


@pytest.fixture
def sign_in(monkeypatch):
    """Sign Alice in through the real ``_finalize_login``; the hub and the stored credentials are stood in for."""
    signed_in: list[dict] = []
    local_participant, local_ids = User.current_sender_participant, User.self_ids

    async def participant(override_name=None):
        if signed_in:
            return {"user_id": ALICE, "name": "Alice", "email": ""}
        return await local_participant(override_name)

    async def self_ids():
        return await local_ids() | ({ALICE} if signed_in else set())

    async def nothing(*_args, **_kwargs):
        return None

    monkeypatch.setattr(User, "current_sender_participant", participant)
    monkeypatch.setattr(User, "self_ids", self_ids)
    monkeypatch.setattr(cloud_login, "set_user", signed_in.append)
    monkeypatch.setattr(cloud_login, "save_credentials", lambda _credentials: None)
    monkeypatch.setattr(cloud_login, "load_credentials", lambda _user_id: None)
    monkeypatch.setattr("flow_sdk.cli.auth.secrets.enable_secrets", lambda: None)
    monkeypatch.setattr("flow_sdk.cloud_client.auth_state.set_login_status", nothing)
    monkeypatch.setattr(hub_ws_manager, "restart", nothing)
    monkeypatch.setattr(catchup, "start_hub_catchup", lambda _reason: None)
    monkeypatch.setattr(state, "login_result", None)

    async def login() -> None:
        await cloud_login._finalize_login(LoginData.model_validate({"token": "t", "user": {"id": ALICE}}))

    yield login
    state.login_received.clear()


async def _drained() -> None:
    """Every queue the sign-ins so far set off is empty."""
    await asyncio.gather(*(t for t in asyncio.all_tasks() if t.get_name() == "session-redrive:login"))


async def _prompt(conv_id: str, session_id: str, text: str, *, minutes_ago: int, taken: bool) -> FlowMessage:
    fm = _turn(conv_id, session_id, "prompt", text)
    fm.created_date = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    fm.prompt_auto_handled = taken
    await fm.save(notify=False)
    return fm


def _ran(worker: dict) -> list[str]:
    """This test's prompts in the order they reached the worker (another test's session may be drained too)."""
    ours = ("prompt-zero", "prompt-one", "prompt-two")
    return [text for prompt in worker["prompts"] for text in ours if text in prompt]


async def test_signing_in_runs_the_interrupted_prompt_first_and_each_prompt_once(
    bootstrapped_client, user, fake_worker, sign_in  # noqa: F811
):
    conv_id = await make_conversation(bootstrapped_client)
    rws = await make_session(conv_id, S.RUNNING.value, host_user_id=ALICE)
    await _prompt(conv_id, rws.id, "prompt-one", minutes_ago=3, taken=True)  # its turn died with the process
    await _prompt(conv_id, rws.id, "prompt-two", minutes_ago=2, taken=False)

    await ep.recover_interrupted_sessions()  # startup, signed out
    assert _ran(fake_worker) == []

    await sign_in()
    await _drained()
    assert _ran(fake_worker) == ["prompt-one", "prompt-two"]

    await sign_in()
    await _drained()
    assert _ran(fake_worker) == ["prompt-one", "prompt-two"]
    assert (await RemoteWorkerSession.get_one({"id": rws.id})).status == S.IDLE.value


async def test_signing_in_while_a_prompt_runs_does_not_run_it_again(
    bootstrapped_client, user, fake_worker, sign_in, monkeypatch  # noqa: F811
):
    started, finish = asyncio.Event(), asyncio.Event()
    prompt = AgenticProcess.prompt

    async def long_prompt(self, text, *args, **kwargs):
        started.set()
        await finish.wait()
        return await prompt(self, text, *args, **kwargs)

    monkeypatch.setattr(AgenticProcess, "prompt", long_prompt)
    await sign_in()
    conv_id = await make_conversation(bootstrapped_client)
    rws = await make_session(conv_id, S.IDLE.value, host_user_id=ALICE)
    fm = await _prompt(conv_id, rws.id, "prompt-one", minutes_ago=1, taken=False)
    turn = asyncio.create_task(ep.process_inbound_prompt(fm.id, conv_id))
    await started.wait()

    await sign_in()
    await sign_in()
    assert (await FlowMessage.get_one({"id": fm.id})).prompt_auto_handled is True

    finish.set()
    await turn
    await _drained()
    assert _ran(fake_worker) == ["prompt-one"]


async def test_two_recoveries_in_a_row_give_back_only_the_prompt_that_died(
    bootstrapped_client, user, fake_worker  # noqa: F811
):
    conv_id = await make_conversation(bootstrapped_client)
    rws = await make_session(conv_id, S.RUNNING.value)
    failed = await _prompt(conv_id, rws.id, "prompt-zero", minutes_ago=5, taken=True)  # failed earlier: no answer
    died = await _prompt(conv_id, rws.id, "prompt-one", minutes_ago=3, taken=True)

    await ep.release_interrupted_turns()
    await ep.release_interrupted_turns()

    taken = [(await FlowMessage.get_one({"id": fm.id})).prompt_auto_handled for fm in (failed, died)]
    assert taken == [True, False]
