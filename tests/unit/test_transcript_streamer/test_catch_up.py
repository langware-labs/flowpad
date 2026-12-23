"""The full scan finds every change, reads no more than it needs, and releases what nobody reads.

``TranscriptStreamerRegistry.catch_up`` delivers a pending file's entries
and keeps the parsed streamer only when a subscriber claimed the session.
The full scan (``flow_sdk.transcript_streamer.catch_up.full_scan``) enters through
it, so a fresh instance no longer parks a parsed copy of every transcript on
the machine until the idle TTL.

Real registry, real streamers, real tmp JSONL files, the real walk. The only
substitution is the subscriber (the product one needs a database row to
claim anything), which is the boundary the return value crosses.
"""
from __future__ import annotations

import asyncio
import gc
import json
import os
import time
import tracemalloc
import types
import uuid
from pathlib import Path
from typing import Any

import pytest

from flow_sdk.transcript_streamer import catch_up as catch_up_mod
from flow_sdk.transcript_streamer.registry import TranscriptStreamerRegistry
from tests.utils.session_status import set_status

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)


def _write_session(path: Path, session_id: str, turns: int = 40) -> None:
    """A Claude-shaped session with ``turns`` user/assistant pairs (~500 B each)."""
    lines = []
    for t in range(turns):
        lines.append({
            "type": "user", "sessionId": session_id, "uuid": f"u-{t}",
            "timestamp": "2026-06-10T00:00:00.000Z",
            "message": {"role": "user", "content": [{"type": "text", "text": f"step {t} " + "lorem " * 40}]},
        })
        lines.append({
            "type": "assistant", "sessionId": session_id, "uuid": f"a-{t}",
            "timestamp": "2026-06-10T00:00:01.000Z",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "ipsum " * 60}]},
        })
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


def _claude_jsonl(root: Path, session_id: str) -> Path:
    return root / ".claude" / "projects" / "encoded-cwd" / f"{session_id}.jsonl"


async def test_catch_up_unclaimed_dispatches_and_releases(tmp_path: Path) -> None:
    """No subscriber claims the session: entries are delivered, the cursor
    row exists, and the registry holds nothing afterwards."""
    sid = "41111111-1111-4111-8111-111111111111"
    jsonl = _claude_jsonl(tmp_path, sid)
    _write_session(jsonl, sid)

    reg = TranscriptStreamerRegistry()
    reg.configure_cursors(tmp_path / "cursors.json")
    delivered: list[int] = []

    async def unclaiming(_sid: str, _path: Path, entries: list[Any]) -> None:
        delivered.append(len(entries))

    reg.subscribe("probe", unclaiming)
    await reg.catch_up(jsonl)

    assert delivered and delivered[0] > 0
    assert not reg.needs_catch_up(jsonl)  # the cursor row is the "consumed" fact
    assert len(reg) == 0
    assert reg.get_streamer_by_path(jsonl) is None


async def test_catch_up_claimed_keeps_streamer(tmp_path: Path) -> None:
    """A subscriber that returns True owns the session: the streamer stays so
    the owner's next read does not re-parse the file on the event loop."""
    sid = "42222222-2222-4222-8222-222222222222"
    jsonl = _claude_jsonl(tmp_path, sid)
    _write_session(jsonl, sid)

    reg = TranscriptStreamerRegistry()

    async def claiming(_sid: str, _path: Path, _entries: list[Any]) -> bool:
        return True

    reg.subscribe("owner", claiming)
    await reg.catch_up(jsonl)

    assert reg.get_streamer_by_path(jsonl) is not None
    assert len(reg) == 1


async def test_catch_up_leaves_existing_streamer_alone(tmp_path: Path) -> None:
    """A streamer that a live event built before the walk reached the file is
    not the walk's to drop, claimed or not."""
    sid = "43333333-3333-4333-8333-333333333333"
    jsonl = _claude_jsonl(tmp_path, sid)
    _write_session(jsonl, sid)

    reg = TranscriptStreamerRegistry()

    async def unclaiming(_sid: str, _path: Path, _entries: list[Any]) -> None:
        return None

    reg.subscribe("probe", unclaiming)
    await reg.notify_change(jsonl)  # the live path
    live = reg.get_streamer_by_path(jsonl)
    assert live is not None

    await reg.catch_up(jsonl)
    assert reg.get_streamer_by_path(jsonl) is live


