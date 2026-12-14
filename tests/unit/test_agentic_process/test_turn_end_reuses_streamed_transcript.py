"""The turn-end seam and ``transcript/prompts`` must not re-parse a transcript the streamer already holds.

``_collect_touched_from_transcript_tail`` called ``_load_transcript()``, whose
construction eagerly parses the WHOLE JSONL — on the event loop, at every turn
end. Measured on prod 2026-09-20 against the real 80MB session:
``parse_ms=945..1196`` out of a ``ms=947..1198`` block, i.e. ~99% of it, and
``scan_ms=2``. Every live terminal stalls together for that second.

The streamer already owns that exact object for the session: the registry
builds it once OFF-loop (``asyncio.to_thread``) and keeps it current with
``parse_delta``, and the turn-end seam runs inside the dispatch of that very
delta. Reusing it took the turn-end block from 955ms to 0-2ms on the real
transcript, and reverting put it back — the measured on/off switch.

Proxy note: this test asserts the seam REACHES the streamer's object (identity
+ the path guard), not the latency. The latency is not assertable without a
timing bound, which this repo does not allow; it was proven by the toggle above.

No mocks: the streamer is created by the real ``notify_change`` entry point the
FSOp watcher calls, and the AP is re-hydrated by the real subscriber path.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.request_context.execution_context import (
    ExecutionContext,
    get_execution_context,
    set_execution_context,
)
from flow_sdk.transcript_streamer.registry import transcript_streamer_registry
from tests.utils.session_status import set_status

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)

_CWD = "/tmp/flowpad-streamed-transcript"


def _write_session(session_id: str) -> Path:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    env = {"sessionId": session_id, "cwd": _CWD, "version": "2.0.0"}
    proj = get_instance_settings().claude_projects_dir / _CWD.replace("/", "-")
    proj.mkdir(parents=True, exist_ok=True)
    path = proj / f"{session_id}.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in [
        {**env, "type": "user", "uuid": str(uuid.uuid4()), "timestamp": now,
         "message": {"role": "user", "content": "go"}},
        {**env, "type": "assistant", "uuid": str(uuid.uuid4()), "timestamp": now,
         "message": {"role": "assistant", "stop_reason": "end_turn",
                     "content": [{"type": "text", "text": "done"}]}},
    ]) + "\n", encoding="utf-8")
    return path


async def _running_ap(session_id: str) -> AgenticProcess:
    ap = AgenticProcess(id=str(uuid.uuid4()), session_id=session_id,
                        worker_type=WorkerType.CLAUDE_CODE)
    set_status(ap, ss.READY)
    ap.pty_mode = True
    await ap.save(notify=False)
    return ap


@pytest.mark.asyncio
async def test_the_turn_end_seam_reuses_the_streamers_parsed_transcript(
    initialize_test_db,
) -> None:
    session_id = str(uuid.uuid4())
    path = _write_session(session_id)
    ap = await _running_ap(session_id)

    # The FSOp watcher's own entry point: builds the streamer and parses once.
    await transcript_streamer_registry.notify_change(path)
    streamer = transcript_streamer_registry.get_streamer(session_id)
    assert streamer is not None, "the real entry point did not register a streamer"

    # A FRESH AgenticProcess, the way the subscriber hydrates one per event.
    fresh = await AgenticProcess.get_by_id(str(ap.id))
    assert fresh._current_transcript() is streamer.transcript, (
        "the turn-end seam built its own AgentTranscriptFile instead of reusing "
        "the streamer's — that construction is the whole-file eager parse"
    )

    transcript_streamer_registry.remove(session_id)


@pytest.mark.asyncio
async def test_a_process_with_no_streamer_falls_back_to_the_parse(
    initialize_test_db,
) -> None:
    """The common real case: a process restored after a restart, before the
    watcher has delivered its first delta. There is no streamer to reuse, so
    the seam must fall back rather than return an empty touched set."""
    session_id = str(uuid.uuid4())
    _write_session(session_id)
    ap = await _running_ap(session_id)

    assert transcript_streamer_registry.get_streamer(session_id) is None
    fresh = await AgenticProcess.get_by_id(str(ap.id))
    # Falls back to the parse rather than returning nothing, so no turn's
    # files are silently skipped while the streamer is still warming up.
    assert fresh._current_transcript() is not None
    assert fresh._current_transcript() is not fresh._current_transcript()


@pytest.mark.asyncio
async def test_transcript_prompts_reuses_the_streamers_parsed_transcript(
    initialize_test_db, monkeypatch,
) -> None:
    """The terminal asks ``transcript/prompts`` ~1s after every Enter. A fresh
    parse per ask held the loop 0.8-1.6s on a live 135MB prod session (traced
    2026-09-27). The action must answer from the streamer's own object — never a
    whole-file ``_load_transcript`` — yet not from a copy the watcher left BEHIND
    the file: a prompt appended after the streamer's last delta is caught up
    incrementally (new bytes only), through the registry, and is in the answer."""

    def _no_whole_file_parse(self):
        raise AssertionError("transcript/prompts re-parsed the whole transcript")

    monkeypatch.setattr(AgenticProcess, "_load_transcript", _no_whole_file_parse)
    session_id = str(uuid.uuid4())
    path = _write_session(session_id)
    ap = await _running_ap(session_id)
    await transcript_streamer_registry.notify_change(path)
    assert transcript_streamer_registry.get_streamer(session_id) is not None
    try:
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "sessionId": session_id, "cwd": _CWD, "type": "user",
                "uuid": str(uuid.uuid4()), "timestamp": "2026-09-27T00:00:00.000Z",
                "message": {"role": "user", "content": "unseen-by-streamer"},
            }) + "\n")

        fresh = await AgenticProcess.get_by_id(str(ap.id))
        previous = get_execution_context()
        try:
            # The request context the router populates for ``…/transcript/prompts``.
            async with ExecutionContext.create() as context:
                context.request_info.sub_path = "prompts"
                result = await fresh.transcript_action()
        finally:
            set_execution_context(previous)

        prompts = [p["text"] for p in result.data["prompts"]]
        assert prompts == ["go", "unseen-by-streamer"], prompts
        streamed = transcript_streamer_registry.get_streamer(session_id).transcript
        assert any(getattr(e, "text", "") == "unseen-by-streamer" for e in streamed.entries), (
            "the catch-up must advance the streamer's own object, not a side copy"
        )
    finally:
        transcript_streamer_registry.remove(session_id)


@pytest.mark.asyncio
async def test_headless_turn_end_reindexes_a_write_the_streamer_has_not_seen(
    initialize_test_db, monkeypatch,
) -> None:
    """A headless turn ends while the watcher is still behind the file (seen under load in the
    long tier: read 303608 of 309349 bytes). The turn's Write is in those unread bytes, and the
    idle broadcast means no later flush edge rescans them — so the turn end must catch up first."""
    scheduled: list[str] = []
    monkeypatch.setattr(
        AgenticProcess, "_schedule_reindex_paths",
        lambda self, paths, source, sweep_root=None: scheduled.extend(paths),
    )
    session_id = str(uuid.uuid4())
    path = _write_session(session_id)
    ap = await _running_ap(session_id)
    await transcript_streamer_registry.notify_change(path)
    try:
        env = {"sessionId": session_id, "cwd": _CWD, "version": "2.0.0"}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                **env, "type": "assistant", "uuid": str(uuid.uuid4()),
                "timestamp": "2026-12-09T00:00:00.000Z",
                "message": {"role": "assistant", "stop_reason": None, "content": [
                    {"type": "tool_use", "id": "toolu_unseen", "name": "Write",
                     "input": {"file_path": "/tmp/flowpad-unseen.md", "content": "x\n"}},
                ]},
            }) + "\n")

        fresh = await AgenticProcess.get_by_id(str(ap.id))
        await fresh.end_headless_turn("test")
        assert "/tmp/flowpad-unseen.md" in scheduled, scheduled
    finally:
        transcript_streamer_registry.remove(session_id)
