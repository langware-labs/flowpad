"""A Claude session that is not on disk costs one stat per project folder, not a listing of each.

Perf hunt 2026-11-07 (A1): a list of prod's 1,307 processes froze the event loop for 13 s on
first serialization, mostly ``get_claude_session`` probing all 652 project folders for each of
505 sessions whose transcripts were gone. Counts, never milliseconds: a spy on ``os.scandir``
counts how many folders each lookup lists.
"""

from __future__ import annotations

import os
import time
import uuid

import flow_sdk.fs_store.indexer.functions.claude_sessions as claude_sessions
from flow_sdk.instance_settings import get_instance_settings

from .conftest import write_claude_transcript

FOLDERS = 40


def _session(folder, sid):
    folder.mkdir(parents=True, exist_ok=True)
    return write_claude_transcript(folder, sid)


def test_missing_sessions_list_each_folder_once_and_a_new_one_is_still_found(monkeypatch):
    projects = get_instance_settings().claude_projects_dir
    for i in range(FOLDERS):
        _session(projects / f"-repo-{i}", str(uuid.uuid4()))
        # An hour old: a folder changed in the last second is re-listed, not trusted.
        os.utime(projects / f"-repo-{i}", (time.time() - 3600,) * 2)

    listed: list[str] = []
    real = os.scandir

    def spy(path="."):
        listed.append(str(path))
        return real(path)

    monkeypatch.setattr(claude_sessions.os, "scandir", spy)
    for _ in range(20):
        assert claude_sessions.find_claude_session_path(str(uuid.uuid4())) is None
    # Only this test's folders: the projects dir is shared, and an earlier test's folder is listed once too.
    folder_listings = [p for p in listed if p.startswith(str(projects / "-repo-"))]
    assert len(folder_listings) == FOLDERS, "each folder is listed once, then only stat'ed"

    # A session written after the folders were listed is found on the very next lookup.
    sid = str(uuid.uuid4())
    path = _session(projects / "-repo-7", sid)
    assert claude_sessions.find_claude_session_path(sid) == path
    # ...and through the cwd hint, Claude's encoding (every non-alphanumeric char is "-").
    hinted = _session(projects / "-Users-me-my-repo-v2", sid2 := str(uuid.uuid4()))
    assert claude_sessions.find_claude_session_path(sid2, "/Users/me/my_repo.v2") == hinted


async def test_sessions_read_together_look_over_the_folders_once(monkeypatch):
    """Prod 2026-12-22: 1,780 of 6,192 processes had no transcript, and the warm-up after every boot
    looked over all 3,078 project folders for each of them."""
    from flow_sdk.builtin.agentic_process import AgenticProcess, transcript_cache
    from flow_sdk.flowpad_types.enums import WorkerType

    projects = get_instance_settings().claude_projects_dir
    projects.mkdir(parents=True, exist_ok=True)
    looks: list[str] = []
    real = os.scandir
    monkeypatch.setattr(claude_sessions.os, "scandir", lambda path=".": looks.append(str(path)) or real(path))

    gone = [
        AgenticProcess(id=str(uuid.uuid4()), worker_type=WorkerType.CLAUDE_CODE.value, workdir="/repo",
                       status="closed", session_id=str(uuid.uuid4()))
        for _ in range(20)
    ]
    await transcript_cache.warm_for(gone)
    assert looks.count(str(projects)) == 1


async def test_a_live_session_that_has_not_written_is_searched_for_once_on_the_event_loop(monkeypatch, tmp_path):
    """Every serialization asks where a session's transcript is. One that has not written yet
    (or wrote where its workdir does not say) is searched for once; after that the event loop
    only looks where the workdir predicts, and the scan thread does the searching."""
    import asyncio

    from flow_sdk.builtin.agentic_process import AgenticProcess, transcript_cache
    from flow_sdk.flowpad_types.enums import WorkerType

    projects = get_instance_settings().claude_projects_dir
    for i in range(FOLDERS):
        _session(projects / f"-live-{i}", str(uuid.uuid4()))
    searches: list[str] = []
    real = os.scandir

    def spy(path="."):
        if str(path) == str(projects):
            searches.append(str(path))
        return real(path)

    monkeypatch.setattr(claude_sessions.os, "scandir", spy)

    def live(workdir) -> AgenticProcess:
        return AgenticProcess(
            id=str(uuid.uuid4()), worker_type=WorkerType.CLAUDE_CODE.value, workdir=str(workdir),
            status="running", session_id=str(uuid.uuid4()),
        )

    process = live("/repo")
    for _ in range(20):
        assert transcript_cache.transcript_path(process) is None
    assert len(searches) == 1

    # Written where the workdir does not say: the scan thread finds it, and it is remembered.
    elsewhere = _session(projects / "-live-7", process.session_id)
    assert transcript_cache.transcript_path(process) is None
    assert await asyncio.to_thread(transcript_cache.transcript_path, process) == elsewhere
    assert len(searches) == 2
    assert transcript_cache.transcript_path(process) == elsewhere
    assert len(searches) == 2

    # Written where the workdir says, through a linked folder (macOS /tmp, /var): no search at all.
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    linked = live(tmp_path / "link" / "work")
    assert transcript_cache.transcript_path(linked) is None
    filed = _session(projects / claude_sessions.re.sub(r"[^a-zA-Z0-9]", "-", f"{tmp_path.resolve()}/real/work"), linked.session_id)
    assert transcript_cache.transcript_path(linked) == filed
    assert len(searches) == 3, "one search for the linked session's first read, none to find the file"
