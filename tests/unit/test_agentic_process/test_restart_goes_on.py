"""After a restart a process gets the new lines of its session only, and still knows what came before them.

A real row, the real subscriber and flush. The restart: the streamer and the per-process state are gone,
the cursor store and the row are not.
"""
from __future__ import annotations

import asyncio
import json
import uuid
import weakref
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess, recap_run
from flow_sdk.builtin.agentic_process import agentic_process as ap_module
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.request_context.execution_context import ExecutionContext
from flow_sdk.transcript_analyzer.counters import ProcessCounters
from flow_sdk.transcript_analyzer.recap import recap_digest
from flow_sdk.transcript_analyzer.transcript import AgentTranscriptFile
from flow_sdk.transcript_streamer.cursors import TranscriptCursorStore
from flow_sdk.transcript_streamer.registry import transcript_streamer_registry
from tests.utils.session_status import set_status

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)

_CWD = "/tmp/flowpad-restart-goes-on"
_PLAN, _DOC = f"{_CWD}/plans/plan.md", f"{_CWD}/doc.md"


def _append(path: Path, session_id: str, *rows: dict) -> None:
    with path.open("a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps({"sessionId": session_id, "cwd": _CWD, "uuid": str(uuid.uuid4()),
                                "timestamp": "2026-12-22T00:00:00.000Z", **row}) + "\n")


def _said(block: dict) -> dict:
    return {"type": "assistant", "message": {"id": str(uuid.uuid4()), "role": "assistant", "content": [block],
                                             "usage": {"input_tokens": 1, "output_tokens": 2}}}


def _called(tool: str, **arguments) -> dict:
    return _said({"type": "tool_use", "id": str(uuid.uuid4()), "name": tool, "input": arguments})


def _parses(monkeypatch) -> list[weakref.ref]:
    """Every transcript parsed from here on, not kept alive by being listed."""
    parsed, init = [], AgentTranscriptFile.__init__

    def listed(self, *args, **kwargs) -> None:
        parsed.append(weakref.ref(self))
        init(self, *args, **kwargs)

    monkeypatch.setattr(AgentTranscriptFile, "__init__", listed)
    return parsed


@pytest.mark.asyncio
@pytest.mark.parametrize("said, fills_a_recap", [("still working on it " * 4, True), ("ok", False)], ids=["long", "short"])
async def test_a_process_goes_on_after_a_restart(initialize_test_db, tmp_path, monkeypatch, said, fills_a_recap) -> None:
    monkeypatch.setattr(AgenticProcess, "_DEBOUNCE_SECONDS", 0)
    monkeypatch.setattr(AgenticProcess, "_schedule_reindex_paths", lambda *_a, **_k: None)
    process_entries, may_go_on = AgenticProcess._process_transcript_entries, asyncio.Event()

    async def held(self, entries) -> None:
        await may_go_on.wait()
        await process_entries(self, entries)

    monkeypatch.setattr(AgenticProcess, "_process_transcript_entries", held)
    registry, store, given, plans = transcript_streamer_registry, tmp_path / "cursors.json", [], []
    monkeypatch.setattr(registry, "_cursors", TranscriptCursorStore(store))

    async def listen(_session_id, _path, entries) -> None:
        given.append(len(entries))

    async def plan_created(_self, _entry, plan_file_path=None) -> None:
        plans.append(plan_file_path)

    monkeypatch.setattr(AgenticProcess, "on_plan_created", plan_created)

    session_id = str(uuid.uuid4())
    path = get_instance_settings().claude_projects_dir / _CWD.replace("/", "-") / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    _append(path, session_id, {"type": "user", "message": {"role": "user", "content": "go"}},
            {"type": "attachment", "attachment": {"type": "plan_mode", "planFilePath": _PLAN}},
            _called("TodoWrite", todos=[{"content": "test it", "status": "pending"}]),
            _called("Write", file_path=_DOC, content="x"),
            *[_said({"type": "text", "text": said}) for _ in range(300)])
    process = AgenticProcess(id=str(uuid.uuid4()), session_id=session_id, worker_type=WorkerType.CLAUDE_CODE)
    set_status(process, ss.READY)
    process.pty_mode = True
    await process.save(notify=False)
    key = str(process.id)

    stop_listening = registry.subscribe("listener", listen)
    try:
        await registry.notify_change(path)
        await registry.flush_cursors()
        assert not store.exists(), "saved while the process still works on the entries"
        may_go_on.set()
        await ap_module._DEBOUNCE_TASKS[key]
        await registry.flush_cursors()

        registry.remove_by_path(path)
        ap_module._release_process_transcript_state(process)
        monkeypatch.setattr(registry, "_cursors", TranscriptCursorStore(store))
        _append(path, session_id, _called("ExitPlanMode", plan="# Plan"))
        await registry.notify_change(path)
        assert given[1:] == [3], "one line: a call and its two usage rows"
        await ap_module._DEBOUNCE_TASKS[key]

        fresh = await AgenticProcess.get_by_id(key)
        whole = AgentTranscriptFile("claude", path)
        assert plans == [_PLAN], "the plan was announced before the restart"
        assert fresh.status_report["counters"] == ProcessCounters.from_transcript(whole).model_dump()
        assert fresh.status_report["focused_asset"]["ref_value"] == _DOC
        assert fresh._collect_touched_from_transcript_tail() == [], "indexed before the restart"
        assert ap_module._REINDEX_WATERMARKS[key] == len(whole.entries)
        await _asked(fresh, "plan")
        parsed = _parses(monkeypatch)
        assert await recap_run._digest(fresh) == recap_digest(whole)
        assert (not parsed) is fills_a_recap, "read whole only when it must"
        assert len((await fresh._caught_up_transcript()).entries) == len(whole.entries)
    finally:
        stop_listening()
        registry.remove_by_path(path)
        ap_module._release_process_transcript_state(process)


