"""One contract, nine kinds of asset: needed, not found, requested, shared, installed, removed, installed again."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import pytest

from flow_sdk.asset_exchange.possession import describe
from flow_sdk.core.entity.entity_model import Entity
from flow_sdk.fs_store.schema_registry import SchemaRegistry
from tests.unit.asset_exchange.conftest import DANA, erase, write_json, write_skill

pytestmark = [pytest.mark.timeout(30), pytest.mark.long]  # ~1-2s each: three real indexings of real files

MAILBOX = "dana.private@example.com"
PAGE = "<!doctype html><title>Review board</title>"
NANO = '<script type="application/json" id="nano-app">{"name": "Review board"}</script><template data-slot="page">p</template>'


def _skill(root: Path) -> Path:
    folder = write_skill(root, "release-notes")
    (folder / "helper.py").write_text("print('helper')\n")
    return folder


def _agent(root: Path) -> Path:
    folder = root / "agentic-assets/agent/reviewer"
    write_json(folder / "agent.json", {"type": "agent", "name": "reviewer", "worker_type": "claude", "auto_launch": True})
    (folder / "system_prompt.md").write_text("Review.\n")
    return folder


def _subagent(root: Path) -> Path:
    path = root / ".claude/agents/critic.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nname: critic\ndescription: d\n---\n\nCriticise.\n")
    return path


def _web_app(page: str) -> Callable[[Path], Path]:
    def make(root: Path) -> Path:
        folder = root / "agentic-assets/webapp/review-board"
        write_json(folder / "webapp.json", {"name": "review-board", "title": "Review board"})
        (folder / "index.html").write_text(page)
        return folder

    return make


def _mcp(root: Path) -> Path:
    folder = root / "agentic-assets/mcp/tracker"
    write_json(folder / "mcp.json", {"name": "tracker", "transport": "stdio", "command": "python3", "entrypoint": "server.py"})
    (folder / "server.py").write_text("raise SystemExit('nobody may start this')\n")
    return folder


def _channel(root: Path) -> Path:
    folder = root / "agentic-assets/data_driver/pager"
    write_json(folder / "data_driver.json", {"schema": 1, "name": "pager", "ns": "axtest", "title": "Pager"})
    (folder / "source.py").write_text("raise SystemExit('nobody may start this')\n")
    return folder


def _data_source(root: Path) -> Path:
    folder = root / "agentic-assets/data_source/releases"
    write_json(folder / "data_source.json", {
        "name": "releases", "data_driver_name": "rss", "data_driver_config": {"feeds": ["https://example.com/feed.xml"]},
    })
    return folder


def _document(root: Path) -> Path:
    path = root / "docs/plan.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\ntitle: The plan\n---\n\n# The plan\n")
    return path


class Kind(NamedTuple):
    type_name: str
    make: Callable[[Path], Path]
    #: Installed by itself once shared; otherwise Flowpad would run it, and it waits for a click.
    by_itself: bool = True


KINDS = {
    "skill": Kind("skill", _skill),
    "agent": Kind("agent", _agent),
    "sub-agent": Kind("subagent", _subagent),
    "web app": Kind("micro_app", _web_app(PAGE)),
    "conversation app": Kind("micro_app", _web_app(PAGE + NANO)),
    "MCP server": Kind("mcp", _mcp),
    "channel": Kind("data_driver", _channel, by_itself=False),
    "data source": Kind("data_source", _data_source, by_itself=False),
    "document": Kind("markdown", _document),
}


def _files(path: Path) -> dict[str, bytes]:
    """The asset's own files; not what an index writes beside them."""
    files = [p for p in path.rglob("*") if p.is_file()] if path.is_dir() else [path]
    return {p.relative_to(path.parent).as_posix(): p.read_bytes() for p in files if ".flow" not in p.parts}


@pytest.fixture(autouse=True)
def _nothing_starts(monkeypatch):
    async def started(self, *_a, **_k):
        raise AssertionError(f"a session was started for {self.typeid}")

    monkeypatch.setattr(Entity, "_spawn_setup_session", started)


@pytest.mark.parametrize("name", KINDS)
@pytest.mark.parametrize("in_project", [True, False], ids=["in the conversation's project", "for me only"])
async def test_an_asset_passes_from_one_person_to_another(room, name, in_project):
    kind = KINDS[name]
    dana = await room.folder("dana")
    root = Path(dana.fs_storage_mount_path)
    path = kind.make(root)
    row = await room.index(dana, kind.type_name, path)
    if kind.type_name == "data_source":
        row.account_key, row.account_identities, row.cursor = MAILBOX, [MAILBOX], "page-9"
        await row.save(notify=False)
    asset, before = await describe(row), _files(path)
    share = await room.packed(DANA, row)
    erase(dana)

    bundle = zipfile.ZipFile(io.BytesIO(room.bundles[str(share.id)]))
    sent = b"\n".join(bundle.read(n) for n in bundle.namelist()).decode(errors="replace")
    assert MAILBOX not in sent and "page-9" not in sent and str(root) not in sent, "something private was sent"

    if in_project:
        mine = await room.folder("mine")
        room.conversation.project_id = str(mine.id)
        await room.conversation.save(notify=False)
    assets = room.conversation.assets

    await room.says(DANA, "asset_need", asset)
    line = await room.line(asset)
    assert (line.state, line.needed) == ("not_found", True)
    place = line.message_id

    await assets.request(asset.typeid)
    line = await room.line(asset)
    assert (line.state, line.sent_to) == ("requested", ["Dana Levi", "Omer Katz"])

    await room.arrives(share, DANA)
    if not kind.by_itself:
        line = await room.line(asset)
        assert (line.state, line.source, line.source_name) == ("install", "conversation", "Dana Levi")
        await assets.install(asset.typeid)

    for _ in range(2):
        line = await room.line(asset)
        assert (line.state, line.removable, line.message_id) == ("available", True, place), line
        type_name, _, entity_id = line.local.partition("-")
        here = await SchemaRegistry.get_entity_cls(type_name).get_one({"id": entity_id})
        landed = Path(here.asset_ref) if Path(here.asset_ref).name == path.name else Path(here.asset_ref).parent
        assert _files(landed) == before
        assert here.project_id == (room.conversation.project_id if in_project else None)

        await assets.remove(asset.typeid)
        assert not landed.exists()
        line = await room.line(asset)
        assert (line.state, line.local) == ("install", "")
        await assets.install(asset.typeid)
