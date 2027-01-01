from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

import flow_sdk.builtin.faas.scan_indexer as scan_indexer
import flow_sdk.fs_store.asset_occurrences as occurrence_module
import flow_sdk.fs_store.indexer.registrations  # noqa: F401
from flow_sdk.builtin.faas.scan_indexer import _project_nodes
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.fs_store.schema_registry import SchemaRegistry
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


def _write_session(folder: Path, number: int) -> FSRef:
    """Session ``number``, changed later than every lower one."""
    path = folder / f"687e6011-3912-4933-817d-787b735ef91{number}.jsonl"
    path.write_text(f'{{"type": "user", "cwd": "/w", "sessionId": "{path.stem}"}}\n', encoding="utf-8")
    os.utime(path, (1_700_000_000 + number, 1_700_000_000 + number))
    return FSRef(path, record_type=RecordType.CLAUDE_SESSION)


class _GatedWalk:
    """The indexer's ``scan``, held until ``gate`` opens."""

    def __init__(self, nodes: list[FSRef]) -> None:
        self.nodes, self.gate, self.walks, self.error = nodes, asyncio.Event(), 0, None

    async def scan(self, _opts) -> list[FSRef]:
        self.walks += 1
        await self.gate.wait()
        if self.error is not None:
            raise self.error
        return list(self.nodes)


@pytest.mark.asyncio
async def test_a_page_opened_twice_shares_the_running_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two sets of scans side by side held every other request for more than 15s."""
    walk = _GatedWalk([_write_session(tmp_path, 1)])
    monkeypatch.setattr(scan_indexer, "get_shared_indexer", lambda: walk)

    async def open_twice() -> list[asyncio.Task]:
        opened = [asyncio.create_task(scan_indexer.scan_resources_from_indexer("claude_session", None)) for _ in range(2)]
        await asyncio.sleep(0.01)
        return opened

    left, stayed = await open_twice()
    assert walk.walks == 1
    left.cancel()  # the first page goes away; the second still gets its answer
    walk.gate.set()
    assert (await stayed)["total_count"] == 1

    # Nothing outlives the scan: not its answer, and not an error.
    walk.nodes.append(_write_session(tmp_path, 2))
    walk.error = OSError("disk went away")
    failed = await asyncio.gather(*await open_twice(), return_exceptions=True)
    assert [type(error) for error in failed] == [OSError, OSError]
    walk.error = None
    assert (await scan_indexer.scan_resources_from_indexer("claude_session", None))["total_count"] == 2


@pytest.mark.asyncio
async def test_a_page_of_sessions_reads_only_its_own_transcripts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first 100 sessions cost a read of every transcript on the machine: 5.5 GB."""
    walk = _GatedWalk([_write_session(tmp_path, number) for number in (2, 4, 1, 3)])
    walk.gate.set()
    monkeypatch.setattr(scan_indexer, "get_shared_indexer", lambda: walk)
    info = SchemaRegistry.get(str(EntityType.CLAUDE_SESSION))
    listing_fn, read = info.listing_fn, []
    monkeypatch.setattr(info, "listing_fn", lambda ref, rid: read.append(rid[-1]) or listing_fn(ref, rid))

    page = await scan_indexer.scan_resources_from_indexer("claude_session", None, limit=1, offset=1)

    assert [item["id"][-1] for item in page["items"]] == ["3"]
    assert (page["total_count"], page["has_more"]) == (4, True)
    assert read == ["4", "3"]
