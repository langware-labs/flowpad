"""Boot lift: a session's saved ``status`` moves from the old lifecycle words to the one session status.

The old words (``new / starting / running / stopping / stopped / failed``) said only whether the
worker's container was up; the status is now the dot path in ``session_status``. Each row is mapped
once, in one UPDATE, BEFORE the startup reconcile reads them:

    new → ready        running → ready         stopping, stopped → closed
    starting → closed (terminal) / ready (chat)  failed → error.<launch code>, else error.crashed

Every moved row is ``dismissed``: what happened before the upgrade is not news, so the "needs you"
menu does not fill with every old finished chat. Cheap on every later boot: no row holds an old word.
Approved by the user (2026-12-01).
"""

from __future__ import annotations

from dataclasses import dataclass, field

_OLD = ("new", "starting", "running", "stopping", "stopped", "failed")

_NEW_STATUS = """
CASE json_extract(data, '$.status')
    WHEN 'new' THEN 'ready'
    WHEN 'running' THEN 'ready'
    WHEN 'stopping' THEN 'closed'
    WHEN 'stopped' THEN 'closed'
    WHEN 'starting' THEN CASE WHEN COALESCE(json_extract(data, '$.pty_mode'), 1) THEN 'closed' ELSE 'ready' END
    WHEN 'failed' THEN CASE
        WHEN COALESCE(json_extract(data, '$.launch_failure.code'), 'cli_crashed') IN ('cli_crashed', '')
            THEN 'error.crashed'
        ELSE 'error.' || json_extract(data, '$.launch_failure.code')
    END
END"""


@dataclass
class Report:
    dry_run: bool = True
    moved: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [f"session status: {'would move' if self.dry_run else 'moved'} {len(self.moved)} session(s)"]
        if self.failed:
            out.append("session status: NOT moved: " + ", ".join(self.failed))
        return out


async def lift(*, dry_run: bool = True, db_path: str | None = None) -> Report:
    from flow_sdk.db.drivers.sqlite.connection import open_sqlite  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    report = Report(dry_run=dry_run)
    marks = ",".join("?" * len(_OLD))
    where = f"type = 'agentic_process' AND json_extract(data, '$.status') IN ({marks})"
    conn = open_sqlite(db_path or str(get_instance_settings().db_path))
    try:
        report.moved = [rid[:8] for (rid,) in conn.execute(f"SELECT id FROM entities WHERE {where}", _OLD)]
        if report.moved and not dry_run:
            conn.execute(
                f"UPDATE entities SET data = json_set(data, '$.status', {_NEW_STATUS}, '$.dismissed', json('true'))"
                f" WHERE {where}",
                _OLD,
            )
            conn.commit()
    except Exception as e:  # noqa: BLE001 — boot goes on; the rows keep their old words and read as closed
        report.failed.append(str(e))
    finally:
        conn.close()
    return report