async def _asked(process: AgenticProcess, sub_path: str) -> dict:
    """What the ``transcript/<sub_path>`` route answers."""
    async with ExecutionContext.create() as context:
        context.request_info.sub_path = sub_path
        return (await process.transcript_action()).data


@pytest.mark.asyncio
@pytest.mark.parametrize("streamed", [True, False])
@pytest.mark.parametrize("last_turn", [3, 300])
async def test_a_reader_of_an_old_session_leaves_no_parsed_copy_of_it(
    initialize_test_db, tmp_path, monkeypatch, streamed, last_turn
) -> None:
    """A parsed session is several times its file, and every session opened as a terminal is asked for its
    prompts. The answers are those of the whole file, also when the last turn began before the saved place."""
    registry = transcript_streamer_registry

    async def own(*_delivery) -> bool:
        return True

    monkeypatch.setattr(registry, "_subscribers", {"owner": own})
    monkeypatch.setattr(registry, "_cursors", TranscriptCursorStore(tmp_path / "cursors.json"))
    session_id = str(uuid.uuid4())
    path = get_instance_settings().claude_projects_dir / _CWD.replace("/", "-") / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    for turn, rows in enumerate([150, 150, last_turn]):
        _append(path, session_id, {"type": "user", "message": {"role": "user", "content": f"prompt {turn}"}},
                *[_said({"type": "text", "text": f"said {n}"}) for n in range(rows)])
    process = AgenticProcess(id=str(uuid.uuid4()), session_id=session_id, worker_type=WorkerType.CLAUDE_CODE)
    try:
        if streamed:
            await registry.notify_change(path)
            await registry.flush_cursors()
            registry.remove_by_path(path)
            await registry.notify_change(path)
            assert registry.get_streamer_by_path(path).transcript.before.offset, "taken up near its end"

        parsed = _parses(monkeypatch)
        first, second, _plan = await asyncio.gather(*(_asked(process, sub) for sub in ("prompts", "prompts", "plan")))
        assert [p["text"] for p in first["prompts"]] == ["prompt 0", "prompt 1", "prompt 2"]
        assert second == first
        assert len(parsed) == (1 if streamed else 2), "equal questions at once share one read"
        assert await _asked(process, "prompts") == first
        assert len(parsed) == (1 if streamed else 3), "the early prompts are read once"

        before = len(parsed)
        answer = await ap_module.build_run_result(process)
        assert answer.text == "\n\n".join(f"said {n}" for n in range(last_turn))
        assert len(parsed) - before == (0 if streamed and last_turn == 3 else 1)
        await asyncio.sleep(0)  # the loop lets go of the last answer at its next step
        assert [copy for copy in parsed if copy() is not None] == []
    finally:
        registry.remove_by_path(path)
