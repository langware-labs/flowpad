"""Claude debug logs — free functions, no Record subclass.

Source: ``<claude_home>/debug/<session-uuid>.txt`` — plain-text debug logs
containing hook errors (multi-line tracebacks) and ``[ERROR]`` log lines.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.fs_store.schema_registry import SchemaRegistry

# CRUD-only type (no walker).
SchemaRegistry.register_crud_type(RecordType.CLAUDE_DEBUG_LOG, icon="Bug")


def debug_dir() -> Path:
    """Return the platform-appropriate debug log directory."""
    d = get_instance_settings().claude_home / "debug"
    if d.is_dir():
        return d
    import sys
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            d = Path(appdata) / "claude" / "debug"
            if d.is_dir():
                return d
    return Path.home() / ".claude" / "debug"


def clear_debug_errors() -> dict[str, Any]:
    """Delete all Claude debug logs and error records.

    Returns a summary dict with counts of deleted/truncated/skipped items.
    """
    import shutil
    from flow_sdk.fs_store.record_paths import get_default_records_root
    from flow_sdk.fs_store.record_types import RecordType

    deleted_debug = 0
    truncated_debug = 0
    skipped_debug: list[str] = []

    d = debug_dir()
    if d.is_dir():
        for entry in os.scandir(d):
            if not entry.name.endswith(".txt"):
                p = Path(entry.path)
                if p.is_symlink() and not p.exists():
                    p.unlink()
                continue
            try:
                Path(entry.path).unlink()
                deleted_debug += 1
            except PermissionError:
                try:
                    Path(entry.path).write_text("")
                    truncated_debug += 1
                except OSError:
                    skipped_debug.append(entry.name)
            except OSError:
                skipped_debug.append(entry.name)

    deleted_errors = 0
    error_dir = get_default_records_root() / RecordType.CLAUDE_ERROR
    if error_dir.is_dir():
        for child in list(error_dir.iterdir()):
            try:
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
                deleted_errors += 1
            except OSError:
                pass

    return {
        "deleted_debug_logs": deleted_debug,
        "truncated_debug_logs": truncated_debug,
        "skipped_debug_logs": skipped_debug,
        "deleted_error_records": deleted_errors,
    }
