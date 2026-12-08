"""Bad-data evidence: which version wrote each row, and the bug fixes shipped since.

    python3 data_history.py <entity type> <name>      e.g.  python3 data_history.py project ai-course

Prints every row of that type whose name matches (case and separators ignored), the Flowpad version
that ran on the day it was created (from the server logs), and the BUG_FIXES.md entries of every
release after that version up to the running one. Read-only. Stdlib only.
"""

from __future__ import annotations

import os
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
RELEASES = HERE.parents[2] / "releases"  # flowpad_assistant/releases, beside .claude/
# This instance's own folder (the worker runs with FLOW_INSTANCE pinned; FLOW_HOME moves the root).
ROOT = Path(os.environ.get("FLOW_HOME") or Path.home() / ".flow")
INSTANCE = ROOT / "instances" / os.environ.get("FLOW_INSTANCE", "prod")
VERSION = re.compile(r"version=(\d+\.\d+\.\d+)")


def _key(name: str) -> str:
    return re.sub(r"[\s_-]+", "-", (name or "").strip().lower())


def _v(text: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.match(r"\d+\.\d+\.\d+", text).group().split("."))


def rows(entity_type: str, name: str) -> list[tuple[str, str, str]]:
    db = sqlite3.connect(f"file:{INSTANCE / 'flowpad.db'}?mode=ro", uri=True)  # reads the WAL
    found = db.execute(
        "select id, json_extract(data,'$.name'), created_date from entities where type=?", (entity_type,)
    ).fetchall()
    return sorted((r for r in found if _key(r[1]) == _key(name)), key=lambda r: r[2] or "")


def versions_on(day: datetime) -> list[str]:
    logs = INSTANCE / "logs" / "server"
    seen: set[str] = set()
    for log in logs.glob(f"{day.day}{day:%b%Y}_*.log"):
        seen.update(VERSION.findall(log.read_text(errors="ignore")))
    return sorted(seen, key=_v)


def fixes_after(version: str, running: str) -> list[tuple[str, str]]:
    out = []
    for folder in sorted((p for p in RELEASES.iterdir() if re.fullmatch(r"\d+\.\d+\.\d+", p.name)), key=lambda p: _v(p.name)):
        if _v(version) < _v(folder.name) <= _v(running) and (folder / "BUG_FIXES.md").is_file():
            for line in (folder / "BUG_FIXES.md").read_text(encoding="utf-8").splitlines():
                if line.startswith("- "):
                    out.append((folder.name, line[2:]))
    return out


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    running = max((p.name for p in RELEASES.iterdir() if re.fullmatch(r"\d+\.\d+\.\d+", p.name)), key=_v)
    try:
        from flow_sdk._version import __version__ as running  # noqa: PLC0415 — the installed one, when importable
    except Exception:  # noqa: BLE001
        pass
    print(f"instance {INSTANCE.name}, running {running}\n")
    print("| row | created | version that wrote it |")
    newest = None  # the version that wrote the latest row — the one that made the duplicate
    for row_id, row_name, created in rows(sys.argv[1], sys.argv[2]):
        day = datetime.fromisoformat((created or "")[:19]) if created else None
        found = versions_on(day) if day else []
        print(f"| {row_id} ({row_name}) | {created} | {', '.join(found) or 'unknown (no server log that day)'} |")
        newest = found[0] if found else newest
    if newest:
        print(f"\nBug fixes shipped after {newest} up to {running}:")
        for version, entry in fixes_after(newest, running):
            print(f"- [{version}] {entry}")


if __name__ == "__main__":
    main()
