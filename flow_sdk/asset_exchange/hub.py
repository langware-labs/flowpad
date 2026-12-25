"""The published copy of an asset: whether the hub has one this person can get, and its files, staged the way a
message's are so the one installer takes them."""

from __future__ import annotations

import asyncio
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from flow_sdk.schema.data_spec.asset_exchange_spec import ExchangedAsset
from flow_sdk.schema.data_spec.project_manifest_spec import PublishedAssetSpec

if TYPE_CHECKING:
    from flow_sdk.builtin.message_attachment import MessageAttachment

#: How long the hub's last word on an asset is shown without asking again.
_FRESH_SECONDS = 60.0
#: Where the published files lie in a message's staging folder, apart from what the message carries.
_FROM_HUB = "from_hub/"


@dataclass(frozen=True)
class HubCopy:
    """One published asset, as the hub tells it, and who published it."""

    entry: PublishedAssetSpec
    source_project_id: str = ""
    published_by: str = ""


@dataclass(frozen=True)
class Answer:
    copy: Optional[HubCopy]
    at: float

    @property
    def stale(self) -> bool:
        return time.monotonic() - self.at > _FRESH_SECONDS


_ANSWERS: dict[str, Answer] = {}


def last_answer(typeid: str) -> Optional[Answer]:
    """What the hub last said about the asset here, without asking it; None when it never answered."""
    return _ANSWERS.get(typeid)


async def ask(typeid: str) -> Optional[HubCopy]:
    """The published copy of the asset, or None: nobody published it, this person may not see it, or nobody can answer
    now — to them these are the same."""
    copy = await _ask(typeid)
    _ANSWERS[typeid] = Answer(copy, time.monotonic())
    return copy


async def _ask(typeid: str) -> Optional[HubCopy]:
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.builtin.project_manifest import PublishRefused, resolve_published_row  # noqa: PLC0415
    from flow_sdk.cli.auth.hub_login import is_logged_in  # noqa: PLC0415
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

    if not is_logged_in():
        return None
    try:
        row = await resolve_published_row(typeid)
        entry = PublishedAssetSpec.model_validate({k: v for k, v in row.items() if k in PublishedAssetSpec.model_fields})
    except (PublishRefused, ValueError):
        return None
    project_id = str(row.get("source_project_id") or "")
    if entry.origin is None:
        return None
    if entry.origin.kind == "local" and await Project.get_one({"id": project_id}) is None:
        return None  # its files never left the publisher's machine
    project = await HubProxy.try_call("GET", "project", project_id) if project_id else None
    owner = (project or {}).get("owner") if isinstance(project, dict) else None
    name = owner.get("name") if isinstance(owner, dict) else ""
    return HubCopy(entry, project_id, str(name or row.get("source_project_name") or ""))


async def stage(asset: ExchangedAsset, copy: HubCopy, *, message_id: str, conversation_id: str):
    """The published files beside the message the asset belongs to, with the ``MessageAttachment`` the installer
    takes. The same asset staged again replaces its files."""
    from flow_sdk.assets.transfer import _attachment_snapshot, pack_tree, portable_rel_path  # noqa: PLC0415
    from flow_sdk.builtin.flow_message_bundle import _stage_attachment  # noqa: PLC0415
    from flow_sdk.builtin.project_manifest import published_files  # noqa: PLC0415
    from flow_sdk.fs_store.operations.flow_message import default_data_dir  # noqa: PLC0415
    from flow_sdk.fs_store.record_paths import record_stem  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    source = await published_files(copy.entry, copy.source_project_id)
    info = SchemaRegistry.get(asset.type)
    root = info.storage_root_for(source)
    rel_path = f"{_FROM_HUB}{record_stem(asset.type, asset.id)}"
    folder = default_data_dir(message_id) / rel_path

    def _copy() -> tuple[Optional[str], Optional[str]]:
        shutil.rmtree(folder, ignore_errors=True)
        pack_tree(root, folder / Path(portable_rel_path(root, info)), type_name=asset.type)
        return _attachment_snapshot(folder, asset.type)

    name, description = await asyncio.to_thread(_copy)
    row = await _stage_attachment(
        top_fm_id=message_id,
        conversation_id=conversation_id,
        entry_key=rel_path,
        entry_type=asset.type,
        entry_id=asset.id,
        unpacked_path=rel_path,
        name=name,
        description=description,
        origin=None,
    )
    row.published_by = copy.published_by
    await row.save(notify=False)
    return row


def came_from_hub(row: "MessageAttachment") -> bool:
    return str(row.unpacked_path or "").startswith(_FROM_HUB)
