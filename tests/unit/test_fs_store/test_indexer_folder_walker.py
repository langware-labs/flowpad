"""Validate the FOLDER fan-out walker on the flowpad-oss repo itself.

Exercises the same path that ``fastScanProject(projectId)`` uses on the
backend: ``custom_roots = (FSRef(<project_root>, REAL_PROJECT_CWD, ...,
project_id=...),)`` threaded into ``IndexerOptions(roots=...,
project_id=...)``. Validates:

  - the walker emits FOLDER refs for the project tree, gitignore-aware;
  - FOLDER is transient (no record_cls, never persisted);
  - markdown is discovered via the FOLDER → markdown_in_folder_fn fan-out;
  - markdown count **exactly equals** the disk-walk under the same predicate
    (gitignore + _WALK_IGNORED + inside-a-docs/doc-dir + not-typed-record-dir);
  - hardcoded ``_WALK_IGNORED`` (.git, node_modules, .venv) is pruned;
  - .claude/ is force-included even if gitignored;
  - ``project_id`` flows from IndexerOptions / root FSRef onto every emitted
    MARKDOWN ref via parent-chain inheritance.

Reports walk time and markdown count via -s prints.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.gitignore import (
    is_ignored,
    load_gitignore_stack,
    push_gitignore,
)
from flow_sdk.fs_store.indexer import (
    IndexerOptions,
    build_default_indexer,
)
from flow_sdk.fs_store.indexer.functions.markdown import _has_typed_ancestor
from flow_sdk.fs_store.record_types import RecordType

# Project root = the flowpad-oss working tree (this file lives under
# tests/unit/test_fs_store/ so .parents[3] is the repo root).
PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _expected_markdown_paths(root: Path) -> set[Path]:
    """Independent disk walk that mirrors the indexer's filtering rules.

    Walks the tree applying the same gitignore + _WALK_IGNORED + .claude
    force-include rules used by ``project_folder_walker_fn``, then emits
    every ``*.md`` direct child of every walked folder, **except** folders
    under a typed-record dir (``skills/``, ``agents/``, ``workflows/``,
    ``commands/``) whose ``.md`` files are claimed by typed indexers —
    same predicate as ``markdown_in_folder_fn``.
    """
    expected: set[Path] = set()
    stack = load_gitignore_stack(root)

    def walk(d: Path, push_count: int) -> None:
        # Emit *.md from this directory when it is (or lies under) a docs/doc
        # dir, unless it sits under a typed-record dir. The walker visits the
        # root too, so the predicate runs on every descended directory.
        in_doc_dir = any(part.lower() in ("docs", "doc") for part in d.relative_to(root).parts)
        if in_doc_dir and not _has_typed_ancestor(d):
            try:
                for md in d.glob("*.md"):
                    # SKILL.md / skill.md is a skill's doc (claimed by the typed
                    # skill indexer), never a standalone MARKDOWN asset — the
                    # walker skips it by name regardless of parent dir, so mirror
                    # that here.
                    if md.name.lower() == "skill.md":
                        continue
                    if md.is_file():
                        expected.add(md.resolve())
            except OSError:
                pass

        try:
            children = sorted(d.iterdir())
        except (OSError, PermissionError):
            return
        for child in children:
            try:
                if not child.is_dir() or child.is_symlink():
                    continue
            except OSError:
                continue
            if is_ignored(child, True, stack, root):
                continue
            pushed = push_gitignore(stack, child)
            walk(child, pushed)
            if pushed:
                del stack[-pushed:]

    walk(root, 0)
    return expected


@pytest.mark.asyncio
async def test_folder_walker_on_flowpad_oss(tmp_path: Path, capsys) -> None:
    """Run scan() over flowpad-oss, report timing, assert exact MD count and
    project_id propagation."""
    indexer = build_default_indexer()
    expected = _expected_markdown_paths(PROJECT_ROOT)
    before_markdown = {path: path.read_bytes() for path in expected}

    test_pid = "test-pid-flowpad-oss"
    custom_roots = (
        FSRef(
            PROJECT_ROOT,
            record_type=RecordType.REAL_PROJECT_CWD,
            scope="project",
            project_id=test_pid,
            read_only=True,
        ),
    )

    t0 = time.perf_counter()
    refs = await indexer.scan(IndexerOptions(
        verbose=False,
        roots=custom_roots,
        gitignore=True,
        project_id=test_pid,
    ))
    walk_ms = (time.perf_counter() - t0) * 1000

    folders = [r for r in refs if r.record_type == RecordType.FOLDER]
    md_refs = [r for r in refs if r.record_type == RecordType.MARKDOWN]

    folder_paths = [r.path for r in folders]
    md_paths = {Path(r.path).resolve() for r in md_refs}

    # _WALK_IGNORED must have pruned these.
    for forbidden in ("/node_modules/", "/.git/", "/.venv/", "/__pycache__/"):
        assert not any(forbidden in p for p in folder_paths), (
            f"walker descended into {forbidden} — _WALK_IGNORED prune broken"
        )

    # Force-include: .claude/ folders must still appear (project scaffolding).
    assert any("/.claude" in p for p in folder_paths), (
        ".claude/ not visited — force-include broken"
    )

    # Exact-count check: independently walk disk under the same rules.
    extra = md_paths - expected
    missing = expected - md_paths
    assert not missing, (
        f"walker missed {len(missing)} markdown files. Examples: "
        f"{sorted(str(p) for p in list(missing)[:5])}"
    )
    assert not extra, (
        f"walker emitted {len(extra)} markdown files NOT in disk-walk. Examples: "
        f"{sorted(str(p) for p in list(extra)[:5])}"
    )
    assert len(md_refs) == len(expected), (
        f"count mismatch: walker={len(md_refs)} expected={len(expected)}"
    )
    assert all(ref.read_only for ref in md_refs), (
        "read-only must inherit from the real-repository root onto every asset"
    )
    assert {path: path.read_bytes() for path in expected} == before_markdown, (
        "walking the real repository must not write identity capsules"
    )

    # project_id must inherit via the parent chain onto every MARKDOWN ref.
    pid_mismatched = [r for r in md_refs if r.project_id != test_pid]
    assert not pid_mismatched, (
        f"{len(pid_mismatched)}/{len(md_refs)} MARKDOWN refs have wrong "
        f"project_id (sample: {[r.project_id for r in pid_mismatched[:3]]})"
    )

    print(
        f"\n[folder-walker] root={PROJECT_ROOT.name}  "
        f"walk_time={walk_ms:.1f}ms  folders={len(folders)}  "
        f"markdowns={len(md_refs)} (== disk-walk)  "
        f"project_id_propagated={all(r.project_id == test_pid for r in md_refs)}",
    )
    capsys.disabled() if hasattr(capsys, "disabled") else None


@pytest.mark.asyncio
async def test_folder_is_transient_not_persisted(tmp_path: Path) -> None:
    """Walked FOLDER refs must stay transient — never persisted by the indexer.

    The persistence gate is ``_has_dispatch`` (``from_disk_fn is not None``):
    a walked ref only materializes a record when its TypeInfo declares a
    disk parser. The Folder ENTITY type is registered (minted on demand via
    ``Folder.mint_for_path`` for project context folders) but deliberately
    declares no ``from_disk_fn``/identity callbacks — otherwise every directory
    the project walker visits would be mass-persisted.
    """
    from flow_sdk.fs_store.schema_registry import SchemaRegistry

    info = SchemaRegistry.get(str(RecordType.FOLDER))
    if info is not None:
        assert info.from_disk_fn is None, (
            "FOLDER must not declare from_disk_fn — the indexer would persist "
            "every walked directory"
        )
        assert info.identity_carrier is None


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.folder_walker_prunes_agentic_assets.rules: FAILING? read this
#       tag's rules before editing — project_folder_walker_fn must not descend into
#       agentic-assets/
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_folder_walker_prunes_agentic_assets_tree(tmp_path: Path) -> None:
    """``project_folder_walker_fn`` must not descend into ``agentic-assets/``.

    ``repo_assets_fn`` owns the entire ``agentic-assets/`` hierarchy with
    type-pruned scanning. Walking ``agentic-assets/`` in the generic FOLDER
    pass emitted a FOLDER ref for every data-record directory (tens of
    thousands in real projects), breaking the 5s per-type ``?type=skill``
    index SLO while every FOLDER consumer ignores or duplicates it.
    """
    (tmp_path / ".claude" / "skills" / "demo").mkdir(parents=True)
    (tmp_path / ".claude" / "skills" / "demo" / "SKILL.md").write_text(
        "---\nname: demo\ndescription: demo skill\n---\n# Demo\n",
        encoding="utf-8",
    )
    (tmp_path / "docs").mkdir(parents=True)
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")

    # Repo-asset subtree: one real chart plus many data-record folders.
    chart_dir = tmp_path / "agentic-assets" / "chart" / "board-1"
    chart_dir.mkdir(parents=True)
    (chart_dir / "CHART.md").write_text("---\nname: board-1\n---\n# Board\n", encoding="utf-8")
    for i in range(25):
        rec_dir = tmp_path / "agentic-assets" / "qa_test_case" / f"case_{i:03d}"
        rec_dir.mkdir(parents=True)
        (rec_dir / "qa_test_case.json").write_text('{"name": "c"}\n', encoding="utf-8")

    root = (FSRef(tmp_path, record_type=RecordType.REAL_PROJECT_CWD, read_only=True),)
    indexer = build_default_indexer()

    skill_refs = await indexer.scan(IndexerOptions(roots=root, types=[RecordType.SKILL], gitignore=True))
    skill_folders = [r for r in skill_refs if r.record_type == RecordType.FOLDER]
    skill_hits = [Path(r.path) for r in skill_refs if r.record_type == RecordType.SKILL]

    assert (tmp_path / ".claude" / "skills" / "demo") in skill_hits
    leaked = [r.path for r in skill_folders if "agentic-assets" in Path(r.path).parts]
    assert not leaked, (
        f"project_folder_walker_fn descended into agentic-assets/ ({len(leaked)} folders, sample: {leaked[:3]})"
    )

    # Full scan still discovers repo assets via repo_assets_fn alongside docs and skills.
    all_refs = await indexer.scan(IndexerOptions(roots=root, gitignore=True))
    assert any(r.record_type == RecordType.CHART and Path(r.path) == chart_dir for r in all_refs), (
        "repo_assets_fn must still discover repo assets under agentic-assets/"
    )
    assert any(r.record_type == RecordType.MARKDOWN and Path(r.path).name == "guide.md" for r in all_refs)
    assert not [r for r in all_refs if r.record_type == RecordType.FOLDER and "agentic-assets" in Path(r.path).parts]

