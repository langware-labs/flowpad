"""Steering a ticket's agent: one admin turn, a status back and never the agent's words, the reply mode decides the send.

``steer`` (run for what the serve loop pulls) runs over fakes for the engine and the
channel: no database, no worker. The local ``steer`` action and ``flow agent steer`` only relay to the hub.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from flow_sdk.builtin import agent_serve as serve
from flow_sdk.builtin import agent_steer
from flow_sdk.schema.data_spec.steer_run_spec import SteerRun, SteerStatus
from flow_sdk.schema.runtime_limits import UNATTENDED_TURN_CAP
from flow_sdk.sources.families import MessageChannel
from flow_sdk.sources.testing.capabilities import no_capabilities

RUN = SteerRun(agent_id="agent-a1", conversation_id="ticket-1", message_id="steer-1", text="Ask Dana for the logs")
ANSWER = "Could you send me the logs from the failing screen?"


class _Desk(MessageChannel):
    capabilities = no_capabilities()
    default_reply_mode = "auto"


#: The reply mode of the agent being steered.
_MODE: dict = {}


class _Process:
    def __init__(self, count=0):
        self.context_data = {serve.UNATTENDED: count} if count else {}
        self.id = "p1"
        self.target_typeid_str = "conversation-ticket-1"

    async def save(self):
        return None


class _Engine:
    """Stands in for ``TurnEngine``: records the turns it is asked to run and answers as programmed."""

    ap = _Process()
    result = SimpleNamespace(ok=True, text=ANSWER, ran=True, busy=False, detail="")
    turns: list = []

    def __init__(self, agent, deployment):
        self.agent, self.deployment = agent, None

    async def find_process(self, session):
        return type(self).ap

    async def run(self, turn, *, process=None):
        type(self).turns.append(turn)
        return type(self).result


@pytest.fixture
def rig(monkeypatch):
    from flow_sdk.builtin import data_driver

    state = SimpleNamespace(attended=False, silenced=False, sent=[], drafts=[])
    _MODE.clear()
    _Engine.ap, _Engine.turns = _Process(), []
    _Engine.result = SimpleNamespace(ok=True, text=ANSWER, ran=True, busy=False, detail="")

    async def attendance(source, conversation):
        assert conversation == "ticket-1", "asked about the ticket by its id"
        return state.attended

    class Driver:
        async def send(self, row, **kw):
            state.sent.append(kw)

        async def hand_to_team(self, row, conversation, text):
            state.drafts.append((conversation, text))

    async def silenced(source, conversation):
        return state.silenced

    monkeypatch.setattr(serve, "TurnEngine", _Engine)
    monkeypatch.setattr(serve, "driver_class", lambda source: _Desk)
    monkeypatch.setattr(serve, "attendance_of", attendance)
    monkeypatch.setattr(serve, "silenced_on", silenced)
    monkeypatch.setattr(data_driver.DataDriver, "loaded", classmethod(lambda cls, name: Driver()))
    return state


def _steer():
    agent = SimpleNamespace(id="a1", typeid="agent-a1", name="support", reply_mode=_MODE.get("mode"))
    source = SimpleNamespace(id="s1", provider="desk")
    return asyncio.run(agent_steer.steer(RUN, agent, SimpleNamespace(id="d1"), source))


def test_a_steer_runs_one_admin_turn_and_sends_its_text_while_the_agent_is_alone(rig):
    outcome = _steer()
    assert outcome.status is SteerStatus.RAN
    (turn,) = _Engine.turns
    assert turn.author is serve.TurnAuthor.ADMIN and turn.key == "steer-1" and turn.body.startswith(serve.ADMIN_HEADER)
    assert rig.sent == [{"thread_key": "ticket-1", "to": "ticket-1", "text": ANSWER}]
    assert ANSWER not in outcome.model_dump_json(), "the agent's words never come back through a steer"
    assert serve.unattended_turns(_Engine.ap) == 1


def test_a_steer_whose_agent_sent_the_customer_itself_sends_nothing_more(rig, monkeypatch):
    async def run(self, turn, *, process=None):
        serve.note_agent_said(RUN.conversation_id)
        return type(self).result

    monkeypatch.setattr(_Engine, "run", run)
    assert _steer().status is SteerStatus.RAN and rig.sent == []


def test_once_a_person_attends_the_reply_is_held_and_goes_to_the_team_as_a_draft(rig):
    rig.attended = True
    outcome = _steer()
    assert outcome.status is SteerStatus.HELD and ANSWER not in outcome.model_dump_json()
    assert len(_Engine.turns) == 1 and rig.sent == [] and rig.drafts == [("ticket-1", ANSWER)]


def test_a_steer_on_a_ticket_whose_assistant_is_disabled_runs_nothing(rig):
    rig.attended = rig.silenced = True
    assert _steer().status is SteerStatus.HELD
    assert _Engine.turns == [] and rig.sent == [] and rig.drafts == []


def test_the_reply_mode_decides_whatever_the_channel_default_is(rig):
    _MODE["mode"] = "never"
    assert _steer().status is SteerStatus.HELD and rig.sent == []


def test_a_redelivered_steer_is_answered_from_the_record_and_sends_nothing_again(rig):
    _Engine.result = SimpleNamespace(ok=True, text=ANSWER, ran=False, busy=False, detail="")
    assert _steer().status is SteerStatus.RAN and rig.sent == []


def test_a_busy_session_and_a_failed_turn_are_statuses(rig):
    _Engine.result = SimpleNamespace(ok=False, text="", ran=False, busy=True, detail="")
    assert _steer().status is SteerStatus.BUSY
    _Engine.result = SimpleNamespace(ok=False, text="", ran=True, busy=False, detail="the worker never came up")
    outcome = _steer()
    assert outcome.status is SteerStatus.FAILED and "never came up" in outcome.detail


def test_a_ticket_at_the_unattended_cap_is_not_run(rig):
    _Engine.ap = _Process(UNATTENDED_TURN_CAP)
    assert _steer().status is SteerStatus.CAPPED and _Engine.turns == []


def test_a_steer_is_only_the_hubs_never_answered_here():
    """A process on this machine cannot inject an admin turn: there is no local ``steer`` action and no route that takes
    one, so the request is the hub's (``Hub-Reflect``), which checks the caller and records the steer message before
    the agent pulls it."""
    import flow_sdk.app.actions  # noqa: F401 — registers every action
    from flow_sdk.actions import action
    from flow_sdk.server.app import server

    assert action.get_by_name("steer", "conversation") is None
    assert not [r for r, _kw in server._routers for route in r.routes if "agent-steer" in getattr(route, "path", "")]
