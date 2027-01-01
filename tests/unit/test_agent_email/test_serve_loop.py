"""Which channels a deployment answers, and the supervisor that keeps each running deployment's process up.

An agent answers a channel from exactly one place: the source's ``answer_place`` names it, and a
source that names none is the agent's project deployment here, whose main agent it is. A running local deployment is a process (``builtin/agent_loop``);
the ``AgentServer`` starts it, adopts it alive after a restart, and stops it when the deployment
stops serving or its agent is switched off. The process itself is faked here
(``deployment_process.start/alive/stop``); ``tests/long_tests/test_local_deployment_process.py``
runs real ones.
"""

from __future__ import annotations

import uuid

import pytest

from flow_sdk.builtin import deployment_process
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agent_serve import AgentServer, answered_sources, polled_by_a_deployment
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.deployment import Deployment

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval


async def _project_id() -> str:
    """A project for the agent: a deployment places a project, its agent the main one."""
    import tempfile
    from pathlib import Path

    from tests.unit.agent._seed import seed_project

    return str((await seed_project(Path(tempfile.mkdtemp()) / "proj")).id)


async def _agent() -> Agent:
    agent = Agent(name=f"served-{uuid.uuid4().hex[:8]}", worker_type="claude", project_id=await _project_id())
    await agent.save()
    return agent


async def _channel(agent: Agent, *, answer_place: str | None = None) -> DataSource:
    """A Slack channel the agent owns — a message source (its driver sends), and an agent may hold many."""
    channel_id = f"C{uuid.uuid4().hex[:10].upper()}"
    source = DataSource(
        name=f"slack {channel_id}",
        provider="slack",
        channel="slack",
        config={"channel": {"id": channel_id, "name": channel_id.lower()}},
        owner=agent.typeid,
        answer_place=answer_place,
    )
    await source.save()
    return source


def _ids(sources) -> set[str]:
    return {str(s.id) for s in sources}


async def test_a_source_is_answered_where_its_answer_place_says(mail_db):
    agent = await _agent()
    here = await agent.local_deployment()
    anywhere = await _channel(agent)
    pinned_here = await _channel(agent, answer_place=here.id)
    elsewhere = await _channel(agent, answer_place=str(uuid.uuid4()))

    served = _ids(await answered_sources(agent, here))

    assert {str(anywhere.id), str(pinned_here.id)} <= served
    assert str(elsewhere.id) not in served


async def test_running_an_agent_here_again_is_the_same_deployment(mail_db):
    """One local deployment per agent: running it again starts the same one, never a second."""
    agent = await _agent()
    first = await agent.run_locally()
    second = await agent.run_locally()
    unplaced = await _channel(agent)

    assert first.id == second.id
    assert [d.id for d in await agent.deployments() if d.target.provider == "local"] == [first.id]
    assert str(unplaced.id) in _ids(await answered_sources(agent, first))


@pytest.fixture
def processes(monkeypatch):
    """The deployment process faked: ``alive`` is whatever ``start`` started and ``stop`` did not stop."""
    running: dict[str, int] = {}
    started: list[str] = []

    async def start(deployment):
        started.append(str(deployment.id))
        running[str(deployment.id)] = len(started)
        return {deployment_process.SHELL_LABEL: f"shell-{len(started)}"}

    def alive(deployment):
        return str(deployment.id) in running

    def stop(deployment):
        running.pop(str(deployment.id), None)
        return True

    monkeypatch.setattr(deployment_process, "start", start)
    monkeypatch.setattr(deployment_process, "alive", alive)
    monkeypatch.setattr(deployment_process, "stop", stop)
    return running, started


async def test_a_running_deployment_gets_its_process_once(mail_db, processes):
    running, started = processes
    agent = await _agent()
    deployment = await agent.run_locally()
    server = AgentServer()

    await server.reconcile()
    await server.reconcile()  # alive: kept, never a twin

    assert started == [str(deployment.id)] and server.running() == {str(deployment.id)}
    assert deployment_process.shell_id_of(await Deployment.get_by_id(deployment.id)) == "shell-1", (
        "its terminal is recorded"
    )


async def test_a_process_left_by_a_previous_app_is_adopted_not_doubled(mail_db, processes):
    running, started = processes
    agent = await _agent()
    deployment = await agent.run_locally()
    running[str(deployment.id)] = 99  # alive before this server existed

    server = AgentServer()
    await server.reconcile()

    assert started == [] and server.running() == {str(deployment.id)}


async def test_a_process_that_died_is_started_again(mail_db, processes):
    running, started = processes
    agent = await _agent()
    deployment = await agent.run_locally()
    server = AgentServer()
    await server.reconcile()

    running.clear()  # it died on its own
    await server.reconcile()

    assert started == [str(deployment.id), str(deployment.id)]


