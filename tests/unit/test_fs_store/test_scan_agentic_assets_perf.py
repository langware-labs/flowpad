"""Regression tests for `GET /fs-records/scan` cost over large `agentic-assets/` trees.

`repo_assets_fn` owns `agentic-assets/` at any depth; these tests pin what keeps that scan cheap.
"""

from __future__ import annotations

import json
import math
import errno
import os
import uuid
from pathlib import Path

import pytest

import flow_sdk.fs_store.indexer.registrations  # noqa: F401
from flow_sdk.assets.identity_carrier import JsonRoot
from flow_sdk.assets.layout import LayoutKind
from flow_sdk.assets.scanning import LEAF_DIR_LINK_COUNT, scan_repo_tree
from flow_sdk.builtin.faas.fs_records_actions import FsRecordsActionsMixin
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.indexer import IndexerOptions, get_shared_indexer, reset_shared_indexer
from flow_sdk.fs_store.indexer.functions.repo_assets import repo_assets_fn
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.fs_store.schema_registry import SchemaRegistry


FEW_EXECUTIONS = 10
MANY_EXECUTIONS = 50
LEAK_SAMPLE = 5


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


def _only_candidate(project: Path):
    result = scan_repo_tree(project.resolve(), SchemaRegistry.repo_family_to_info())
    return {c.path.name: c for c in result.candidates}


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows link")
def test_scan_resolves_an_asset_reached_through_a_junction(tmp_path: Path):
    """A junction is not ``is_symlink()``: an asset behind one must not be indexed under the link path."""
    import _winapi

    _seed_qa_execution(tmp_path / "elsewhere", "real")
    family = tmp_path / "proj" / "agentic-assets" / "qa_test_execution"
    family.mkdir(parents=True)
    _winapi.CreateJunction(str(tmp_path / "elsewhere" / "real"), str(family / "linked"))

    candidate = _only_candidate(tmp_path / "proj")["linked"]

    assert candidate.is_resolved is False


def test_scan_reports_a_folder_it_may_not_read(tmp_path: Path, monkeypatch):
    project = tmp_path / "proj"
    _seed_qa_execution(project / "agentic-assets" / "qa_test_execution", "locked")
    real_stat = os.stat

    def refuse(path, *args, **kwargs):
        if str(path).endswith(os.path.join("locked", "qa_test_execution.json")):
            raise PermissionError(errno.EACCES, "Access is denied", str(path))
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", refuse)

    result = scan_repo_tree(project.resolve(), SchemaRegistry.repo_family_to_info())

    assert [(issue.path.name, issue.type_name) for issue in result.issues] == [("locked", "qa_test_execution")]


def test_scan_reports_a_family_it_may_not_list(tmp_path: Path, monkeypatch):
    project = tmp_path / "proj"
    family = project / "agentic-assets" / "qa_test_execution"
    _seed_qa_execution(family, "unlisted")
    real_scandir = os.scandir

    def refuse(path="."):
        if Path(path).name == family.name:
            raise PermissionError("Access is denied")
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", refuse)

    result = scan_repo_tree(project.resolve(), SchemaRegistry.repo_family_to_info())

    assert result.candidates == []
    assert [(issue.path.name, issue.type_name) for issue in result.issues] == [(family.name, "qa_test_execution")]


