from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.builtin import worker_history as wh
from flow_sdk.builtin.worker_history import WorkerHistoryEntry, WorkerType


def _entry(worker_type: WorkerType, worker_id: str, timestamp: str) -> WorkerHistoryEntry:
    return WorkerHistoryEntry(
        worker_type=worker_type,
        worker_id=worker_id,
        last_active_time=datetime.fromisoformat(timestamp).replace(tzinfo=timezone.utc),
    )


def _scoped_entry(
    worker_type: WorkerType, worker_id: str, timestamp: str, project_id: str
) -> WorkerHistoryEntry:
    return WorkerHistoryEntry(
        worker_type=worker_type,
        worker_id=worker_id,
        last_active_time=datetime.fromisoformat(timestamp).replace(tzinfo=timezone.utc),
        project_id=project_id,
    )


async def _noop_processes():
    return []


async def _no_projects():
    return {}


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_blocking_collectors_share_one_resource_owned_lane():
    """Different provider/request jobs cannot fan out over the default executor."""
    thread_ids = await asyncio.gather(
        *(wh._run_worker_history_blocking(threading.get_ident) for _ in range(8))
    )

    assert wh._WORKER_HISTORY_MAX_WORKERS == 1
    assert len(set(thread_ids)) == 1


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_get_worker_history_shares_identical_in_flight_scan(monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def _claude(_limit, _idx, _pids=None, _cwd_map=None):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return [_entry(WorkerType.CLAUDE, "shared", "2026-05-06T12:00:00")]

    monkeypatch.setattr(wh, "WORKER_HISTORY_PROVIDERS", {WorkerType.CLAUDE: _claude})
    monkeypatch.setattr(wh, "load_project_mounts", _no_projects)
    monkeypatch.setattr(wh, "_load_agentic_processes", _noop_processes)
    monkeypatch.setattr(wh, "_agentic_process_only_entries", lambda procs, seen, pids=None, cwd_map=None: [])

    first = asyncio.create_task(wh.get_worker_history(limit=10, project_ids={"project-a"}))
    await started.wait()
    second = asyncio.create_task(wh.get_worker_history(limit=10, project_ids={"project-a"}))
    await asyncio.sleep(0)
    assert calls == 1

    release.set()
    assert await first == await second
    assert calls == 1


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_everyone_who_joins_a_scan_shares_one_fresh_read_of_the_processes(monkeypatch):
    """One title change reloads the history in every open page: ten pages read every process ten times."""
    started, release = asyncio.Event(), asyncio.Event()
    process = SimpleNamespace(id="ap", session_id="shared", name=None, last_active_at=1)
    reads = 0

    async def _claude(_limit, _idx, _pids=None, _cwd_map=None):
        started.set()
        await release.wait()
        return [_entry(WorkerType.CLAUDE, "shared", "2026-05-06T12:00:00")]

    async def _processes():
        nonlocal reads
        reads += 1
        return [SimpleNamespace(**vars(process))]

    monkeypatch.setattr(wh, "WORKER_HISTORY_PROVIDERS", {WorkerType.CLAUDE: _claude})
    monkeypatch.setattr(wh, "load_project_mounts", _no_projects)
    monkeypatch.setattr(wh, "_load_agentic_processes", _processes)
    monkeypatch.setattr(wh, "_agentic_process_only_entries", lambda *_: [])
    monkeypatch.setattr(wh, "_load_processes_by_id", lambda _ids: _noop_processes())

    pages = [asyncio.create_task(wh.get_worker_history(limit=10))]
    await started.wait()
    process.last_active_at = 2  # opened after the scan read the processes, before the others ask
    pages += [asyncio.create_task(wh.get_worker_history(limit=10)) for _ in range(9)]
    await asyncio.sleep(0)
    release.set()
    answers = await asyncio.gather(*pages)

    assert reads == 2
    assert {answer[0].last_active_at for answer in answers[1:]} == {2}


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_get_worker_history_waiter_cancellation_does_not_cancel_scan(monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def _claude(_limit, _idx, _pids=None, _cwd_map=None):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return [_entry(WorkerType.CLAUDE, "survivor", "2026-05-06T12:00:00")]

    monkeypatch.setattr(wh, "WORKER_HISTORY_PROVIDERS", {WorkerType.CLAUDE: _claude})
    monkeypatch.setattr(wh, "load_project_mounts", _no_projects)
    monkeypatch.setattr(wh, "_load_agentic_processes", _noop_processes)
    monkeypatch.setattr(wh, "_agentic_process_only_entries", lambda procs, seen, pids=None, cwd_map=None: [])

    disconnected = asyncio.create_task(wh.get_worker_history(limit=10))
    await started.wait()
    survivor = asyncio.create_task(wh.get_worker_history(limit=10))
    disconnected.cancel()
    with pytest.raises(asyncio.CancelledError):
        await disconnected

    release.set()
    result = await survivor
    assert [entry.worker_id for entry in result] == ["survivor"]
    assert calls == 1


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_get_worker_history_caps_per_scope_not_globally(monkeypatch):
    """The session limit must be applied PER project scope, not as a single
    global top-N.

    Repro of the live bug: when one project (B) has many recent sessions and
    another (A) has a few older ones, a global ``collected[:limit]`` keeps only
    B's rows in the slice — so a client scoped to A sees ~0 of A's sessions even
    though they exist. The cap should bound each scope independently, returning
    up to ``limit`` rows per project.
    """
    import collections

    # 50 recent sessions in project B, 5 older sessions in project A.
    b_entries = [
        _scoped_entry(WorkerType.CLAUDE, f"b-{i}", f"2026-05-06T12:{i:02d}:00", "proj-B")
        for i in range(50)
    ]
    a_entries = [
        _scoped_entry(WorkerType.CLAUDE, f"a-{i}", f"2026-05-06T08:{i:02d}:00", "proj-A")
        for i in range(5)
    ]

    async def _claude(_limit, _idx, _pids=None, _cwd_map=None):
        return [*b_entries, *a_entries]

    async def _codex(_limit, _idx, _pids=None, _cwd_map=None):
        return []

    monkeypatch.setattr(
        wh,
        "WORKER_HISTORY_PROVIDERS",
        {WorkerType.CLAUDE: _claude, WorkerType.CODEX: _codex},
    )
    monkeypatch.setattr(wh, "_load_agentic_processes", _noop_processes)
    monkeypatch.setattr(wh, "_agentic_process_only_entries", lambda procs, seen, pids=None, cwd_map=None: [])

    result = await wh.get_worker_history(limit=10)
    by_proj = collections.Counter(e.project_id for e in result)

    # A client scoped to project A (useChatHistory.matchesScope) must see all 5
    # of A's sessions — not lose them to B's recency.
    assert by_proj["proj-A"] == 5, f"scoped-to-A should surface all 5 A sessions, got {by_proj['proj-A']}"
    # And project B is itself capped to the per-scope limit.
    assert by_proj["proj-B"] == 10, f"project B should be capped per-scope to 10, got {by_proj['proj-B']}"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_get_worker_history_merges_sorts_and_limits(monkeypatch):
    claude_mid = _entry(WorkerType.CLAUDE, "claude-mid", "2026-05-06T10:00:00")
    claude_old = _entry(WorkerType.CLAUDE, "claude-old", "2026-05-06T08:00:00")
    codex_new = _entry(WorkerType.CODEX, "codex-new", "2026-05-06T12:00:00")

    async def _claude(_limit, _idx, _pids=None, _cwd_map=None):
        return [claude_old, claude_mid]

    async def _codex(_limit, _idx, _pids=None, _cwd_map=None):
        return [codex_new]

    monkeypatch.setattr(
        wh,
        "WORKER_HISTORY_PROVIDERS",
        {
            WorkerType.CLAUDE: _claude,
            WorkerType.CODEX: _codex,
        },
    )
    monkeypatch.setattr(wh, "_load_agentic_processes", _noop_processes)
    monkeypatch.setattr(wh, "_agentic_process_only_entries", lambda procs, seen, pids=None, cwd_map=None: [])

    result = await wh.get_worker_history(limit=2)

    assert [(e.worker_type, e.worker_id) for e in result] == [
        (WorkerType.CODEX, "codex-new"),
        (WorkerType.CLAUDE, "claude-mid"),
    ]


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_get_worker_history_dedupes_by_worker_type_and_id(monkeypatch):
    duplicate_new = _entry(WorkerType.CODEX, "same-session", "2026-05-06T12:00:00")
    duplicate_old = _entry(WorkerType.CODEX, "same-session", "2026-05-06T09:00:00")
    claude_same_id = _entry(WorkerType.CLAUDE, "same-session", "2026-05-06T11:00:00")

    async def _claude(_limit, _idx, _pids=None, _cwd_map=None):
        return [claude_same_id]

    async def _codex(_limit, _idx, _pids=None, _cwd_map=None):
        return [duplicate_new, duplicate_old]

    monkeypatch.setattr(
        wh,
        "WORKER_HISTORY_PROVIDERS",
        {
            WorkerType.CODEX: _codex,
            WorkerType.CLAUDE: _claude,
        },
    )
    monkeypatch.setattr(wh, "_load_agentic_processes", _noop_processes)
    monkeypatch.setattr(wh, "_agentic_process_only_entries", lambda procs, seen, pids=None, cwd_map=None: [])

    result = await wh.get_worker_history(limit=10)

    assert [(e.worker_type, e.worker_id) for e in result] == [
        (WorkerType.CODEX, "same-session"),
        (WorkerType.CLAUDE, "same-session"),
    ]


# ---------------------------------------------------------------------------
# Scratch-session filter — keeps the picker from drowning in pytest tmpdirs.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "encoded,expected",
    [
        ("-private-var-folders-t7-fixturedir", True),
        ("-var-folders-abc", True),
        ("-tmp-something", True),
        ("-history-merge-test-deadbeef", True),
        ("-Users-alice-Documents-dev-flowpad-oss", False),
        ("-Users-alice-projects-real-app", False),
    ],
)
def test_is_scratch_encoded_dir(encoded, expected):
    assert wh._is_scratch_encoded_dir(encoded) is expected


@pytest.mark.parametrize(
    "cwd,expected",
    [
        ("/private/var/folders/t7/foo", True),
        ("/var/folders/t7/foo", True),
        ("/tmp/something", True),
        (None, False),
        ("", False),
        ("/Users/alice/Documents/dev/flowpad-oss", False),
    ],
)
def test_is_scratch_cwd(cwd, expected):
    assert wh._is_scratch_cwd(cwd) is expected


def test_collect_claude_skips_scratch_encoded_dirs(monkeypatch, tmp_path):
    """jsonl files under scratch-prefixed encoded dirs must not enter the slice."""
    projects_dir = tmp_path / "projects"
    projects_dir.mkdir()

    real_dir = projects_dir / "-Users-alice-Documents-dev-flowpad-oss"
    real_dir.mkdir()
    real_jsonl = real_dir / "real-session.jsonl"
    real_jsonl.write_text('{"sessionId":"real-session","cwd":"/Users/alice/Documents/dev/flowpad-oss"}\n')

    scratch_dir = projects_dir / "-private-var-folders-t7-foo"
    scratch_dir.mkdir()
    scratch_jsonl = scratch_dir / "scratch-session.jsonl"
    scratch_jsonl.write_text('{"sessionId":"scratch-session","cwd":"/private/var/folders/t7/foo"}\n')
    # Make the scratch file *newer* so without the filter it would dominate.
    import os as _os
    import time as _time
    now = _time.time()
    _os.utime(real_jsonl, (now - 60, now - 60))
    _os.utime(scratch_jsonl, (now, now))

    import flow_sdk.instance_settings as _is_mod
    monkeypatch.setattr(
        _is_mod, "get_instance_settings",
        lambda: SimpleNamespace(claude_projects_dir=projects_dir),
    )
    # Avoid loading the real history file.
    monkeypatch.setattr(wh, "_build_history_latest_prompt_index", lambda: {})

    # Stub ClaudeSessionRecord to a tiny shape that returns what the loop reads.
    class _StubSession:
        def __init__(self, sid, cwd):
            self.session_id = sid
            self._cwd = cwd
            self.slug = None
            self.git_branch = None
            self.message_count = 0
            self.last_user_message = None

        def __getattribute__(self, name):
            if name == "__dict__":
                return {"cwd": object.__getattribute__(self, "_cwd"), "custom_title": None}
            return object.__getattribute__(self, name)

        @classmethod
        def from_jsonl(cls, path: Path, *, include_content: bool = True):
            # Mirror the real extractor signature: worker-history calls it with
            # include_content=False to skip the full-transcript parse.
            import json as _json
            raw = _json.loads(path.read_text().splitlines()[0])
            return cls(raw["sessionId"], raw.get("cwd"))

    import flow_sdk.fs_store.indexer.functions.claude_sessions as cs
    monkeypatch.setattr(cs, "extract_claude_session_from_path", _StubSession.from_jsonl)

    rows = wh._collect_claude_entries_sync(limit=10, process_index={})
    ids = {r.worker_id for r in rows}
    assert "real-session" in ids
    assert "scratch-session" not in ids


def test_agentic_process_only_entries_skips_scratch_workdir():
    """AP entities created from tmpdir fixtures must not surface in worker history."""
    scratch_proc = SimpleNamespace(
        id="proc-1",
        session_id="sid-scratch",
        workdir="/private/var/folders/t7/fixture-XXX",
        project_id=None,
        name=None,
        worker_type=None,
        updated_date=datetime(2026, 5, 23, 14, 0, tzinfo=timezone.utc),
    )
    real_proc = SimpleNamespace(
        id="proc-2",
        session_id="sid-real",
        workdir="/Users/alice/Documents/dev/flowpad-oss",
        project_id="proj-real",
        name="real work",
        worker_type=None,
        updated_date=datetime(2026, 5, 23, 13, 0, tzinfo=timezone.utc),
    )
    bare_proc = SimpleNamespace(
        id="proc-3",
        session_id="sid-bare",
        workdir=None,
        project_id=None,  # no anchor at all → also filtered
        project_encoded_name=None,
        name=None,
        worker_type=None,
        updated_date=datetime(2026, 5, 23, 12, 0, tzinfo=timezone.utc),
    )

    entries = wh._agentic_process_only_entries(
        [scratch_proc, real_proc, bare_proc], seen=set()
    )
    ids = {e.worker_id for e in entries}
    assert ids == {"sid-real"}


def _line(sid: str, disp: str) -> str:
    return json.dumps({"sessionId": sid, "display": disp}) + "\n"


def test_history_prompt_index_reads_only_what_was_appended(worker_session_stores):
    """history.jsonl is append-only: each call folds in only the new lines (a half-written one waits), and a
    replaced file is read from the start."""
    path = worker_session_stores.settings.claude_history_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_line("a", "first") + _line("b", "bee"))
    assert wh._build_history_latest_prompt_index() == {"a": "first", "b": "bee"}
    with path.open("a") as f:
        f.write(_line("a", "newer") + '{"sessionId": "c", "disp')
    assert wh._build_history_latest_prompt_index() == {"a": "newer", "b": "bee"}
    with path.open("a") as f:
        f.write('lay": "sea"}\n')
    assert wh._build_history_latest_prompt_index()["c"] == "sea"
    path.unlink()
    path.write_text(_line("z", "fresh"))
    assert wh._build_history_latest_prompt_index() == {"z": "fresh"}
