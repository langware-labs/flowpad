"""Worker history never builds every process; only the processes behind the rows it returns.

Perf hunt 2026-11-07 (B2): the UI asks for history on every project switch, and each call
built all ~1,400 processes (Pydantic + FsRef path resolution) to read a few fields, blocking the
event loop ~0.3 s. It reads stored rows now; the rows it returns are built for naming, in one
``$IN`` query. Counts, not milliseconds: a spy on ``AgenticProcess.get_all`` sees every build.
"""

from __future__ import annotations

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin import worker_history
from flow_sdk.builtin.agentic_process import AgenticProcess


async def test_history_builds_only_the_processes_it_returns(monkeypatch):
    named = AgenticProcess(id=mint_uuid(), session_id="returned", name="Kept name", workdir="/repo/a",
                           worker_type="claude_code")
    await named._db.save(named)
    for i in range(20):
        other = AgenticProcess(id=mint_uuid(), session_id=f"other-{i}", workdir="/repo/b", worker_type="claude_code")
        await other._db.save(other)

    filters: list = []
    real = AgenticProcess.get_all.__func__

    async def spy(cls, entities_filter=None, source_entity=None):
        filters.append(entities_filter)
        return await real(cls, entities_filter, source_entity)

    monkeypatch.setattr(AgenticProcess, "get_all", classmethod(spy))

    rows = await worker_history._load_agentic_processes()
    assert {r.session_id for r in rows} >= {"returned", "other-0"}
    assert filters == [], "the index is read from stored rows, not built entities"

    entry = worker_history.WorkerHistoryEntry(
        worker_type=worker_history.WorkerType.CLAUDE, worker_id="returned", agentic_process_id=str(named.id),
        last_active_time="2026-11-07T00:00:00Z",
    )
    await worker_history._project_history_names([entry])
    assert entry.name == "Kept name"
    assert len(filters) == 1 and filters[0]["match"]["operands"] == ["id", [str(named.id)]]


async def test_naming_the_rows_reads_each_transcript_where_the_scan_found_it(monkeypatch):
    """A history row with no process is named from its transcript. The provider scan has already
    found that file; naming it must not search every Claude folder again for each row (prod
    2026-12-13: 326 rows x 2,860 folders = 607,927 stat calls, 3-46 s per history request)."""
    import os
    import uuid

    from flow_sdk.instance_settings import get_instance_settings

    from .conftest import write_claude_transcript

    projects = get_instance_settings().claude_projects_dir
    folders = 30
    sessions = {str(uuid.uuid4()) for _ in range(folders)}
    for i, sid in enumerate(sessions):
        folder = projects / f"-naming-cost-{i}"
        folder.mkdir(parents=True, exist_ok=True)
        write_claude_transcript(folder, sid)

    stats: list[str] = []
    real = os.stat

    def spy(path, *args, **kwargs):
        if os.path.basename(str(path)).removesuffix(".jsonl") in sessions:
            stats.append(str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", spy)
    rows = await worker_history.get_worker_history(limit=100)
    mine = [r for r in rows if r.worker_id in sessions]
    assert len(mine) == folders and all(r.name for r in mine), "every session is listed and named"
    # A few looks at each transcript is the scan; one per FOLDER per row is the search again.
    assert len(stats) < 10 * folders, f"{len(stats)} stat calls for {folders} transcripts: each row searched every folder"