async def test_notify_change_reports_claim_from_any_subscriber(tmp_path: Path) -> None:
    """``notify_change`` is True when any subscriber claims, False when none
    does, and a raising subscriber counts as not claiming."""
    sid = "44444444-4444-4444-8444-444444444444"
    jsonl = _claude_jsonl(tmp_path, sid)
    _write_session(jsonl, sid, turns=2)

    reg = TranscriptStreamerRegistry()

    async def crashy(_sid: str, _path: Path, _entries: list[Any]) -> bool:
        raise RuntimeError("intentional")

    async def quiet(_sid: str, _path: Path, _entries: list[Any]) -> None:
        return None

    reg.subscribe("crashy", crashy)
    reg.subscribe("quiet", quiet)
    assert await reg.notify_change(jsonl) is False

    async def owner(_sid: str, _path: Path, _entries: list[Any]) -> bool:
        return True

    reg.subscribe("owner", owner)
    await reg.force_reparse(sid)  # re-emit history through _dispatch
    _write_session(jsonl, sid, turns=3)  # grow the file so there is a delta
    assert await reg.notify_change(jsonl) is True


@pytest.fixture
def walk_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point the instance at a tmp Claude home holding unowned sessions and
    hand the product registry singleton a fresh cursor store and a probe
    subscriber for the duration of the test."""
    from flow_sdk.instance_settings import get_instance_settings, reset_instance_settings
    from flow_sdk.transcript_streamer import transcript_streamer_registry as reg

    claude_home = tmp_path / ".claude"
    monkeypatch.setenv("FLOWPAD_CLAUDE_HOME", str(claude_home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_home))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    reset_instance_settings()
    settings = get_instance_settings()
    assert settings.claude_projects_dir == claude_home / "projects"

    saved_subscribers = dict(reg._subscribers)
    saved_cursors = reg._cursors
    reg._subscribers.clear()
    reg.configure_cursors(tmp_path / "cursors.json")
    try:
        yield reg, settings
    finally:
        reg._subscribers.clear()
        reg._subscribers.update(saved_subscribers)
        reg._cursors = saved_cursors
        reset_instance_settings()


async def test_catch_up_walk_retains_nothing_for_unowned_sessions(walk_registry) -> None:
    """Enter where the product enters: ``catch_up.full_scan`` on a fresh
    instance (no cursor file) over sessions no process owns. The walk writes
    their cursor rows; nothing is dispatched (nobody owns them), the registry
    is as empty as before, the heap holds no parsed transcript, and a second
    walk on the same cursors parses nothing."""
    reg, settings = walk_registry
    delivered = {"files": 0, "entries": 0}

    async def probe(_sid: str, _path: Path, entries: list[Any]) -> None:
        delivered["files"] += 1
        delivered["entries"] += len(entries)

    reg.subscribe("probe", probe)

    # Warm-up: one tiny session through the same walk, so the lazy imports
    # and the cursor file's first write are not counted below.
    warm = settings.claude_projects_dir / "warm" / "45000000-0000-4000-8000-000000000000.jsonl"
    _write_session(warm, warm.stem, turns=1)
    await catch_up_mod.full_scan()
    assert not reg.needs_catch_up(warm)
    assert delivered["files"] == 0

    paths = []
    for i in range(3):
        sid = f"4555555{i}-5555-4555-8555-555555555555"
        jsonl = settings.claude_projects_dir / f"encoded-{i}" / f"{sid}.jsonl"
        _write_session(jsonl, sid, turns=200)  # ~240 KB each
        paths.append(jsonl)
    before = len(reg)

    tracemalloc.start(1)
    try:
        gc.collect()
        base = tracemalloc.get_traced_memory()[0]
        await catch_up_mod.full_scan()
        gc.collect()
        retained = tracemalloc.get_traced_memory()[0] - base
    finally:
        tracemalloc.stop()

    assert all(not reg.needs_catch_up(p) for p in paths)  # consumed: the cursor rows
    assert delivered["files"] == 0  # unowned: never dispatched in-process
    assert len(reg) == before
    assert all(reg.get_streamer_by_path(p) is None for p in paths)
    # Stock code kept ~3x the bytes on disk per file (720 KB on disk here ->
    # ~2 MB). What is left is the three cursor rows and log records.
    assert retained < 200_000, f"{retained} bytes retained after the walk"

    calls = {"n": 0}
    real = reg.catch_up

    async def counting(path: Path) -> None:
        calls["n"] += 1
        await real(path)

    reg.catch_up = counting  # type: ignore[method-assign]
    try:
        await catch_up_mod.full_scan()
    finally:
        del reg.catch_up
    assert calls["n"] == 0


@pytest.fixture
def fine_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """A filesystem with a fine clock. Not a perfect one: Linux stamps a folder from its tick clock (up to 10 ms),
    so a folder changed in the tick a pass started keeps the stamp that pass saw."""
    monkeypatch.setattr(catch_up_mod, "_COARSE_MTIME_NS", 20_000_000, raising=False)


@pytest.fixture
def coarse_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """A filesystem that keeps times in steps of 2 s: two changes in one step leave one stamp."""
    real = os.stat

    class Coarse:
        def __init__(self, st: os.stat_result) -> None:
            self._st = st

        def __getattr__(self, name: str) -> Any:
            value = getattr(self._st, name)
            return value // 2_000_000_000 * 2_000_000_000 if name.endswith("time_ns") else value

    monkeypatch.setattr(os, "stat", lambda *a, **k: Coarse(real(*a, **k)))


async def test_a_pass_with_no_change_lists_no_folder(walk_registry, fine_clock, monkeypatch) -> None:
    """Folders that did not change are not listed again, whatever their number."""
    reg, settings = walk_registry
    for i in range(5):
        _write_session(settings.claude_projects_dir / f"p{i}" / f"{uuid.uuid4()}.jsonl", str(uuid.uuid4()), turns=1)
        (settings.claude_projects_dir / f"p{i}" / "memory").mkdir()
    # A minute later: every folder has settled.
    later = time.time_ns() + 60_000_000_000
    monkeypatch.setattr(catch_up_mod, "time", types.SimpleNamespace(time_ns=lambda: later))
    await catch_up_mod.full_scan()

    listed: list[str] = []
    real = os.scandir
    monkeypatch.setattr(os, "scandir", lambda path: (listed.append(str(path)), real(path))[1])
    await catch_up_mod.full_scan()
    assert listed == []


@pytest.mark.parametrize("clock", ["fine_clock", "coarse_clock"])
async def test_no_change_is_missed_in_a_known_folder(walk_registry, request, clock: str) -> None:
    """After each kind of change one pass leaves nothing ahead of its cursor."""
    request.getfixturevalue(clock)
    reg, settings = walk_registry
    root = settings.claude_projects_dir
    first = root / "p" / f"{uuid.uuid4()}.jsonl"
    _write_session(first, first.stem, turns=1)
    nested = root / "p" / first.stem / "subagents" / "agent-1.jsonl"

    def grow() -> None:
        with first.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "sessionId": first.stem}) + "\n")

    changes = {
        "first pass": lambda: None,
        "a file grows": grow,
        "a new file": lambda: _write_session(root / "p" / "new.jsonl", "s-new", turns=1),
        "a new folder two levels down": lambda: _write_session(nested, first.stem, turns=1),
        "a new file in it": lambda: _write_session(nested.with_name("agent-2.jsonl"), first.stem, turns=1),
        "a renamed file": lambda: (root / "p" / "new.jsonl").rename(root / "p" / "renamed.jsonl"),
        "a renamed folder": lambda: (root / "p").rename(root / "q"),
        "a deleted file": lambda: (root / "q" / "renamed.jsonl").unlink(),
    }
    for change, apply in changes.items():
        apply()
        await catch_up_mod.full_scan()
        pending = [p for p in root.rglob("*.jsonl") if reg.needs_catch_up(p)]
        assert pending == [], change


async def test_a_changed_file_is_read_only_to_the_line_that_names_its_session(walk_registry, monkeypatch) -> None:
    """Whose file it is stands in its first lines; a file nobody owns is read no further."""
    from flow_sdk.transcript_analyzer.transcript import AgentTranscriptFile

    async def no_child(*_a: Any, **_k: Any) -> None:
        raise OSError("this test counts what the server itself reads")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_child)
    reg, settings = walk_registry
    jsonl = settings.claude_projects_dir / "p" / f"{uuid.uuid4()}.jsonl"
    _write_session(jsonl, jsonl.stem, turns=50)
    read: list[int] = []
    real = AgentTranscriptFile._feed_line
    monkeypatch.setattr(AgentTranscriptFile, "_feed_line", lambda self, raw: (read.append(len(raw)), real(self, raw))[1])

    await catch_up_mod.full_scan()
    assert not reg.needs_catch_up(jsonl)
    assert len(read) == 1


@pytest.mark.parametrize("no_id", [None, ""])
async def test_owned_and_adoptable_files_take_the_live_path(walk_registry, no_id: str | None) -> None:
    """A Claude session a process row owns and a codex rollout an id-less running
    codex process could adopt are dispatched, the claimed one retained; a session
    nobody owns only gets its cursor row and is never dispatched."""
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process import session_status as ss
    from flow_sdk.flowpad_types.enums import WorkerType

    reg, settings = walk_registry
    owned_sid = str(uuid.uuid4())
    owned = settings.claude_projects_dir / "a" / f"{owned_sid}.jsonl"
    loose = settings.claude_projects_dir / "b" / f"{uuid.uuid4()}.jsonl"
    codex = settings.codex_sessions_dir / "2026" / "03" / "11" / "rollout-2026-03-11T15-02-01-y.jsonl"
    _write_session(owned, owned_sid, turns=2)
    _write_session(loose, loose.stem, turns=2)
    codex.parent.mkdir(parents=True)
    codex.write_text(json.dumps({"timestamp": "2026-03-11T15:02:01.000Z", "type": "session_meta",
                                 "payload": {"id": str(uuid.uuid4()), "cwd": "/repo"}}) + "\n", encoding="utf-8")
    dispatched: list[Path] = []

    async def probe(sid: str, path: Path, _entries: list[Any]) -> bool:
        dispatched.append(path)
        return sid == owned_sid

    reg.subscribe("probe", probe)
    owner = AgenticProcess(id=str(uuid.uuid4()), session_id=owned_sid, worker_type=WorkerType.CLAUDE_CODE)
    adopter = AgenticProcess(id=str(uuid.uuid4()), session_id=no_id, worker_type=WorkerType.CODEX)
    set_status(adopter, ss.READY)
    await owner.save(notify=False)
    await adopter.save(notify=False)
    before = len(reg)
    try:
        await catch_up_mod.full_scan()
        kept = reg.get_streamer_by_path(owned) is not None
        retained = len(reg) - before
    finally:
        await owner.delete()
        await adopter.delete()
        reg.remove_by_path(owned)

    assert set(dispatched) == {owned, codex}
    assert all(not reg.needs_catch_up(p) for p in (owned, loose, codex))
    assert kept and retained == 1  # the adoptable one was dispatched, not claimed


async def test_a_failed_owner_lookup_leaves_the_files_for_the_next_pass(walk_registry, monkeypatch) -> None:
    """Not knowing the owner is not the same as having none: no cursor moves, so nothing is lost."""
    from flow_sdk.builtin.agentic_process import AgenticProcess

    reg, settings = walk_registry
    jsonl = settings.claude_projects_dir / "p" / f"{uuid.uuid4()}.jsonl"
    _write_session(jsonl, jsonl.stem, turns=1)

    async def locked(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("database is locked")

    with monkeypatch.context() as m:
        m.setattr(AgenticProcess, "local_rows", locked)
        await catch_up_mod.full_scan()
    assert reg.needs_catch_up(jsonl)

    await catch_up_mod.full_scan()
    assert not reg.needs_catch_up(jsonl)
