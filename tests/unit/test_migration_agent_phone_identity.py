"""The boot lift empties a WhatsApp Web source's stamp when it holds a name and no number, and wakes one that
stamp already parked: the next read stamps the number."""

import json
import sqlite3

import pytest

from flow_sdk.migrations.migration_2026_12_agent_phone_identity import lift

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(10)]  # do not increase timeout without approval


def _source(identities, connector="whatsapp", provider="agent", **state) -> dict:
    return {"provider": provider, "config": {"connector": connector}, "account_key": connector, "account_identities": identities, **state}


PARKED = {"health": "config_error", "error_code": "account_changed", "error_detail": "signed in as 972501234567; this channel reads whatsapp"}
ROWS = {
    "as-prod": _source(["Eran"], **PARKED, consecutive_failures=1, last_synced_at="2026-12-15T17:08:00+00:00"),
    "named-ok": _source(["Eran"], health="ok"),
    "numbered": _source(["972501234567"], health="ok"),
    "numbered-parked": _source(["972501234567"], **PARKED),
    "never-read": _source([], health="never_synced"),
    "linkedin": _source(["Dana Levi"], connector="linkedin", health="ok"),
    "other-driver": _source(["Eran"], provider="whatsapp", health="ok"),
}
NAMED = ("as-prod", "named-ok")


def _database(path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE entities (id TEXT, type TEXT, data TEXT)")
    for rid, data in ROWS.items():
        conn.execute("INSERT INTO entities VALUES (?, 'data_source', ?)", (rid, json.dumps(data)))
    conn.commit()
    return conn


def _stored(conn: sqlite3.Connection) -> dict:
    return {rid: json.loads(data) for rid, data in conn.execute("SELECT id, data FROM entities")}


async def test_a_stamp_that_holds_no_number_is_emptied_and_its_parked_source_wakes(tmp_path):
    db = tmp_path / "f.db"
    conn = _database(db)

    assert sorted((await lift(db_path=str(db))).moved) == sorted(NAMED)
    assert _stored(conn) == ROWS, "a dry run writes nothing"

    report = await lift(dry_run=False, db_path=str(db))
    assert sorted(report.moved) == sorted(NAMED) and not report.failed
    stored = _stored(conn)
    for rid in NAMED:
        assert (stored[rid]["account_key"], stored[rid]["account_identities"]) == ("whatsapp", []), rid
    woken = stored["as-prod"]
    assert (woken["health"], woken["error_code"], woken["error_detail"], woken["consecutive_failures"]) == ("ok", None, None, 0)
    assert woken["last_synced_at"] == ROWS["as-prod"]["last_synced_at"]
    for rid in set(ROWS) - set(NAMED):
        assert stored[rid] == ROWS[rid], rid
    assert not (await lift(dry_run=False, db_path=str(db))).moved, "nothing left to move"