@pytest.mark.skipif(os.name != "posix", reason="the link-count shortcut is POSIX-only")
def test_scan_finds_a_symlinked_agentic_assets_in_a_leaf_asset(tmp_path: Path):
    """A symlink adds nothing to the folder's link count, so the leaf shortcut must still look for it."""
    project = tmp_path / "proj"
    family = project / "agentic-assets" / "qa_test_execution"
    _seed_qa_execution(family, "outer")
    _seed_qa_execution(tmp_path / "shared" / "qa_test_execution", "inner")
    (family / "outer" / "agentic-assets").symlink_to(tmp_path / "shared", target_is_directory=True)

    assert "inner" in _only_candidate(project)


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.narrowed_scan_skips_leaf_folders.rules: FAILING? read this tag's rules before editing -
#       a scan narrowed by types looks up no name in a leaf folder of another family
# flowpad:endcapsule tag
@pytest.mark.skipif(os.name != "posix", reason="the link-count shortcut is POSIX-only")
def test_narrowed_scan_reads_nothing_in_a_leaf_folder_of_an_excluded_family(tmp_path: Path, monkeypatch):
    project = (tmp_path / "proj").resolve()
    family = project / "agentic-assets" / "qa_test_execution"
    for name in ("leaf", "outer"):
        _seed_qa_execution(family, name)
    agent = family / "outer" / "agentic-assets" / "agent" / "inner"
    agent.mkdir(parents=True)
    (agent / "agent.json").write_text(json.dumps({"type": "agent", "id": str(uuid.uuid4()), "name": "inner"}))
    leaf = family / "leaf"
    if leaf.stat().st_nlink != LEAF_DIR_LINK_COUNT:
        pytest.skip("this filesystem does not count subfolders in a folder's link count")
    looked_up: list[Path] = []

    def recorded(ask):
        def wrapper(path, *args, **kwargs):
            looked_up.append(Path(path))
            return ask(path, *args, **kwargs)
        return wrapper

    with monkeypatch.context() as patched:
        patched.setattr(os, "stat", recorded(os.stat))
        patched.setattr(os, "lstat", recorded(os.lstat))
        narrowed = scan_repo_tree(project, SchemaRegistry.repo_family_to_info(), types={"agent"})

    assert [c.path.name for c in narrowed.candidates if c.included] == ["inner"]
    assert family / "outer" / "qa_test_execution.json" in looked_up
    assert [path for path in looked_up if leaf in path.parents] == []


def test_json_root_reads_what_stdlib_json_accepts(tmp_path: Path):
    entity_id = str(uuid.uuid4())
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"id": entity_id, "score": math.nan}), encoding="utf-8")

    assert JsonRoot().read(report).id == entity_id


def test_projection_probes_no_record_for_an_unseen_asset(tmp_path: Path, tmp_records_root, monkeypatch):
    """An asset with no shadow dir is new: no ``FSRecord`` probe, and the records root is read once."""
    from flow_sdk.fs_store import fs_record
    from flow_sdk.fs_store.indexer import FSIndexer

    _seed_qa_execution(tmp_path / "proj" / "agentic-assets" / "qa_test_execution", "unseen")
    refs = repo_assets_fn([FSRef(tmp_path / "proj", record_type=RecordType.REAL_PROJECT_CWD)], IndexerOptions())
    probed: list[str] = []
    discoveries: list[int] = []
    discover = FSIndexer._discover_records_dir_ids

    class _Probed(fs_record.FSRecord):
        def __init__(self, *args, **kwargs):
            probed.append(kwargs["id"])
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(fs_record, "FSRecord", _Probed)
    monkeypatch.setattr(
        FSIndexer, "_discover_records_dir_ids", lambda names: discoveries.append(1) or discover(names)
    )

    resp = _ScanHandler()._project_fs_records_scan(
        nodes=refs, filter_type="", types_filter=None, trigger="manual",
        walk_ms=1.0, started_at=0.0, scope_explicit=False,
    )

    by_type = {row["type"]: row for row in resp.data["types"]}
    assert by_type["qa_test_execution"]["new"] == 1
    assert probed == []
    assert len(discoveries) == 1


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.scan_agentic_assets.rules: FAILING? read this tag's rules before
#       editing scan or folder-walker code
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_scan_and_projection_handles_repo_assets_with_flowignore(tmp_path: Path, tmp_records_root):
    """End-to-end FSIndexer.scan + _project_fs_records_scan discovers repo assets and honours .flowignore."""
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
