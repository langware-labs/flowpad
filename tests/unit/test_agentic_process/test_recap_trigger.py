"""A session that starts to need its person gets its recap; one that stops loses it."""

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess, recap_run, recap_trigger
from flow_sdk.builtin.agentic_process.session_status import StatusEvent
from flow_sdk.schema.data_spec.recap_spec import RecapSpec

RECAP = RecapSpec(summary="Tests pass.", suggestions=[{"label": "Commit it", "description": "Commit the change."}])


class _Writer:
    """Stands in for the recap agent: counts its runs, and answers when released."""

    def __init__(self) -> None:
        self.runs, self.release = 0, asyncio.Event()
        self.release.set()
        self.recap = RECAP

    async def __call__(self, _process, **_known) -> RecapSpec:
        self.runs += 1
        await self.release.wait()
        return self.recap


@pytest.fixture
async def writer(initialize_test_db, monkeypatch):
    fake = _Writer()
    monkeypatch.setattr(recap_trigger, "write_recap", fake)
    monkeypatch.setattr(recap_trigger, "_on", True)
    yield fake
    await recap_trigger.stop()


async def _session() -> AgenticProcess:
    proc = AgenticProcess(id=str(uuid.uuid4()), pty_mode=False, visible=True)
    await proc.save(notify=False)
    return await AgenticProcess.get_by_id(proc.id)


async def _settled() -> None:
    while recap_trigger._RUNS or recap_trigger._CLEARS:
        await asyncio.gather(*(task for _s, task in recap_trigger._RUNS.values()), *recap_trigger._CLEARS,
                             return_exceptions=True)


async def _stored(proc: AgenticProcess) -> dict | None:
    return (await AgenticProcess.get_by_id(proc.id)).recap


@pytest.mark.asyncio
async def test_a_finished_turn_gets_one_recap_and_the_next_turn_clears_it(writer):
    proc = await _session()
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_ENDED)
    await _settled()
    assert await _stored(proc) == RECAP.model_dump(mode="json")
    assert writer.runs == 1

    stale = await AgenticProcess.get_by_id(proc.id)
    stale.recap = None
    stale.name = "a whole-row save from an older copy"
    await stale.save(notify=False)
    assert await _stored(proc) is not None

    await proc.transition(StatusEvent.TURN_STARTED)
    await _settled()
    assert await _stored(proc) is None


@pytest.mark.asyncio
async def test_a_dismiss_clears_the_recap(writer):
    proc = await _session()
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_ENDED)
    await _settled()
    await proc.set_dismissed(True)
    await _settled()
    assert await _stored(proc) is None


@pytest.mark.asyncio
async def test_a_recap_written_for_a_status_the_session_left_is_dropped(writer):
    writer.release.clear()
    proc = await _session()
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_ENDED)
    await asyncio.sleep(0)  # the run starts and waits for its agent
    await proc.transition(StatusEvent.TURN_STARTED)
    writer.release.set()
    await _settled()
    assert await _stored(proc) is None


@pytest.mark.asyncio
async def test_a_start_deletes_the_agents_a_dead_backend_left_and_recaps_what_waits(writer, monkeypatch):
    proc = await _session()
    monkeypatch.setattr(recap_trigger, "_on", False)
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_ENDED)
    left = AgenticProcess(id=str(uuid.uuid4()), pty_mode=False, workdir=str(recap_trigger.runs_root()))
    await left.save(notify=False)

    await recap_trigger.start()
    await _settled()
    assert await AgenticProcess.get_by_id(left.id) is None
    assert await _stored(proc) == RECAP.model_dump(mode="json")


@pytest.mark.asyncio
async def test_a_burst_runs_three_agents_at_a_time(writer):
    writer.release.clear()
    for _ in range(8):
        proc = await _session()
        await proc.transition(StatusEvent.TURN_STARTED)
        await proc.transition(StatusEvent.TURN_ENDED)
    for _ in range(20):
        await asyncio.sleep(0)
    assert writer.runs == recap_trigger.MAX_RUNS
    writer.release.set()
    await _settled()
    assert writer.runs == 8


