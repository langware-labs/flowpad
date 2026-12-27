"""Type metadata for TASK.

Task is a FOLDER-backed markdown asset, modelled on ``skill``: its ``asset_ref``
is the ``tasks/<name>/`` folder, ``task.md`` is the main doc, and an inner
``spec.md`` (the plan/issue content) rides along as a plain file. ``owns_main_ref``
is True (like ``spec``): the entity is the source of truth for its fields, so
every save re-renders ``task.md`` through the serializer (``TaskSpec``) and the
generic reindex reads it back — no bespoke JSON manifest, no bespoke share packer.
"""
from __future__ import annotations

from flow_sdk.assets.identity import (
    frontmatter_identity,
)
from flow_sdk.assets.types.task import derive_task, task_asset_hash
from flow_sdk.fs_store.schema_registry import TypeInfo
from flow_sdk.schema.data_spec.task_spec import TaskSpec
from flow_sdk.schema.types import EntityType
from flow_sdk.schema.view_mode import ViewMode

TASK = TypeInfo(
    type_name=EntityType.TASK,
    template={"description": "Goal: <what done looks like>.\n"},
    icon="CheckSquare",
    icon_field="icon",
    browseable_by=ViewMode.STANDARD,
    creatable=True,
    indexed_by_default=True,
    api_visible=True,
    index_fields=["description", "objective"],
    asset_class="repo",
    family="task",
    editor="task",
    fts_content=("title", "description"),
    identity_carrier=frontmatter_identity(),
    asset_hash_fn=task_asset_hash,
    # ``TaskSpec`` IS the share whitelist — see its docstring.
    asset_spec=TaskSpec,
    derive_fields_fn=derive_task,
    owns_main_ref=True,
    # An assignee moves the work along; they don't get to rewrite the ask. These
    # are the only fields their hub-reflected update carries, which is what makes
    # ONE shared task row safe to hand to someone (see ``assignee_owned_fields``).
    assignee_owned_fields=("status", "completed_at"),
    # The plan stays home: ``spec.md`` is authored beside ``task.md`` and the
    # bundle packer copies folders verbatim, so it is excluded here.
    pack_exclude=("spec.md",),
    # A task's attachments (screenshots, files) live in its folder, under
    # ``attachments/`` — so a shared task carries them in the .flowmsg.
    files_in_asset_folder=True,
)
