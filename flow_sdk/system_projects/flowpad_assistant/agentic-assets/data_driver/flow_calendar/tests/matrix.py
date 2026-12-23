"""The ``flow_calendar`` source's case in the data source matrix: one person's own Flowpad events.

Nothing is doubled — the entries are the record. ``prepare`` makes one event on the new source, so a
sync lists (and ingests) at least one item.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from flow_sdk.api.api_types.identifier import mint_uuid

PRINCIPAL = f"user:{mint_uuid()}"


@contextmanager
def case(monkeypatch, tmp_path):
    async def prepare(source_id: str) -> dict:
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

        start = datetime.now(timezone.utc) + timedelta(days=1)
        source = await DataSource.get_one({"id": source_id})
        await source.create_item({"title": "Matrix event", "start": start.isoformat(),
                                  "end": (start + timedelta(minutes=30)).isoformat()})
        return {}

    yield {"config": {"principal": PRINCIPAL}, "min_items": 1, "prepare": prepare}
