"""The boot lift re-stamps a ``conversations`` source stamped as its Agent with the agent's Identity, and wakes one
already parked by the old stamp."""

import json
import sqlite3

import pytest

from flow_sdk.migrations.migration_2026_12_conversations_identity import lift

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(10)]  # do not increase timeout without approval

AGENT = "11111111-1111-4111-8111-111111111111"
IDENTITY = "44444444-4444-4444-8444-444444444444"
OTHER = "99999999-9999-4999-8999-999999999999"


def _stamp(account: str, provider: str = "conversations", **state) -> dict:
    return {"provider": provider, "account_key": account, "account_identities": [account], **state}


PARKED = _stamp(AGENT, health="config_error", error_code="account_changed", error_detail="signed in as ...")
ROWS = {
    "healthy": _stamp(AGENT, health="ok"),
    "parked": {**PARKED, "consecutive_failures": 3, "last_synced_at": "2026-09-06T10:00:00+00:00"},
    "never-read": PARKED,
    "other-account": _stamp(OTHER, health="ok"),
    "other-driver": _stamp(AGENT, provider="slack", health="ok"),
}
STAMPED_AS_AGENT = ("healthy", "parked", "never-read")


def _database(path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE entities (id TEXT, type TEXT, data TEXT)")
    conn.execute("INSERT INTO entities VALUES (?, 'agent', '{}')", (AGENT,))
    for rid, data in ROWS.items():
        conn.execute("INSERT INTO entities VALUES (?, 'data_source', ?)", (rid, json.dumps(data)))
    conn.commit()
    return conn


def _stored(conn: sqlite3.Connection) -> dict:
    return {rid: json.loads(data) for rid, data in conn.execute("SELECT id, data FROM entities")}


@pytest.mark.parametrize(("signed_in_as", "identities"), [(IDENTITY, [IDENTITY]), (None, [])])
async def test_an_agent_stamp_becomes_the_identity_and_its_parked_source_wakes(
    tmp_path, monkeypatch, signed_in_as, identities
):
    """Signed out, the stamp is emptied instead: the first read writes it."""
    monkeypatch.setattr("flow_sdk.sources.hub_conversations.try_read_agent_login", lambda: signed_in_as)
    db = tmp_path / "f.db"
    conn = _database(db)

    assert len((await lift(db_path=str(db))).moved) == len(STAMPED_AS_AGENT)
    assert _stored(conn)["parked"] == ROWS["parked"], "a dry run writes nothing"

    report = await lift(dry_run=False, db_path=str(db))

    assert len(report.moved) == len(STAMPED_AS_AGENT) and not report.failed
    stored = _stored(conn)
    for rid in STAMPED_AS_AGENT:
        assert (stored[rid]["account_key"], stored[rid]["account_identities"]) == (signed_in_as or "", identities), rid
    assert (stored["parked"]["health"], stored["never-read"]["health"]) == ("ok", "never_synced")
    for rid in ("parked", "never-read"):
        assert stored[rid]["error_code"] is None and stored[rid]["consecutive_failures"] == 0, rid
    assert stored["other-account"] == ROWS["other-account"]
    assert stored["other-driver"] == ROWS["other-driver"]
    assert not (await lift(dry_run=False, db_path=str(db))).moved
