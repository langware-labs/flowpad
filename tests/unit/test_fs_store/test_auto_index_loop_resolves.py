"""An auto-index resolves no path on the event loop per file it scans, nor per row the store holds.

Selecting a project runs the auto-index on the server's loop. Resolving a path costs a disk call per
folder in it, so resolving every scanned file and every stored row again held the loop 10.4 s of one
13.5 s stall on the Q box (FLOWPAD-2438). Counted, not timed: the resolves made on the loop's own
thread stay below one per file, for a project whose every file also has a stored row.
"""

from __future__ import annotations

import collections
import threading
from pathlib import Path

import pytest

from flow_sdk.builtin.claude_memory_entities import Docs
from flow_sdk.builtin.faas.compute_node import ComputeNode
from flow_sdk.builtin.project import Project
from flow_sdk.fs_store.indexer import get_auto_scan_indexer
from flow_sdk.fs_store.indexer.auto_index import auto_index_marker, maybe_auto_index

pytestmark = pytest.mark.long  # two index passes, one through a real scan child process

DOCS = 30


@pytest.fixture(autouse=True)
def _records_root(tmp_records_root):
    return tmp_records_root


@pytest.fixture
def loop_resolves(monkeypatch) -> collections.Counter:
    """How often each path was resolved on the event loop's thread, from now on."""
    loop_thread = threading.get_ident()
    original = Path.resolve
    resolves: collections.Counter = collections.Counter()

    def counting(self, *args, **kwargs):
        if threading.get_ident() == loop_thread:
            resolves[str(self)] += 1
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", counting)
    return resolves


async def _indexed_project(node: ComputeNode, mount: Path) -> Project:
    """A project of ``DOCS`` docs, each with a stored row."""
    docs = mount / "docs"
    docs.mkdir(parents=True)
    for i in range(DOCS):
        (docs / f"doc-{i}.md").write_text(f"# doc {i}\n", encoding="utf-8")
    project = Project(name=f"{mount.name}-{mount.parent.name}", fs_storage_mount_path=str(mount))
    await project.save()
    assert await node._auto_index_project(str(project.id), force=False, trigger="test")
    assert len(await Docs.get_all({"project_id": str(project.id)})) == DOCS
    return project


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.loop_item_work.rules: FAILING? read this tag's rules first; keep
#       the path the scan resolved, resolve stored rows in a thread
# flowpad:endcapsule tag
async def test_an_auto_index_resolves_no_path_on_the_loop_per_file_or_stored_row(tmp_path_factory, loop_resolves):
    # Not under ``tmp_path``: that is the records root here, and no project may own files in it.
    outer = tmp_path_factory.mktemp("projects")
    # A project around the selected one: each file's owner is then looked up by its path.
    await Project(name=f"outer-{outer.name}", system=True, fs_storage_mount_path=str(outer)).save()
    project = await _indexed_project(await ComputeNode.get_local(), outer / "selected")
    get_auto_scan_indexer()  # built once per process, resolving its default roots
    before = auto_index_marker(str(project.id))
    loop_resolves.clear()

    await maybe_auto_index(str(project.id), created=False)

    assert auto_index_marker(str(project.id)) != before, "the auto-index did not run"
    # Files only: the run also resolves the folder of every project row, and other tests leave theirs.
    of_docs = [path for path in loop_resolves.elements() if path.endswith(".md")]
    print(f"loop resolves of docs: {len(of_docs)} for {DOCS} docs")
    assert of_docs == []