@pytest.mark.asyncio
async def test_the_agent_that_wrote_a_recap_is_deleted_and_never_listed_under_the_session(initialize_test_db, monkeypatch, tmp_path):
    from flow_sdk.core.compute import process_step
    from flow_sdk.core.compute.process_step import PromptResult

    forgotten, seen = [], {}

    async def launch(**kwargs):
        seen.update(kwargs)
        return PromptResult(text='{"summary": "Tests pass."}', executor="agentic_process-" + str(uuid.uuid4()))

    async def forget(executor):
        forgotten.append(executor)

    monkeypatch.setattr(process_step, "launch_step_process", launch)
    monkeypatch.setattr(recap_run, "forget_agent", forget)
    monkeypatch.setattr(recap_run, "runs_root", lambda: tmp_path / "recap-runs")
    proc = await _session()

    async def digest(_fn):
        return "## Last user request\nrun the tests"

    monkeypatch.setattr(proc, "_read_transcript", digest)

    # Funded by a stored key, not Claude's own sign-in: no agent runs, nothing is spent.
    from flow_sdk.builtin.agentic_process.cli_drivers import llm_source

    async def funded_by(kind):
        return SimpleNamespace(endpoint=SimpleNamespace(kind=kind))

    monkeypatch.setattr(llm_source, "resolve_box_llm_endpoint", lambda _w: funded_by("api_key"))
    with pytest.raises(recap_run.NoRecap):
        await recap_run.write_recap(proc)
    assert not seen
    monkeypatch.setattr(llm_source, "resolve_box_llm_endpoint", lambda _w: funded_by("device"))

    assert (await recap_run.write_recap(proc)).summary == "Tests pass."
    assert len(forgotten) == 1
    assert seen["workdir"] == tmp_path / "recap-runs" and not seen.get("target_typeid_str")

    # The live copy is behind the file: the file is read, and nobody is told it changed.
    file = tmp_path / "t.jsonl"
    file.write_text("x" * 10)
    behind = SimpleNamespace(transcript=SimpleNamespace(_byte_offset=3))
    monkeypatch.setattr(type(proc), "_transcript_streamer", lambda _self: behind)
    monkeypatch.setattr(type(proc), "transcript_path", property(lambda _self: str(file)))
    monkeypatch.setattr(type(proc), "_load_transcript", lambda *_, **__: "the file")
    monkeypatch.setattr(recap_run, "recap_digest", lambda transcript: f"digest of {transcript}")
    await recap_run.write_recap(proc)
    assert "digest of the file" in seen["prompt"]
    monkeypatch.setattr(type(proc), "_transcript_streamer", lambda _self: None)

    # A worker that never started has no transcript: its recap is written from what stopped it.
    async def nothing(_fn):
        return ""

    monkeypatch.setattr(proc, "_read_transcript", nothing)
    with pytest.raises(recap_run.NoRecap):
        await recap_run.write_recap(proc)
    await recap_run.write_recap(proc, status="error.crashed", launch_failure={"detail": "Worker exited 1.5s after launch."})
    assert "Worker exited 1.5s" in seen["prompt"]


async def _timed_out(writer, verdict: str, **more) -> AgenticProcess:
    writer.recap = RecapSpec(summary="Waits on the test run.", verdict=verdict, **more)
    proc = await _session()
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_FAILED, reason="timeout")
    await _settled()
    return await AgenticProcess.get_by_id(proc.id)


@pytest.mark.asyncio
@pytest.mark.parametrize(("verdict", "status", "needs_you"), [
    ("working", "working", False),
    ("done", "ready.done", True),
    ("stuck", "error.turn.timeout", True),
])
async def test_the_recap_of_a_timed_out_turn_decides_where_it_goes(writer, verdict, status, needs_you):
    proc = await _timed_out(writer, verdict, **({"extra_minutes": 7} if verdict == "working" else {}))
    assert (proc.status, proc.needs_you) == (status, needs_you)
    assert recap_trigger.in_grace(str(proc.id)) is (verdict == "working")
    if verdict == "stuck":
        assert proc.recap["verdict"] == "stuck"


@pytest.mark.asyncio
async def test_a_turn_judged_working_too_often_is_stuck(writer):
    writer.recap = RecapSpec(summary="Still running.", verdict="working", extra_minutes=1)
    proc = await _session()
    recap_trigger._EXTENDED[str(proc.id)] = recap_trigger._Extension(recap_trigger.MAX_RECHECKS, 0.0, asyncio.create_task(asyncio.sleep(0)))
    await proc.transition(StatusEvent.TURN_STARTED)
    await proc.transition(StatusEvent.TURN_FAILED, reason="timeout")
    await _settled()
    stored = await AgenticProcess.get_by_id(proc.id)
    assert stored.status == "error.turn.timeout" and stored.recap["verdict"] == "stuck"
