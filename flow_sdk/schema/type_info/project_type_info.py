"""Type metadata for PROJECT."""

import uuid
from typing import Optional

from flow_sdk.assets.layout import File
from flow_sdk.dependencies.roots import project_roots
from flow_sdk.fs_store.schema_registry import RECEIVE_TRANSFER_GIT_REFERENCE, TypeInfo
from flow_sdk.schema.type_info.base_meta import BaseMeta
from flow_sdk.schema.types import EntityType


class ProjectMeta(BaseMeta):
    """FS↔DB metadata schema for project records.

    ``session_count``/``last_session_at`` are deliberately absent — they are
    DB-only denormalizations (``persist=FALSE`` on the entity), computed at
    adopt time, not mirrored to disk.
    """

    fs_storage_mount_path: Optional[str] = None
    last_mode: Optional[str] = None
    locale: Optional[str] = None
    icon: Optional[str] = None
    icon_color: Optional[str] = None
    session_code: Optional[str] = None
    host_member_id: Optional[str] = None
    artifacts: Optional[list] = None
    members: Optional[list] = None
    stakeholders: Optional[dict] = None
    # Context-entity buckets + per-entry sidecars: a project's context folders
    # (Folder entity links, the derived ``include_dirs``) live here. Declared
    # in the meta model so the links survive a DB rebuild — without disk
    # persistence a re-index would silently drop every context folder. The
    # TypeId lists serialize as "<type>-<id>" strings (json ``default=str``)
    # and re-validate on hydration; the sidecars are plain dicts. All four are
    # DISK-persistence only — the wire/hub exclusions in ``Entity.share()`` /
    # ``_hub_body`` are unaffected.
    shared_context_entities: Optional[list] = None
    private_context_entities_: Optional[list] = None
    shared_context_entity_data: Optional[dict] = None
    private_context_entity_data: Optional[dict] = None


PROJECT = TypeInfo(
    type_name=EntityType.PROJECT,
    dependency_roots_fn=project_roots,
    shape=File(ext=".md"),
    icon="Briefcase",
    icon_field="icon",
    icon_color_field="icon_color",
    indexed_by_default=True,
    api_visible=True,
    id_namespace=uuid.NAMESPACE_DNS,
    meta_model=ProjectMeta,
    # An invite message carries the project as a git reference (``Project``
    # owns the hooks).
    receive_transfer=RECEIVE_TRANSFER_GIT_REFERENCE,
)
