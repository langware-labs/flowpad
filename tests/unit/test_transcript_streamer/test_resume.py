"""A streamer that is built again goes on where the last one stood.

Real store files, real registry, real tmp JSONL files. A restart is a new registry over the same store.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from flow_sdk.transcript_analyzer.counters import ProcessCounters
from flow_sdk.transcript_analyzer.parsers.claude import ClaudeParser
from flow_sdk.transcript_analyzer.transcript import AgentTranscriptFile
from flow_sdk.transcript_streamer.cursors import TranscriptCursorStore
from flow_sdk.transcript_streamer.registry import TranscriptStreamerRegistry

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)

_TURNS = 120  # five lines each


def _turn(n: int) -> list[str]:
    """A prompt, one message in two rows whose usage grows, its call and the call's result."""
    def row(kind: str, uid: str, **message) -> str:
        return json.dumps({"type": kind, "sessionId": "s1", "uuid": f"{uid}-{n}",
                           "timestamp": "2026-12-22T00:00:00.000Z", "message": message}) + "\n"

    def said(uid: str, block: dict, output: int) -> str:
        return row("assistant", uid, id=f"msg-{n}", role="assistant", content=[block],
                   usage={"input_tokens": 3, "output_tokens": output})

    return [
        row("user", "ask", role="user", content=f"prompt {n}"),
        said("say", {"type": "text", "text": f"answer {n}"}, 5),
        said("call", {"type": "tool_use", "id": f"tool-{n}", "name": "Bash", "input": {"command": "ls"}}, 9 + n),
        row("user", "result", role="user", content=[{"type": "tool_result", "tool_use_id": f"tool-{n}", "content": "ok"}]),
        said("end", {"type": "text", "text": "done"}, 20 + n),
    ]


_LINES = [line for n in range(_TURNS) for line in _turn(n)]


def _session(tmp_path: Path, lines: int = len(_LINES)) -> Path:
    path = tmp_path / ".claude" / "projects" / "cwd" / "s1.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(_LINES[:lines]), encoding="utf-8")
    return path


def _server(tmp_path: Path) -> tuple[TranscriptStreamerRegistry, list]:
    """A registry whose one subscriber owns every session, and what that owner was given."""
    registry, given = TranscriptStreamerRegistry(), []
    registry.configure_cursors(tmp_path / "cursors.json")

    async def take(_session_id, _path, entries) -> bool:
        given.extend(entries)
        return True

    registry.subscribe("owner", take)
    return registry, given


@pytest.mark.asyncio
@pytest.mark.parametrize("again", ["restart", "idle"])
@pytest.mark.parametrize("stood", [len(_LINES) - 5, len(_LINES) - 4, len(_LINES) - 2, 40])
async def test_only_the_new_lines_are_read_and_delivered(tmp_path, monkeypatch, again, stood) -> None:
    """Also where a message or a call is open at that place."""
    path = _session(tmp_path, stood)
    registry, given = _server(tmp_path)
    await registry.notify_change(path)
    await registry.flush_cursors()
    seen = len(given)
    path = _session(tmp_path)
    if again == "restart":
        registry, given = _server(tmp_path)
        seen = 0
    else:
        assert registry._evict_idle(ttl=-1) == 1

    fed = []
    feed_line = AgentTranscriptFile._feed_line
    monkeypatch.setattr(AgentTranscriptFile, "_feed_line", lambda self, raw: (fed.append(raw), feed_line(self, raw)))
    await registry.notify_change(path)
    monkeypatch.undo()

    live = AgentTranscriptFile("claude", _session(tmp_path, stood))
    live.parse_delta()
    _session(tmp_path)
    assert [e.to_dict() for e in given[seen:]] == [e.to_dict() for e in live.parse_delta()]
    assert len(fed) - (len(_LINES) - stood) < 250, "it read more than the last lines again"
    streamer = registry.get_streamer_by_path(path)
    assert ProcessCounters.from_transcript(streamer.transcript) == ProcessCounters.from_transcript(live)
    assert [e.id for e in (await streamer.whole()).entries] == [e.id for e in live.entries]


@pytest.mark.asyncio
async def test_what_the_owner_still_works_on_comes_again_after_a_crash(tmp_path) -> None:
    """And no more than that, though the owner is at work each time the cursors are saved."""
    registry, _ = _server(tmp_path)
    for lines in (len(_LINES) - 10, len(_LINES) - 5, len(_LINES)):
        path = _session(tmp_path, lines)
        await registry.notify_change(path)
        streamer = registry.get_streamer_by_path(path)
        streamer.working = lambda: True
        await registry.flush_cursors()
        streamer.working = lambda: False
    assert not registry.needs_catch_up(path), "a scan would deliver it twice"
    assert registry._evict_idle(ttl=-1) == 1
    await registry.flush_cursors()

    registry, given = _server(tmp_path)
    assert registry.needs_catch_up(path)
    await registry.notify_change(path)
    assert [e.id for e in given][0] == f"ask-{_TURNS - 1}"


@pytest.mark.asyncio
async def test_two_scans_at_one_file_keep_its_streamer(tmp_path) -> None:
    """The full scan has nothing left to deliver then; that does not mean nobody owns the session."""
    for _ in range(8):  # which of the two is first is chance
        path = _session(tmp_path, len(_LINES) - 5)
        registry, given = _server(tmp_path)
        await asyncio.gather(registry.notify_change(path), registry.catch_up(path))
        seen = len(given)
        await registry.notify_change(_session(tmp_path))
        assert given[seen].id == f"ask-{_TURNS - 1}"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["other content", "shorter", "parser fails there"])
async def test_a_checkpoint_that_does_not_fit_costs_one_whole_read(tmp_path, monkeypatch, change) -> None:
    """It outlives every restart, so it must never keep the session from being read."""
    path = _session(tmp_path)
    registry, _ = _server(tmp_path)
    await registry.notify_change(path)
    await registry.flush_cursors()
    if change == "parser fails there":
        feed, begun = ClaudeParser.feed, set()

        def only_from_the_first_line(self, raw, line_index):
            if line_index and self not in begun:
                raise KeyError("header")
            begun.add(self)
            return feed(self, raw, line_index)

        monkeypatch.setattr(ClaudeParser, "feed", only_from_the_first_line)
    else:
        lines = _LINES if change == "other content" else _LINES[:30]
        path.write_text("".join(lines).replace("answer", "ANSWER"), encoding="utf-8")

    registry, given = _server(tmp_path)
    await registry.notify_change(path)
    assert given and given[0].id == "ask-0"
    assert len(given) == len(AgentTranscriptFile("claude", path).entries)


def test_rows_of_deleted_files_go_but_not_those_of_a_missing_folder(tmp_path: Path) -> None:
    here, away = tmp_path / "here", tmp_path / "away"
    here.mkdir()
    kept = here / "kept.jsonl"
    kept.write_text("x\n", encoding="utf-8")
    store = TranscriptCursorStore(tmp_path / "cursors.json")
    for path in (kept, here / "deleted.jsonl", away / "s.jsonl"):
        store.update(path, size=2, mtime_ns=1)

    store.drop_deleted([here, away])
    store.flush()
    assert set(json.loads((tmp_path / "cursors.json").read_text())) == {str(kept), str(away / "s.jsonl")}