async def test_a_deployment_in_standby_is_neither_cut_off_nor_started_until_it_is_over(
    mail_db, processes, tmp_path, monkeypatch
):
    monkeypatch.setattr(deployment_process, "_home", lambda: tmp_path)
    running, started = processes
    agent = await _agent()
    deployment = await agent.run_locally()
    own, server = str(deployment.id), AgentServer()
    await server.reconcile()

    deployment_process.enter_standby(own)
    await server.reconcile()
    assert own in running, "the answer it is giving is let finish"
    running.clear()  # its loop ended by itself
    await server.reconcile()
    assert started == [own]

    deployment_process.leave_standby(own)
    await server.reconcile()
    assert started == [own, own]


async def test_a_standby_nobody_ended_is_over_by_itself(tmp_path, monkeypatch):
    monkeypatch.setattr(deployment_process, "_home", lambda: tmp_path)
    deployment_process.enter_standby("d")
    assert deployment_process.in_standby("d")
    monkeypatch.setattr(deployment_process, "STANDBY_SECONDS", 0)
    assert not deployment_process.in_standby("d")


async def test_stopping_serving_or_switching_the_agent_off_stops_the_process(mail_db, processes):
    running, _started = processes
    agent, other = await _agent(), await _agent()
    first = await agent.run_locally()
    second = await other.run_locally()
    server = AgentServer()
    await server.reconcile()
    assert set(running) == {str(first.id), str(second.id)}

    first.serving = False
    await first.save()
    await server.reconcile()
    assert set(running) == {str(second.id)}

    other.enabled = False
    await other.save()
    await server.reconcile()
    assert running == {} and server.running() == set()


async def test_a_placement_that_does_not_run_gets_no_process(mail_db, processes):
    """``local_deployment()`` is where processes are spawned through; it runs no loop of its own."""
    _running, started = processes
    agent = await _agent()
    await agent.local_deployment()
    await _channel(agent)

    await AgentServer().reconcile()

    assert started == []


async def test_in_the_test_tier_no_process_is_started_but_the_chat_is_made(mail_db, processes):
    from flow_sdk.builtin.service_endpoint import ServiceEndpoint

    _running, started = processes
    agent = await _agent()
    deployment = await agent.deploy("local")
    deployment.serving = True
    await deployment.save()

    await AgentServer(run_processes=False).reconcile()

    assert started == []
    assert await ServiceEndpoint.find_existing(str(deployment.typeid), "chat") is not None


async def test_the_app_does_not_poll_what_a_running_deployment_polls(mail_db, processes):
    running, _started = processes
    agent = await _agent()
    deployment = await agent.run_locally()
    mine = await _channel(agent)
    other_agent = await _agent()
    theirs = await _channel(other_agent)

    # Its process is not up yet (a woken machine boots with mail waiting): the app still leaves the channel to it --
    # the app only records a message, so one it took now would never be answered.
    assert await polled_by_a_deployment([mine, theirs]) == {str(mine.id)}, "serving, process not up: left to it"
    running[str(deployment.id)] = 1
    assert await polled_by_a_deployment([mine, theirs]) == {str(mine.id)}
    deployment.serving = False
    await deployment.save()
    assert await polled_by_a_deployment([mine, theirs]) == set(), "not serving here: the app polls it"


async def test_a_deployment_process_polls_the_channels_the_app_leaves_to_it(mail_db, processes, monkeypatch):
    """The app leaves a running deployment's channels to its process — so that process must not
    count ITSELF as the one holding them, or nobody polls them."""
    from flow_sdk.builtin.data_source import SourceStatus
    from flow_sdk.ingest import poller

    running, _started = processes
    agent = await _agent()
    deployment = await agent.run_locally()
    mine = await _channel(agent)
    mine.status = SourceStatus.ACTIVE.value
    await mine.save()
    other = await _channel(await _agent())
    other.status = SourceStatus.ACTIVE.value
    await other.save()
    running[str(deployment.id)] = 1
    assert await polled_by_a_deployment([mine]) == {str(mine.id)}, "the app leaves it to the process"

    monkeypatch.setenv(deployment_process.DEPLOYMENT_ENV, str(deployment.id))  # inside that process
    assert await polled_by_a_deployment([mine]) == set()
    spawned = []
    try:
        dispatched = await poller.dispatch_due_sources(
            spawn=lambda poll: spawned.append(poll.close()), only={str(mine.id)}
        )
    finally:
        for source_id in (str(mine.id), str(other.id)):
            poller._inflight.discard(source_id)
    assert dispatched == [str(mine.id)], "its own channel is polled there, and nothing else"
