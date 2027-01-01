"""Startup record-retention housekeeping.

Keeps only the most recent N records per type under ``<records_root>/<type>/`` — except a
record holding a file its session made, younger than ``OUTPUT_KEEP_DAYS``, which the cap does not count.
Currently applies to shell + agentic_process shadow records. Not related to the
deprecated state.json/PropertyRecord machinery.
"""
from __future__ import annotations

import time
from pathlib import Path

from flow_sdk.fs_store.record_paths import get_default_records_root


MAX_SHELL_RECORDS = 200
MAX_AGENTIC_RECORDS = 200


#: How long a record holding a file its session made is kept regardless of the count cap.
OUTPUT_KEEP_DAYS = 30


def _session_files(record: Path):
    """The files a session made: everything in ``execution/output``, and what it saved in
    ``execution/assets`` beside the launch's own (the instruction files, the dot folders)."""
    from flow_sdk.assets.instruction_projection import INSTRUCTION_FILES

    execution = record / "execution"
    yield from (execution / "output").rglob("*")
    for entry in (execution / "assets").glob("*"):
        if not entry.name.startswith(".") and entry.name not in INSTRUCTION_FILES:
            yield entry
            if not entry.is_symlink():
                yield from entry.rglob("*")


def _holds_recent_files(record: Path, now: float) -> bool:
    """The session made a file here younger than ``OUTPUT_KEEP_DAYS``."""
    try:
        return any(p.is_file() and now - p.stat().st_mtime < OUTPUT_KEEP_DAYS * 86400 for p in _session_files(record))
    except OSError:
        return False


def _cleanup_records(record_type: str, max_keep: int) -> int:
    """Delete oldest records beyond max_keep. Returns count deleted."""
    import shutil

    root = get_default_records_root() / record_type
    if not root.is_dir():
        return 0

    dirs = [d for d in root.iterdir() if d.is_dir()]
    if len(dirs) <= max_keep:
        return 0
    # What a session made is what its person comes back for: a record holding such a file newer than
    # ``OUTPUT_KEEP_DAYS`` is outside the count cap (``answer.value.save(path)`` is the durable copy).
    now = time.time()
    dirs = [d for d in dirs if not _holds_recent_files(d, now)]
    if len(dirs) <= max_keep:
        return 0

    def _safe_mtime(d):
        try:
            return d.stat().st_mtime
        except FileNotFoundError:
            return float("inf")

    dirs.sort(key=_safe_mtime)
    to_delete = dirs[: len(dirs) - max_keep]

    deleted = 0
    for d in to_delete:
        try:
            shutil.rmtree(d, ignore_errors=True)
            deleted += 1
        except Exception:
            pass
    return deleted


def run_old_record_cleanup() -> None:
    """Called once at startup in a background daemon thread."""
    shell_deleted = _cleanup_records("shell", MAX_SHELL_RECORDS)
    ap_deleted = _cleanup_records("agentic_process", MAX_AGENTIC_RECORDS)
    if shell_deleted or ap_deleted:
        print(f"  Old record cleanup: removed {shell_deleted} shell + {ap_deleted} agentic_process records")
