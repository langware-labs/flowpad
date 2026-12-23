"""Regression tests for `GET /fs-records/scan` cost over large `agentic-assets/` trees.

`project_folder_walker_fn` owns non-repo project directories (for markdown,
document, skill, and spreadsheet FOLDER walkers), while `repo_assets_fn` owns
`agentic-assets/` at any depth. Walking `agentic-assets/` in
`project_folder_walker_fn` fanned out tens of thousands of asset folders to
FOLDER walkers, multiplying scan wall-time past the rebuild-index UI wait cap.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

import flow_sdk.fs_store.indexer.registrations  # noqa: F401
from flow_sdk.assets.layout import LayoutKind
from flow_sdk.assets.scanning import scan_repo_tree
from flow_sdk.builtin.faas.fs_records_actions import FsRecordsActionsMixin
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.indexer import IndexerOptions, get_shared_indexer, reset_shared_indexer
from flow_sdk.fs_store.indexer.functions.project_folder_walker import project_folder_walker_fn
from flow_sdk.fs_store.indexer.functions.repo_assets import repo_assets_fn
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.fs_store.schema_registry import SchemaRegistry


FEW_EXECUTIONS = 10
MANY_EXECUTIONS = 50
LEAK_SAMPLE = 5
ROOT_AND_DOCS = 2


class _ScanHandler(FsRecordsActionsMixin):
    pass


def _seed_qa_execution(family_dir: Path, name: str) -> str:
    entity_id = str(uuid.uuid4())
    folder = family_dir / name
    folder.mkdir(parents=True)
    (folder / "qa_test_execution.json").write_text(
        json.dumps({"type": "qa_test_execution", "id": entity_id, "name": name}),
        encoding="utf-8",
    )
    return entity_id


@pytest.mark.parametrize("gitignore", [True, False])
def test_project_folder_walker_skips_agentic_assets_subtree(tmp_path: Path, gitignore: bool):
    """`project_folder_walker_fn` must prune `agentic-assets/` while `repo_assets_fn` still owns it."""
    project = tmp_path / "proj"
    (project / "docs").mkdir(parents=True)
    (project / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    (project / "src").mkdir(parents=True)

    family_dir = project / "agentic-assets" / "qa_test_execution"
    for i in range(FEW_EXECUTIONS):
        _seed_qa_execution(family_dir, f"exec-{i:03d}")

    root_ref = FSRef(project, record_type=RecordType.REAL_PROJECT_CWD)
    opts = IndexerOptions(gitignore=gitignore)

    folders = project_folder_walker_fn([root_ref], opts)
    folder_paths = {Path(ref.path) for ref in folders}

    assert project.resolve() in folder_paths
    assert (project / "docs").resolve() in folder_paths
    assert (project / "src").resolve() in folder_paths
    leaked = [p for p in folder_paths if "agentic-assets" in p.parts]
    assert leaked == [], f"project_folder_walker_fn must not walk agentic-assets/: {leaked[:LEAK_SAMPLE]}"

    repo_refs = repo_assets_fn([root_ref], opts)
    repo_types = [str(ref.record_type) for ref in repo_refs]
    assert repo_types.count("qa_test_execution") == FEW_EXECUTIONS


def test_scan_repo_tree_discovers_leaf_and_nested_repo_assets(tmp_path: Path):
    """Leaf folders (st_nlink == 2) skip nested agentic-assets/ checks; non-leaf folders still recurse."""
    project = tmp_path / "proj"
    qa_dir = project / "agentic-assets" / "qa_test_execution"
    _seed_qa_execution(qa_dir, "leaf-exec")

    agent_dir = project / "agentic-assets" / "agent" / "parent_agent"
    agent_dir.mkdir(parents=True)
    (agent_dir / "agent.json").write_text(
        json.dumps({"type": "agent", "id": str(uuid.uuid4()), "name": "parent_agent"}),
        encoding="utf-8",
    )
    nested_qa_dir = agent_dir / "agentic-assets" / "qa_test_execution"
    _seed_qa_execution(nested_qa_dir, "nested-exec")

    infos = SchemaRegistry.repo_family_to_info()
    result = scan_repo_tree(project.resolve(), infos)
    by_name = {(c.type_name, c.path.name): c for c in result.candidates}

    assert ("qa_test_execution", "leaf-exec") in by_name
    assert ("agent", "parent_agent") in by_name
    assert ("qa_test_execution", "nested-exec") in by_name
    assert by_name[("qa_test_execution", "leaf-exec")].layout.kind is LayoutKind.FOLDER
    assert by_name[("qa_test_execution", "leaf-exec")].is_resolved is True


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.scan_agentic_assets.rules: FAILING? read this tag's rules before
#       editing scan or folder-walker code
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_scan_and_projection_handles_repo_assets_with_flowignore(tmp_path: Path, tmp_records_root):
    """End-to-end FSIndexer.scan + _project_fs_records_scan discovers repo assets without FOLDER fan-out."""
    project = tmp_path / "proj"
    (project / "docs").mkdir(parents=True)
    (project / "docs" / "note.md").write_text("# Note\n", encoding="utf-8")
    (project / "agentic-assets").mkdir(parents=True)
    (project / "agentic-assets" / ".flowignore").write_text("/ignored_template/\n", encoding="utf-8")

    family_dir = project / "agentic-assets" / "qa_test_execution"
    expected_ids = {_seed_qa_execution(family_dir, f"exec-{i:03d}") for i in range(MANY_EXECUTIONS)}

    reset_shared_indexer()
    try:
        indexer = get_shared_indexer()
        root_ref = FSRef(project, record_type=RecordType.REAL_PROJECT_CWD)
        nodes = await indexer.scan(IndexerOptions(roots=[root_ref]))
    finally:
        reset_shared_indexer()

    handler = _ScanHandler()
    resp = handler._project_fs_records_scan(
        nodes=nodes,
        filter_type="",
        types_filter=None,
        trigger="manual",
        walk_ms=1.0,
        started_at=0.0,
        scope_explicit=False,
    )
    by_type = {row["type"]: row for row in resp.data["types"]}

    assert by_type["qa_test_execution"]["count"] == len(expected_ids)
    assert by_type["qa_test_execution"]["new"] == len(expected_ids)
    assert by_type["qa_test_execution"]["pending"] == len(expected_ids)
    assert by_type["qa_test_execution"]["orphan"] == 0
    # Only project root + docs/ should be FOLDER nodes — never the 50+ dirs under agentic-assets/.
    assert by_type["folder"]["count"] == ROOT_AND_DOCS
