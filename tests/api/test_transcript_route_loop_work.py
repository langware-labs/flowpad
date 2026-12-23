"""Reading a transcript does no per-line work on the event loop, however long the session.

On the Q box one transcript read held the loop for 3.4 s, parsing the file on it
(FLOWPAD-2438). Wall time is flaky on a loaded machine, so this counts the work instead:
lines parsed, entries serialized and values walked by FastAPI's encoder on the loop's
own thread. The counts are the same for a session of 2 lines as for one of 200.
"""

from __future__ import annotations

import json
import sys
import uuid
from collections import Counter
from pathlib import Path
from types import CodeType, FrameType

import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.responses.response import ApiSuccessResponse
from flow_sdk.transcript_analyzer.entry import TranscriptEntry
from flow_sdk.transcript_analyzer.transcript import AgentTranscriptFile

TIMEOUT_SECONDS = 60  # do not increase timeout without approval
SHORT = 2
LONG = 200

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(TIMEOUT_SECONDS)]

_COUNTED: dict[CodeType, str] = {
    AgentTranscriptFile._feed_line.__code__: "lines parsed",
    TranscriptEntry.to_dict.__code__: "entries serialized",
    jsonable_encoder.__code__: "values encoded",
}


def _write_session(lines: int) -> Path:
    """A Claude session of ``lines`` user messages, where the resolver looks for it."""
    session_id = str(uuid.uuid4())
    folder = get_instance_settings().claude_projects_dir / "-loop-work"
    folder.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "type": "user",
            "uuid": f"u{i}",
            "sessionId": session_id,
            "timestamp": "2026-12-22T10:00:00Z",
            "message": {"role": "user", "content": f"שלום {i} 🙂"},
        }
        for i in range(lines)
    ]
    path = folder / f"{session_id}.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


async def _loop_work(client, url: str, path: Path) -> Counter:
    """GET ``url`` and count the per-line work done on this (the event loop's) thread."""
    work: Counter = Counter()

    def count(frame: FrameType, event: str, arg: object) -> None:
        if event == "call" and frame.f_code in _COUNTED:
            work[_COUNTED[frame.f_code]] += 1

    previous = sys.getprofile()
    sys.setprofile(count)  # this thread only
    try:
        response = await client.get(url)
    finally:
        sys.setprofile(previous)

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    entries = [entry.to_dict() for entry in AgentTranscriptFile("claude", path).entries]
    assert entries and data["entries"] == entries
    # The same bytes FastAPI builds from the envelope.
    assert response.content == JSONResponse(ApiSuccessResponse(data=data).model_dump()).body
    return work


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.loop_item_work.rules: FAILING? read this tag's rules first; parse
#       and encode a session in a thread
# flowpad:endcapsule tag
@pytest.mark.parametrize(
    "url",
    ["/api/v1/workers/claude/{path.stem}/transcript", "/api/v1/transcripts/claude?path={path}"],
    ids=["by-session", "by-path"],
)
async def test_a_transcript_read_does_no_per_line_work_on_the_event_loop(bootstrapped_client, url):
    works = []
    for lines in (SHORT, LONG):
        path = _write_session(lines)
        works.append(await _loop_work(bootstrapped_client, url.format(path=path), path))
    short, long = works
    print(f"loop work: {SHORT} lines {dict(short)}, {LONG} lines {dict(long)}")
    assert long["lines parsed"] == long["entries serialized"] == 0, dict(long)
    assert long["values encoded"] == short["values encoded"], (dict(short), dict(long))
