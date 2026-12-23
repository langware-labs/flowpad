"""Boot lift: a WhatsApp Web source stamped with a NAME is emptied, so its next read stamps the number.

The reader used to name the signed-in account as the page printed it -- a profile name on one run, "You" or the
phone number on another -- and the first name it gave was stamped as the account. A later read that spelled the same
account differently then failed as ``account_changed`` and parked the channel. The reader now reports the number
only (``ConnectorProfile.account_form``), so a stamp that holds no number can never match again: it is emptied here
and written by the first read (``DriverRuntime._confirm``), and a source already parked by it is woken.
``account_key`` is left as it is: it scopes the ids of what the source already ingested.
Runs before anything reads a source. Cheap on every later boot: no such source holds a nameless stamp.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

#: An identity that is a phone number: digits only, as the reader now reports it.
_IS_NUMBER = "length(value) BETWEEN 7 AND 15 AND value NOT GLOB '*[^0-9]*'"

_STAMPED_BY_NAME = f"""
type = 'data_source' AND json_extract(data, '$.provider') = 'agent'
AND lower(json_extract(data, '$.config.connector')) = 'whatsapp'
AND json_array_length(coalesce(json_extract(data, '$.account_identities'), '[]')) > 0
AND NOT EXISTS (SELECT 1 FROM json_each(data, '$.account_identities') WHERE {_IS_NUMBER})"""

_WAKE = f"""
UPDATE entities SET data = json_set(
    data,
    '$.health', CASE WHEN json_extract(data, '$.last_synced_at') IS NULL THEN 'never_synced' ELSE 'ok' END,
    '$.error_code', NULL, '$.error_detail', NULL, '$.consecutive_failures', 0, '$.next_poll_at', NULL
)
WHERE {_STAMPED_BY_NAME} AND json_extract(data, '$.error_code') = 'account_changed'"""

_EMPTY = f"UPDATE entities SET data = json_set(data, '$.account_identities', json('[]')) WHERE {_STAMPED_BY_NAME}"


@dataclass
class Report:
    dry_run: bool = True
    moved: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        verb = "would reset" if self.dry_run else "reset"
        out = [f"agent phone identity: {verb} {len(self.moved)} source(s)"]
        if self.failed:
            out.append("agent phone identity: NOT reset: " + ", ".join(self.failed))
        return out


async def lift(*, dry_run: bool = True, db_path: str | None = None) -> Report:
    from flow_sdk.db.drivers.sqlite.connection import open_sqlite  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    report = Report(dry_run=dry_run)
    conn = open_sqlite(db_path or str(get_instance_settings().db_path))
    try:
        report.moved = [rid[:8] for (rid,) in conn.execute(f"SELECT id FROM entities WHERE {_STAMPED_BY_NAME}")]
        if report.moved and not dry_run:
            # The wake first: it finds its rows by the stamp the second statement empties.
            conn.execute(_WAKE)
            conn.execute(_EMPTY)
            conn.commit()
    except sqlite3.Error as e:  # boot goes on; the source stays parked and the next boot tries again
        report.failed.append(str(e))
    finally:
        conn.close()
    return report
