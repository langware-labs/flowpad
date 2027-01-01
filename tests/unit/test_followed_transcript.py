"""Following a turn reads what the transcript gained, not the whole session again."""

import json

import pytest

from flow_sdk.transcript_analyzer import AgentTranscriptFile
from flow_sdk.transcript_analyzer.follow import FollowedTranscript
from flow_sdk.transcript_analyzer.formats import TranscriptFormat


def _line(n: int, worker: str = "claude") -> str:
    if worker == "codex":
        item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": f"prompt {n}"}]}
        return json.dumps({"timestamp": "2026-12-28T10:00:00Z", "type": "response_item", "payload": item}) + "\n"
    if worker == "copilot":
        return json.dumps({"type": "user.message", "id": f"u{n}", "data": {"content": f"prompt {n}"}}) + "\n"
    message = {"role": "user", "content": f"prompt {n}"}
    return json.dumps({"type": "user", "uuid": f"u{n}", "sessionId": "s", "message": message}) + "\n"


@pytest.fixture
def whole_reads(monkeypatch):
    reads = []
    init = AgentTranscriptFile.__init__
    monkeypatch.setattr(AgentTranscriptFile, "__init__", lambda self, *a, **k: (reads.append(1), init(self, *a, **k))[1])
    return reads


@pytest.mark.parametrize(
    "worker, form, derived, expected_reads",
    [
        ("claude", None, False, 1),
        ("codex", TranscriptFormat.CODEX_ROLLOUT, False, 1),
        ("copilot", TranscriptFormat.COPILOT_EVENTS, False, 3),  # it rewrites its file
        ("claude", None, True, 3),
    ],
)
async def test_a_growing_transcript_is_read_whole_once_and_a_rebuilt_one_after_each_change(
    tmp_path, whole_reads, worker, form, derived, expected_reads
):
    path = tmp_path / "s.jsonl"
    followed, counts = FollowedTranscript(worker), []
    for n in range(3):
        with path.open("a") as f:
            f.write(_line(n, worker))
        for _ in range(2):  # the second time nothing changed
            counts.append(len(await followed.entries(path, form, derived=derived)))
    assert counts == [1, 1, 2, 2, 3, 3]
    assert len(whole_reads) == expected_reads


async def test_a_replaced_file_is_read_from_its_start(tmp_path):
    path, other = tmp_path / "s.jsonl", tmp_path / "new.jsonl"
    path.write_text(_line(0))
    followed = FollowedTranscript("claude")
    await followed.entries(path, None)
    other.write_text("".join(_line(n) for n in range(5, 9)))
    other.replace(path)
    assert [e.text for e in await followed.entries(path, None)] == [f"prompt {n}" for n in range(5, 9)]
