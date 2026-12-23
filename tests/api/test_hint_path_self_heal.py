"""``GET /graph/<type>/<id>?hint_path=<file>``: a row that is missing is indexed from its file, and
only from that file. Real FastAPI app, real filesystem, real DB; no mocks."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from flow_sdk.db import get_db_driver
from flow_sdk.fs_store.resolve import resolve_asset

pytestmark = pytest.mark.asyncio


def _asset(root: Path, place: str, name: str) -> Path:
    path = root / place.format(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nname: {name}\ndescription: an asset\n---\n# {name}\n", encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("asset_type", "place"),
    [
        ("plan", ".claude/plans/{}.md"),
        ("markdown", "docs/sub/{}.md"),
        ("command", ".claude/commands/{}.md"),
        ("skill", ".claude/skills/{}/SKILL.md"),
    ],
)
async def test_a_missing_row_is_indexed_from_its_file_alone(bootstrapped_client, tmp_path: Path, asset_type, place):
    path, sibling = _asset(tmp_path, place, "asked"), _asset(tmp_path, place, "sibling")
    asked, other = [await resolve_asset(p, write=False) for p in (path, sibling)]

    resp = await bootstrapped_client.get(f"/api/v1/graph/{asset_type}/{asked.id}", params={"hint_path": str(path)})

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["id"] == asked.id
    assert await get_db_driver().get_by_id(other.id, asset_type) is None, "a hint must not start a walk"


async def test_a_hint_to_another_asset_heals_nothing(bootstrapped_client, tmp_path: Path):
    path = _asset(tmp_path, ".claude/plans/{}.md", "another")

    resp = await bootstrapped_client.get(f"/api/v1/graph/plan/{uuid.uuid4()}", params={"hint_path": str(path)})

    assert resp.status_code == 404
    assert await get_db_driver().get_by_id((await resolve_asset(path, write=False)).id, "plan") is None
