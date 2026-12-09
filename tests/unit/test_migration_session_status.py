"""The boot lift moves every saved session to the one status vocabulary, once, dismissed."""

import json
import sqlite3

import pytest

from flow_sdk.migrations.migration_2026_12_session_status import lift

ROWS = {
    "a-new": ({"status": "new"}, "ready"),
    "a-running": ({"status": "running"}, "ready"),
    "a-stopped": ({"status": "stopped"}, "closed"),
    "a-stopping": ({"status": "stopping"}, "closed"),
    "a-starting-pty": ({"status": "starting", "pty_mode": True}, "closed"),
    "a-starting-chat": ({"status": "starting", "pty_mode": False}, "ready"),
    "a-failed-trust": ({"status": "failed", "launch_failure": {"code": "folder_not_trusted"}}, "error.folder_not_trusted"),
    "a-failed-crash": ({"status": "failed"}, "error.crashed"),
    "a-current": ({"status": "ready.done"}, "ready.done"),
}


@pytest.mark.asyncio
async def test_old_lifecycle_words_become_session_statuses(tmp_path):
    db = tmp_path / "f.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE entities (id TEXT, type TEXT, data TEXT)")
    for rid, (data, _) in ROWS.items():
        conn.execute("INSERT INTO entities VALUES (?, 'agentic_process', ?)", (rid, json.dumps(data)))
    conn.execute("INSERT INTO entities VALUES ('task', 'task', ?)", (json.dumps({"status": "running"}),))
    conn.commit()

    report = await lift(dry_run=False, db_path=str(db))
    assert len(report.moved) == len(ROWS) - 1 and not report.failed

    stored = {rid: json.loads(data) for rid, data in conn.execute("SELECT id, data FROM entities")}
    for rid, (_, expected) in ROWS.items():
        assert stored[rid]["status"] == expected, rid
    assert stored["a-running"]["dismissed"] is True
    assert "dismissed" not in stored["a-current"]  # a row already in the new words is left alone
    assert stored["task"]["status"] == "running"  # other entity types are not touched
    assert not (await lift(dry_run=False, db_path=str(db))).moved
