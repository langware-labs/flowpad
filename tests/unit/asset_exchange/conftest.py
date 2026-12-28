"""One conversation, as this machine's person (Noa) has it. The others are their messages.

What somebody else shares is made by the real verb and the real packer in a project folder that stands for their
machine, and that folder and its rows are gone before the message arrives: nothing here can be found through them.
Only the hub is not real: its download answers the packed bundle, and nothing is published unless a test says so."""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import flow_sdk.models.entities  # noqa: F401 — full registry
from flow_sdk._compat import UTC
from flow_sdk.app.actions.flow_message_action import _download_and_unpack_bundle
from flow_sdk.asset_exchange import hub, status
from flow_sdk.asset_exchange.possession import describe
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import BODY_FILENAME, BodyStatus, FlowMessage, value_attachment
from flow_sdk.builtin.flow_message_bundle import _reindex_root, pack_bundle
from flow_sdk.builtin.project import Project
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.fs_store.schema_registry import SchemaRegistry
from flow_sdk.schema.data_spec.asset_exchange_spec import AssetExchangeLine, ExchangedAsset


@dataclass(frozen=True)
class Someone:
    id: str
    name: str


DANA = Someone("11111111-aaaa-4bbb-9ccc-0000000000d1", "Dana Levi")
OMER = Someone("11111111-aaaa-4bbb-9ccc-0000000000a1", "Omer Katz")


async def row_at(type_name: str, path: Path):
    """The indexed row of the asset at ``path``, a folder or a file."""
    cls = SchemaRegistry.get_entity_cls(type_name)
    for candidate in [path, *(p for p in path.iterdir() if p.is_file())] if path.is_dir() else [path]:
        for form in {str(candidate), str(candidate.resolve())}:
            if (row := await cls.get_one({"asset_ref": form})) is not None:
                return row
    return None


@dataclass
class Room:
    tmp: Path
    conversation: Conversation
    #: What the hub would answer a download with.
    bundles: dict[str, bytes] = field(default_factory=dict)
    clock: int = 0

    async def folder(self, name: str) -> Project:
        """A project of this machine, or of somebody else's until ``erase``."""
        root = self.tmp / name
        root.mkdir(parents=True, exist_ok=True)
        project = Project(name=f"{name}-{uuid.uuid4().hex[:8]}", fs_storage_mount_path=str(root))
        await project.save(notify=False)
        return project

    async def index(self, project: Project, type_name: str, path: Path):
        await _reindex_root(Path(project.fs_storage_mount_path), RecordType.REAL_PROJECT_CWD, project_id=str(project.id))
        row = await row_at(type_name, path)
        assert row is not None, f"no {type_name} was indexed at {path}"
        return row

    async def says(self, who: Someone, kind: str, asset, **more) -> FlowMessage:
        """A message of somebody else that carries one value and no files."""
        value = {"asset": asset.model_dump(mode="json", exclude_defaults=True), **more}
        return await self._place(FlowMessage(
            id=str(uuid.uuid4()), text=f"{kind} {asset.label}", attachment=[value_attachment(kind, asset.id, value)]
        ), who)

    async def _place(self, message: FlowMessage, who: Someone) -> FlowMessage:
        self.clock += 1
        message.conversation_id = str(self.conversation.id)
        message.sender_id, message.sender_name, message.remote = who.id, who.name, True
        message.sent_at = datetime(2026, 12, 1, tzinfo=UTC) + timedelta(minutes=self.clock)
        await message.save(notify=False)
        return message

    async def packed(self, who: Someone, *shared) -> FlowMessage:
        """``who`` shares on their machine: the message as it left it, its files on the hub, their machine gone."""
        sent = await self.conversation.assets.share(shared[0])
        sent.sender_id, sent.sender_name = who.id, who.name
        self.bundles[str(sent.id)] = (await pack_bundle(sent, self.tmp / "sent")).read_bytes()
        await FlowMessage.delete(sent)
        for row in shared:
            await row.destroy()
        return sent

    async def danas(self, type_name: str, make: "Callable[[Path], Path]") -> "tuple[ExchangedAsset, FlowMessage]":
        """An asset of Dana's, and her share of it as it left her machine; her machine is gone."""
        dana = await self.folder("dana")
        row = await self.index(dana, type_name, make(Path(dana.fs_storage_mount_path)))
        asset, share = await describe(row), await self.packed(DANA, row)
        erase(dana)
        return asset, share

    async def arrives(self, sent: FlowMessage, who: Someone, stored: BodyStatus = BodyStatus.READY) -> FlowMessage:
        """The message, then its files, the way live delivery and the catch-up after being offline both bring them.
        ``stored``: what this machine last heard of its files."""
        sent.body_status, sent.attachment_filename = stored, BODY_FILENAME
        message = await self._place(FlowMessage.model_validate(sent.model_dump(mode="json", exclude={"expand"})), who)
        await _download_and_unpack_bundle(str(message.id), BODY_FILENAME, body_status=BodyStatus.READY)
        return message

    async def line(self, asset) -> AssetExchangeLine:
        return next(line for line in await self.conversation.assets.list() if line.asset.typeid == asset.typeid)


@pytest.fixture
async def room(tmp_path, monkeypatch, tmp_records_root, fresh_user_scope):
    conversation = Conversation(id=str(uuid.uuid4()), title="Release 2.4")
    conversation.members = [
        {"user_id": DANA.id, "name": DANA.name}, {"user_id": OMER.id, "name": OMER.name},
    ]
    await conversation.save(notify=False)
    here = Room(tmp_path, conversation)

    async def download(type_name, entity_id, *_a, **_k):  # noqa: ARG001
        return here.bundles.get(str(entity_id))

    monkeypatch.setattr(HubProxy, "download", staticmethod(download))
    for memory in (hub._ANSWERS, status._FAILED, status._INSTALLING):
        memory.clear()
    return here


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def write_skill(root: Path, name: str, body: str = "Do it.") -> Path:
    folder = root / ".claude/skills" / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n---\n\n{body}\n", encoding="utf-8")
    return folder


def write_web_app(root: Path, page: str = "<!doctype html><title>Review board</title>", **said) -> Path:
    folder = root / "agentic-assets/webapp/review-board"
    write_json(folder / "webapp.json", {"name": "review-board", "title": "Review board", **said})
    (folder / "index.html").write_text(page)
    return folder


def write_channel(root: Path) -> Path:
    folder = root / "agentic-assets/data_driver/pager"
    write_json(folder / "data_driver.json", {"schema": 1, "name": "pager", "ns": "axtest", "title": "Pager"})
    (folder / "source.py").write_text(
        "from flow_sdk.sources.families import RecordSource\n\n\nclass Pager(RecordSource):\n    provider = \"pager\"\n"
    )
    return folder


def erase(project: Project) -> None:
    shutil.rmtree(str(project.fs_storage_mount_path))
