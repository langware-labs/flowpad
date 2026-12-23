"""A desk's support agent speaks to the hub as itself wherever it runs: on a person's computer its source and its
process name the agent, and it pulls the steers the hub cannot push there."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from flow_sdk.builtin import agent_steer
from flow_sdk.builtin.desk_agents import HUB_FIELD_OF_SIDE
from flow_sdk.cloud_client.acting_agent import HEADER, acting_agent, acting_as
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.cloud_client.transport import hub_http
from flow_sdk.ingest import acting_agent as resolving
from flow_sdk.schema.data_spec.helpdesk_agent_spec import HelpdeskAgentSide
from flow_sdk.schema.data_spec.steer_run_spec import SteerOutcome, SteerStatus
from flow_sdk.server.middleware.acting_agent_middleware import ActingAgentMiddleware
from flow_sdk.sources.binding import ActingAgent
from flow_sdk.sources.families import MessageChannel
from flow_sdk.sources.testing.capabilities import no_capabilities
from flow_sdk.sources.hub_conversations import AppHub

pytestmark = [pytest.mark.timeout(30)]  # do not increase timeout without approval

AGENT, IDENTITY, DESK = "a0000000-0000-4000-8000-000000000001", "b0000000-0000-4000-8000-000000000002", "desk-1"


def _speaks(side: HelpdeskAgentSide) -> type:
    """A channel class that speaks as its agent, serving a desk agent of ``side``."""

    class _Speaks(MessageChannel):
        capabilities = no_capabilities(account_key="desk_project_id")
        speaks_as_agent = True
        desk_agent_side = side

    return _Speaks


SPEAKS = _speaks(HelpdeskAgentSide.CUSTOMER)
ROW = SimpleNamespace(owner=f"agent-{AGENT}", config={"desk_project_id": DESK})


@pytest.fixture
def hub(monkeypatch):
    held = {"principal": {"type": "user", "id": "u1"}, "support_agent": AGENT, "internal_agent": None}

    async def call(method, entity_type, entity_id, *a, **k):
        if str(entity_type) == "project":
            return {"helpdesk": {k: held[k] for k in ("support_agent", "internal_agent")}}
        return {"identity_typeid": f"identity-{IDENTITY}"}

    monkeypatch.setattr(HubProxy, "call", call)
    monkeypatch.setattr("flow_sdk.cli.app_config.get_principal", lambda: held["principal"])
    monkeypatch.setattr(resolving, "_RESOLVED", {})
    return held


@pytest.mark.parametrize("side", list(HelpdeskAgentSide))
async def test_a_desks_agent_is_named_on_a_persons_computer(hub, side):
    hub.update({"support_agent": None, "internal_agent": None, HUB_FIELD_OF_SIDE[side]: AGENT})
    assert await resolving.acting_agent_for(ROW, _speaks(side)) == ActingAgent(agent_id=AGENT, identity_id=IDENTITY)


@pytest.mark.parametrize(
    "change",
    [
        {"principal": {"type": "identity", "id": IDENTITY}},  # the agent's own machine: its login already is it
        {"support_agent": "someone-else"},  # the desk does not name this agent
    ],
)
async def test_otherwise_the_source_asks_as_the_login(hub, change):
    hub.update(change)
    assert await resolving.acting_agent_for(ROW, SPEAKS) is None


async def test_until_the_desk_names_the_agent_the_login_is_not_its_account(hub):
    hub["support_agent"] = None  # set up before the desk names it: it reads as the person for now
    assert await resolving.speaks_as_agent_later(ROW, SPEAKS)
    hub["support_agent"] = AGENT
    resolving._RESOLVED.clear()
    assert not await resolving.speaks_as_agent_later(ROW, SPEAKS), "once named, who it reads as is its account"


async def test_the_transport_asks_as_the_agent_and_knows_itself_by_the_identity(monkeypatch):
    asked = []

    async def call(*_a, **_k):
        asked.append(acting_agent())
        return {}

    monkeypatch.setattr(HubProxy, "call", call)
    hub = AppHub(ActingAgent(agent_id=AGENT, identity_id=IDENTITY))
    await hub.get("project", DESK, "helpdesk_conversations")
    await hub.post("conversation", {}, "t1", "pickup")
    await AppHub().get("project", DESK, "helpdesk_conversations")
    assert asked == [AGENT, AGENT, ""] and hub.me() == IDENTITY and acting_agent() == ""


async def test_a_request_to_the_hub_carries_the_name_only_inside_it(monkeypatch):
    sent = []
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200)))

    class Fp:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def _get_client(self):
            return client

    monkeypatch.setattr(hub_http, "_hub_client", Fp)
    with acting_as(AGENT):
        await HubProxy.send("GET", "http://hub.test/api/v1/graph/project")
    await HubProxy.send("GET", "http://hub.test/api/v1/graph/project")
    assert [r.headers.get(HEADER) for r in sent] == [AGENT, None]


async def test_a_command_from_the_agents_process_goes_out_under_its_name(monkeypatch):
    async def of_process(process_id):
        return AGENT if process_id == "the-agents" else ""

    seen = []

    async def app(*_):
        seen.append(acting_agent())

    monkeypatch.setattr(resolving, "acting_agent_of_process", of_process)
    gate = ActingAgentMiddleware(app)
    for headers in ([(b"x-flow-process-id", b"the-agents")], [(b"x-flow-process-id", b"a-persons")], []):
        await gate({"type": "http", "headers": headers}, None, None)
    assert seen == [AGENT, "", ""] and acting_agent() == ""


async def test_pulled_steers_run_on_this_source_and_a_busy_one_stays_queued(monkeypatch):
    queued = [{"message_id": m, "conversation_id": "t1", "text": "ask"} for m in ("ran", "busy", "failed")]
    reported, placed = [], []

    async def queued_steers(_source):
        return queued

    async def report_steer(_source, message_id, status):
        reported.append((message_id, status))

    async def steer(run, agent, deployment, source):
        placed.append((deployment, source))
        return SteerOutcome(status=SteerStatus(run.message_id))

    monkeypatch.setattr(agent_steer, "steer", steer)
    driver = SimpleNamespace(queued_steers=queued_steers, report_steer=report_steer)
    await agent_steer.pull(SimpleNamespace(id=AGENT), "deployment", "source", driver)
    assert reported == [("ran", "ran"), ("failed", "failed")] and set(placed) == {("deployment", "source")}
