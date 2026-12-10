from __future__ import annotations

from pathlib import Path

import pytest

import flow_sdk.fs_store.asset_occurrences as occurrence_module
import flow_sdk.fs_store.indexer.registrations  # noqa: F401
from flow_sdk.builtin.faas.scan_indexer import _project_nodes
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.schema.types import EntityType


@pytest.mark.asyncio
async def test_projection_uses_primary_and_exposes_all_occurrences(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    asset_id = "687e6011-3912-4933-817d-787b735ef917"
    a = tmp_path / "a.md"
    b = tmp_path / "b.md"
    body = f"---\nid: {asset_id}\n---\n# duplicate\n"
    a.write_text(body, encoding="utf-8")
    b.write_text(body, encoding="utf-8")
    monkeypatch.setattr(
        occurrence_module, "_trusted_birth_time", lambda _path: None,
    )

    items = await _project_nodes(
        [
            FSRef(b, record_type=RecordType.MARKDOWN),
            FSRef(a, record_type=RecordType.MARKDOWN),
        ],
        EntityType.MARKDOWN,
        "markdown",
        "system_resource_claude_markdown",
    )

    assert len(items) == 1
    assert items[0]["id"] == asset_id
    assert items[0]["duplicate_count"] == 1
    assert [item["path"] for item in items[0]["asset_occurrences"]] == [
        str(a.resolve()),
        str(b.resolve()),
    ]


@pytest.mark.asyncio
async def test_records_are_read_off_the_event_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A read parses the file (a whole transcript, for a session); on the loop it stalled every request."""
    import threading

    from flow_sdk.fs_store.schema_registry import SchemaRegistry

    page = tmp_path / "page.md"
    page.write_text("---\nid: 687e6011-3912-4933-817d-787b735ef917\n---\n# page\n", encoding="utf-8")
    info = SchemaRegistry.get(str(EntityType.MARKDOWN))
    read = info.from_disk_fn
    ran_on = []

    def from_disk(*args, **kwargs):
        ran_on.append(threading.current_thread())
        return read(*args, **kwargs)

    monkeypatch.setattr(info, "from_disk_fn", from_disk)
    await _project_nodes(
        [FSRef(page, record_type=RecordType.MARKDOWN)], EntityType.MARKDOWN, "markdown", "system_resource_claude_markdown"
    )
    assert ran_on and threading.current_thread() not in ran_on


@pytest.mark.asyncio
async def test_identities_are_resolved_off_the_event_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An identity reads the file's head (a session's first lines); for every session on the machine
    that stalled the loop 2.7s while the Claude Code status screen listed them."""
    import threading

    import flow_sdk.builtin.faas.scan_indexer as scan_indexer

    page = tmp_path / "page.md"
    page.write_text("---\nid: 687e6011-3912-4933-817d-787b735ef917\n---\n# page\n", encoding="utf-8")
    resolve = scan_indexer.resolve_ref_identity
    ran_on = []

    def resolve_ref_identity(*args, **kwargs):
        ran_on.append(threading.current_thread())
        return resolve(*args, **kwargs)

    monkeypatch.setattr(scan_indexer, "resolve_ref_identity", resolve_ref_identity)
    await _project_nodes(
        [FSRef(page, record_type=RecordType.MARKDOWN)], EntityType.MARKDOWN, "markdown", "system_resource_claude_markdown"
    )
    assert ran_on and threading.current_thread() not in ran_on


@pytest.mark.asyncio
async def test_a_session_listing_does_not_parse_the_transcripts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``content`` is the index's (behind its skip-fresh gate); a listing that parsed it read all 11 GB
    of a heavy machine's transcripts per request and starved every other request for 20s."""
    import flow_sdk.transcript_analyzer as transcript_analyzer

    session = tmp_path / "687e6011-3912-4933-817d-787b735ef917.jsonl"
    session.write_text('{"type": "user", "cwd": "/w", "sessionId": "687e6011-3912-4933-817d-787b735ef917"}\n')
    parsed = []
    monkeypatch.setattr(transcript_analyzer, "worker_summary_log", lambda *a, **k: parsed.append(a) or "")
    [listed] = await _project_nodes(
        [FSRef(session, record_type=RecordType.CLAUDE_SESSION)], EntityType.CLAUDE_SESSION, "claude_session",
        "system_resource_claude_claude_session",
    )
    assert listed["session_id"] == session.stem and not parsed
