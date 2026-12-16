"""Boot lift: a ``conversations`` source stamped as its Agent is stamped as the agent's Identity.

The driver used to read through the Agent's router and stamped the AGENT's id on the source; it now reads as the
agent's Identity, so the old stamp fails every read as ``account_changed``. The new stamp is the Identity this machine
is signed in as; signed out, it is emptied and written again by the first read (``identify``). Only a stamp that is an
agent's id is rewritten, and a source already parked by it is woken.
Runs before anything reads a source. Cheap on every later boot: no source is stamped with an agent.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field

_STAMPED_AS_AGENT = (
    "type = 'data_source' AND json_extract(data, '$.provider') = 'conversations'"
    " AND json_extract(data, '$.account_key') IN (SELECT id FROM entities WHERE type = 'agent')"
)

_RESTAMP = f"""
UPDATE entities SET data = json_set(data, '$.account_key', ?, '$.account_identities', json(?))
WHERE {_STAMPED_AS_AGENT}"""

_WAKE = f"""
UPDATE entities SET data = json_set(
    data,
    '$.health', CASE WHEN json_extract(data, '$.last_synced_at') IS NULL THEN 'never_synced' ELSE 'ok' END,
    '$.error_code', NULL, '$.error_detail', NULL, '$.consecutive_failures', 0, '$.next_poll_at', NULL
)
WHERE {_STAMPED_AS_AGENT} AND json_extract(data, '$.error_code') = 'account_changed'"""


@dataclass
class Report:
    dry_run: bool = True
    moved: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        verb = "would reset" if self.dry_run else "reset"
        out = [f"conversations identity: {verb} {len(self.moved)} source(s)"]
        if self.failed:
            out.append("conversations identity: NOT reset: " + ", ".join(self.failed))
        return out


async def lift(*, dry_run: bool = True, db_path: str | None = None) -> Report:
    from flow_sdk.db.drivers.sqlite.connection import open_sqlite  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415
    from flow_sdk.sources.hub_conversations import try_read_agent_login  # noqa: PLC0415

    report = Report(dry_run=dry_run)
    conn = open_sqlite(db_path or str(get_instance_settings().db_path))
    try:
        report.moved = [rid[:8] for (rid,) in conn.execute(f"SELECT id FROM entities WHERE {_STAMPED_AS_AGENT}")]
        if report.moved and not dry_run:
            # The wake first: it finds its rows by the stamp the second statement replaces.
            conn.execute(_WAKE)
            identity = try_read_agent_login() or ""
            conn.execute(_RESTAMP, (identity, json.dumps([identity] if identity else [])))
            conn.commit()
    except sqlite3.Error as e:  # boot goes on; the source stays parked and the next boot tries again
        report.failed.append(str(e))
    finally:
        conn.close()
    return report
