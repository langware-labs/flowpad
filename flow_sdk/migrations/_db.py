"""The instance's SQLite store, as a hand-run migration opens it.

One helper so a migration never carries its own copy of the path lookup, the open and the
"does this table exist yet" probe (a fresh instance runs migrations before the server made its schema).
"""

from __future__ import annotations

from pathlib import Path


def db_path() -> Path:
    from flow_sdk.instance_settings import get_instance_settings

    return Path(get_instance_settings().db_path)


def open_db(db: Path | None = None):
    from flow_sdk.db.drivers.sqlite.connection import open_sqlite

    return open_sqlite(str(db or db_path()))


def has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


__all__ = ["db_path", "has_table", "open_db"]
