"""MessageAttachment — a received, staged bundle attachment awaiting install.

Minted at bundle-unpack time for every file-backed asset (and git-transfer
entry) found in a received ``.flowmsg`` bundle. The asset's bytes stay in the
FlowMessage's staging area (``records_data/flow_message/<stem>/unpacked/``) —
NOT indexed, NOT visible to agents — until the user explicitly installs it via
the ``install`` action (user scope or a chosen project). ``scope is None``
means "just downloaded / staged". DB-only entity: no TypeInfo, no RecordType,
no indexer involvement (FeedEntry pattern).
"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime
from pathlib import Path
from typing import ClassVar, Optional

from flow_sdk._compat import StrEnum
from flow_sdk.api.api_types.api_field import APIField, Sharing
from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.core import Entity
from flow_sdk.fs_store.origin.field import OriginField
from flow_sdk.schema.types import EntityType


class AttachmentScope(StrEnum):
    USER = "user"
    PROJECT = "project"


class TransferMode(StrEnum):
    COPY = "copy"   # bytes ride in the bundle; install = copy from staging
    GIT = "git"     # git-transfer entry; install = clone/pull via metadata
    BOTH = "both"   # git pointer AND bytes; install tries git, falls back to the bytes


class MessageAttachment(Entity):
    type: str = APIField(default=EntityType.MESSAGE_ATTACHMENT.value)

    flow_message_id: str = APIField(default="")
    conversation_id: Optional[str] = APIField(default=None)

    # The shared asset's identity as sent (sender-pinned frontmatter id).
    asset_type: str = APIField(default="")
    asset_id: str = APIField(default="")
    # The id of the entity a copy install put on THIS machine, when it is not ``asset_id``:
    # an asset keyed on its path (a webapp, a document) is minted from the installed folder.
    # ``asset_id`` stays what the message names; ``local_asset_id`` is what opens here.
    installed_asset_id: str = APIField(default="")
    #: The asset this one was given as (``asset_exchange_spec``), when that is known by another id: its maker's.
    stands_for: str = APIField(default="", sharing=Sharing.PRIVATE)
    #: Who published it, when its files came from the hub and not with the message.
    published_by: str = APIField(default="", sharing=Sharing.PRIVATE)

    # Display snapshot taken from the bundle at unpack time.
    name: Optional[str] = APIField(default=None)
    #: What people read, when the asset has a title beside its name.
    title: Optional[str] = APIField(default=None)
    description: Optional[str] = APIField(default=None)
    # The kind a ``*.value.json`` file carries (its ``spec_kind``), read once at stage time,
    # so a chip names the value's kind without reading the file.
    value_kind: Optional[str] = APIField(default=None)

    # Staging location, RELATIVE to the FlowMessage data dir
    # (e.g. "unpacked/attachment/skill-@<id>").
    unpacked_path: str = APIField(default="")

    # Whether "Install global" (user scope) is offered — schema-derived at
    # stage time from TypeInfo.main_subdir (see _stage_attachment); the install
    # action re-derives and enforces the same policy server-side.
    user_scope_allowed: bool = APIField(default=True)

    transfer_mode: str = APIField(default=TransferMode.COPY.value)
    # Provenance recorded at unpack, applied (stamped) at install.
    origin: OriginField = APIField(default=None, sharing=Sharing.PRIVATE)
    # The git_transfers.json entry for TransferMode.GIT attachments.
    git_transfer: Optional[dict] = APIField(default=None)

    # Sender opt-in ("create bookmark" share checkbox): when true, install mints
    # a FAVORITE Bookmark on the receiver pointing at the materialized entity.
    # Rides the bundle's share_options.json (message-level), stamped at unpack.
    create_bookmark: bool = APIField(default=False)

    # Falsy (None or "") = staged only; "user" | "project" = installed there.
    # "" is the CLEARED form — entity save is exclude-none and the DB merge
    # never removes fields, so uninstall resets with "" rather than None.
    scope: Optional[str] = APIField(default=None, sharing=Sharing.PRIVATE)
    project_id: Optional[str] = APIField(default=None, sharing=Sharing.PRIVATE)
    # Absolute root the files were copied under — the uninstall anchor.
    installed_root: Optional[str] = APIField(default=None, sharing=Sharing.PRIVATE)
    installed_at: Optional[datetime] = APIField(default=None)
    #: The files (paths under ``installed_root``) that were there, the same, before this install: uninstall leaves them.
    kept_files: list[str] = APIField(default_factory=list, sharing=Sharing.PRIVATE)

    _api_visible: ClassVar[bool] = True
    _icon: ClassVar[str | None] = "PackageOpen"

    @property
    def target_typeid(self) -> TypeId | None:
        if not self.asset_type or not self.asset_id:
            return None
        return TypeId(type=self.asset_type, id=self.asset_id)

    @property
    def installed(self) -> bool:
        return bool(self.scope)

    @property
    def local_asset_id(self) -> str:
        """The id of the asset's entity on this machine (see ``installed_asset_id``)."""
        return self.installed_asset_id or self.asset_id

    @property
    def local_typeid(self) -> str:
        """What the asset is on this machine, once installed."""
        return f"{self.asset_type}-{self.local_asset_id}"

    async def types_inside(self) -> set[str]:
        """The types of what this brings: the asset's own, and those of the assets lying in its folder."""
        from flow_sdk.assets.placement import AGENTIC_ASSETS_DIR  # noqa: PLC0415
        from flow_sdk.fs_store.operations.flow_message import default_data_dir  # noqa: PLC0415
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        staged = default_data_dir(self.flow_message_id) / self.unpacked_path
        families = SchemaRegistry.repo_family_to_info()

        def _found() -> set[str]:
            holders = (names for folder, names, _ in os.walk(staged) if Path(folder).name == AGENTIC_ASSETS_DIR)
            return {families[name].type_name for names in holders for name in names if name in families}

        return {self.asset_type} | await asyncio.to_thread(_found)

    async def runs_when_installed(self) -> set[str]:
        """What would run with nobody starting it once this is installed (``TypeInfo.runs_when_installed``)."""
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        infos = [SchemaRegistry.get(type_name) for type_name in await self.types_inside()]
        return {info.runs_when_installed for info in infos if info is not None and info.runs_when_installed}

    @staticmethod
    def allocate_deterministic_id(flow_message_id: str, entry_key: str) -> str:
        """v5 id from (message, bundle entry) — re-unpack upserts the same row."""
        return mint_uuid(f"message_attachment:{flow_message_id}:{entry_key}")
