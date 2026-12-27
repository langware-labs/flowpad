"""``GET /graph/project`` answers a real-sized project list within 1 s (FLOWPAD-2448).

Every project row carries fields computed from its folder (``hidden``, ``folder_name_mismatch``, ``context_roots``).
When each one resolves the folder on disk, on the event loop, 176 projects take 2.0-2.8 s on a busy Windows machine.
A folder that is gone is the slow one to resolve there, and half of them were gone, so half of these are gone too.

The time depends on how busy the machine is (0.35 s for the same work on a quiet one), so the disk lookups are
counted too. The counter calls the real ``realpath``.
"""

import os
import time
from collections import Counter

import pytest

from flow_sdk.builtin.project import Project

PROJECTS = 176
BUDGET_S = 1.0


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.project_list_one_lookup.rules: FAILING? read this tag's rules before editing -
#       a listed project's folder is resolved once at most; never raise the limit
# flowpad:endcapsule tag
@pytest.mark.long  # 3.5s: 176 projects are saved and deleted
@pytest.mark.asyncio
async def test_the_project_list_answers_within_1_s(bootstrapped_client, tmp_path, monkeypatch) -> None:
    projects = []
    for i in range(PROJECTS):
        folder = tmp_path / "Flowpad workspace" / "development" / "worktrees" / f"project-{i}"
        if i % 2:
            folder.mkdir(parents=True)
        projects.append(Project(name=f"speed {i}", fs_storage_mount_path=folder.as_posix()))
    await Project._db.bulk_save(projects)
    try:
        await bootstrapped_client.get("/api/v1/graph/project")  # the first read also imports and warms caches
        took = []
        for _ in range(3):
            started = time.perf_counter()
            response = await bootstrapped_client.get("/api/v1/graph/project")
            took.append(time.perf_counter() - started)
            assert {p.id for p in projects} <= {row["id"] for row in response.json()["data"]}

        lookups: Counter[str] = Counter()
        realpath = os.path.realpath

        def counted_realpath(path, **kwargs):
            lookups[os.path.basename(path)] += 1
            return realpath(path, **kwargs)

        monkeypatch.setattr(os.path, "realpath", counted_realpath)
        await bootstrapped_client.get("/api/v1/graph/project")
        monkeypatch.undo()
    finally:
        for project in projects:  # the API tests share one database
            await Project._db.delete_by_id(project.id, "project")

    assert max(lookups[f"project-{i}"] for i in range(PROJECTS)) <= 1
    assert min(took) <= BUDGET_S, f"{PROJECTS} projects took {[f'{t:.2f}s' for t in took]}"
