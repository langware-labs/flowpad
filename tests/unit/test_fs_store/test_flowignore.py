"""A path a ``.flowignore`` excludes is never indexed, scanned or minted.

The walk itself is proven against git in ``tests/unit/diskio/test_ignore_files.py``. Here are the
seams a walk does not cover: the point check for a single path, the indexer's emitted refs (walkers
that list files themselves), the live resolve, the id write, and the orphan rule for rows indexed
before the line was added.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from flow_sdk.config import flowpad_assistant_project_root, system_projects_root
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.gitignore import FlowIgnore
from flow_sdk.fs_store.indexer import IndexerOptions, build_default_indexer
from flow_sdk.fs_store.indexer.index_function import _source_gone_orphans
from flow_sdk.fs_store.indexer.reconcile import reconcile
from flow_sdk.fs_store.indexer.roots import flowpad_assistant_scoped_roots
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.fs_store.resolve import NotAnAsset, resolve_asset
from flow_sdk.fs_store.schema_registry import SchemaRegistry
from tests.unit.diskio._backends import touch


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    touch(root / ".flowignore", "docs/secret.md\n.claude/skills/hidden/\nprivate/\nbuild2/\n")
    touch(root / "docs" / "a.md", "# hi\n")
    touch(root / "docs" / "secret.md", "# hi\n")
    touch(root / ".claude" / "skills" / "shown" / "SKILL.md", "---\nname: shown\n---\nx\n")
    touch(root / ".claude" / "skills" / "hidden" / "SKILL.md", "---\nname: hidden\n---\nx\n")
    touch(root / "private" / ".flowignore", "!*\n")  # never read: its folder is excluded
    touch(root / "private" / "docs" / "p.md", "# hi\n")
    touch(root / "build2")  # a FILE: the folder-only rule does not reach it
    return root


def test_the_point_check_follows_git(project: Path, tmp_path: Path) -> None:
    flowignore = FlowIgnore()
    assert flowignore.excludes(project / "docs" / "secret.md")
    assert not flowignore.excludes(project / "docs" / "a.md")
    assert flowignore.excludes(project / "private" / "docs" / "p.md")
    assert not flowignore.excludes(project / "build2")
    # A .flowignore above the project applies inside it.
    touch(tmp_path / ".flowignore", "proj/docs/a.md\n")
    assert FlowIgnore().excludes(project / "docs" / "a.md")


async def test_the_index_never_emits_a_flowignored_file(project: Path) -> None:
    root = FSRef(project, record_type=RecordType.REAL_PROJECT_CWD, scope="project", project_id="p")
    refs = await build_default_indexer().scan(IndexerOptions(verbose=False, roots=(root,)))
    found = {Path(r.path).relative_to(project).as_posix() for r in refs
             if r.record_type in (RecordType.MARKDOWN, RecordType.SKILL)}
    assert found == {"docs/a.md", ".claude/skills/shown"}


async def test_a_flowignored_path_does_not_resolve(project: Path) -> None:
    with pytest.raises(NotAnAsset, match="flowignore"):
        await resolve_asset(project / "docs" / "secret.md", write=True)


def test_no_id_is_written_into_a_flowignored_file(project: Path) -> None:
    info = SchemaRegistry.get("markdown")
    secret, shown = project / "docs" / "secret.md", project / "docs" / "a.md"
    reconcile(info, info.layout_of(secret, verify=True), None, None, write=True)
    assert secret.read_text(encoding="utf-8") == "# hi\n"
    reconcile(info, info.layout_of(shown, verify=True), None, None, write=True)
    assert shown.read_text(encoding="utf-8").startswith("---\nid: ")


def test_a_row_whose_file_a_flowignore_now_excludes_is_an_orphan(project: Path) -> None:
    rows = {"gone": (str(project / "docs" / "secret.md"),), "live": (str(project / "docs" / "a.md"),)}
    assert _source_gone_orphans("markdown", set(rows), rows) == {"gone"}


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.system_projects_flowignore.rules: FAILING? Read this tag's rules
#       before editing FlowIgnore or system_projects_root traversal
# flowpad:endcapsule tag
async def test_running_system_projects_ignores_ancestor_flowignore(tmp_path: Path) -> None:
    """An outer .flowignore above the running SDK install never hides shipped system assets,
    while another checkout's system_projects directory still obeys ancestor .flowignore rules."""
    # Real startup-index entry path on this running install:
    assert not FlowIgnore().excludes(system_projects_root())
    assert not FlowIgnore().excludes(flowpad_assistant_project_root())
    refs = await build_default_indexer().scan(
        IndexerOptions(verbose=False, roots=flowpad_assistant_scoped_roots())
    )
    wizards = [r for r in refs if r.record_type is RecordType.WIZARD]
    assert len(wizards) > 0, "shipped wizards dropped by ancestor .flowignore"

    # Also prove under a real outer .flowignore on machines with none above the checkout:
    touch(tmp_path / ".flowignore", "*\n")
    link = tmp_path / "system_projects"
    link.symlink_to(system_projects_root(), target_is_directory=True)
    assert not FlowIgnore().excludes(link)
    assert not FlowIgnore().excludes(link / "flowpad_assistant")
    link_refs = await build_default_indexer().scan(
        IndexerOptions(
            verbose=False,
            roots=(FSRef(link / "flowpad_assistant", record_type=RecordType.SYSTEM_ROOT, scope="system"),),
        )
    )
    assert any(r.record_type is RecordType.WIZARD for r in link_refs)

    # Another checkout's system_projects (not this running install) is still excluded:
    other = tmp_path / "other" / "flow_sdk" / "system_projects" / "flowpad_assistant"
    touch(other / "README.md", "# other checkout\n")
    assert FlowIgnore().excludes(other)

