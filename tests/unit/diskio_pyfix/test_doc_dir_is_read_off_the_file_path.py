"""The docs folder that owns a markdown file (its ``vault_root``) is read off the file's own path:
indexing one file opens no Claude session, however many projects the machine has.
"""

import dataclasses
import json
import re
import threading
from pathlib import Path

import pytest

import flow_sdk.instance_settings as instance_settings
from flow_sdk.app.actions import notification_scanner
from flow_sdk.assets.types import claude_project_path
from flow_sdk.fs_store import path_utils
from flow_sdk.fs_store.indexer.functions import _claude_projects
from flow_sdk.fs_store.indexer.functions.markdown import _resolve_vault_root
from flow_sdk.fs_store.operations import markdown_dirs


@pytest.fixture
def machine(tmp_path: Path, monkeypatch) -> Path:
    """Claude ran in ``app``, ``docs`` and ``scratch`` (a temp folder), not in ``other``; the server
    runs in ``cwd``."""
    root = tmp_path.resolve()
    projects = root / "claude" / "projects"
    for name in ("app", "docs", "scratch"):
        sessions = projects / re.sub(r"[^a-zA-Z0-9]", "-", str(root / name))
        sessions.mkdir(parents=True)
        (sessions / "s.jsonl").write_text(json.dumps({"cwd": str(root / name)}) + "\n", encoding="utf-8")
        (root / name).mkdir()
    (root / "cwd").mkdir()
    settings = dataclasses.replace(
        instance_settings.get_instance_settings(), claude_projects_dir=projects, user_docs_dir=root / "home" / "docs"
    )
    monkeypatch.setattr(markdown_dirs, "get_instance_settings", lambda: settings)
    monkeypatch.setattr(_claude_projects, "_claude_projects_dir", lambda: projects)
    # tmp_path is a temp folder itself, so the rule is reduced to the one it has to refuse here.
    monkeypatch.setattr(path_utils, "is_indexable_project_folder", lambda folder: Path(folder).name != "scratch")
    monkeypatch.setenv("FLOWPAD_DOC_DIRS", f"{root / 'missing'}: {root / 'extra'}")
    monkeypatch.chdir(root / "cwd")
    return root


def _write(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# x\n", encoding="utf-8")
    return path


def test_the_owner_is_read_off_the_path_and_no_claude_session_is_opened(machine: Path, monkeypatch):
    opened: list[Path] = []
    real = claude_project_path._real_path_from_jsonl
    monkeypatch.setattr(claude_project_path, "_real_path_from_jsonl", lambda d: opened.append(d) or real(d))
    for file, owner in (
        ("app/docs/deep/docs/a.md", "app/docs"),  # the outermost
        ("app/pkg/docs/a.md", "app/pkg/docs"),
        ("app/pkg/sub/docs/a.md", None),  # three levels in
        ("app/node_modules/docs/a.md", None),
        ("docs/a.md", "docs"),  # a project named docs
        ("scratch/docs/a.md", None),  # a temp project
        ("other/docs/a.md", None),  # Claude never ran there
        ("home/docs/a.md", "home/docs"),
        ("cwd/pkg/docs/a.md", "cwd/pkg/docs"),
        (f"extra/{'x' * 99}/{'y' * 99}/{'z' * 99}/docs/a.md", "extra"),  # too long to be one folder name
    ):
        assert _resolve_vault_root(_write(machine / file)) == (owner and str(machine / owner)), file
    assert opened == []


@pytest.mark.asyncio
async def test_the_boot_scan_reads_the_projects_off_the_event_loop(tmp_path: Path, monkeypatch):
    manifest = _write(tmp_path / "tasks" / "one" / "header.json")
    threads: list[threading.Thread] = []
    handled: list[Path] = []

    def projects():
        threads.append(threading.current_thread())
        yield from (tmp_path / "no-tasks-folder", tmp_path)

    async def process(manifest_file, *_):
        handled.append(manifest_file)

    monkeypatch.setattr(notification_scanner, "iter_claude_project_paths", projects)
    monkeypatch.setattr(notification_scanner, "_process_manifest", process)
    await notification_scanner.scan_incoming_notifications("local")
    assert handled == [manifest]
    assert threads != [threading.current_thread()]
