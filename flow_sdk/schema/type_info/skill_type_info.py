"""Type metadata for SKILL."""
from flow_sdk.assets.identity import (
    frontmatter_identity,
)
from flow_sdk.assets.layout import Walk
from flow_sdk.assets.process_projection import _skill as project_process_asset
from flow_sdk.assets.types.skill import (
    derive_skill,
    skill_asset_hash,
)
from flow_sdk.fs_store.schema_registry import TypeInfo
from flow_sdk.schema.data_spec.skill_spec import SkillSpec
from flow_sdk.schema.types import EntityType
from flow_sdk.schema.view_mode import ViewMode

SKILL = TypeInfo(
    type_name=EntityType.SKILL,
    template={"description": "Use when <the situation this skill is for>.", "body": "# {name}\n\n1. <first step>\n2. <next step>\n"},
    process_projection=project_process_asset,
    icon="FileBadge",
    icon_field="icon",
    display_name="Skills",
    browseable_by=ViewMode.STANDARD,
    creatable=True,
    indexed_by_default=True,
    api_visible=True,
    cloud_file_transport="git",
    index_fields=["description"],
    asset_class="shared",
    family="skills",
    # Two walks: ``<prefix>/skills/<name>/`` under every harness dot-dir at
    # the scope roots, and the folder-wide "a SKILL.md folder anywhere in a
    # project" walk over the FOLDER scaffold (gitignore-pruned, so an ignored
    # skill folder is never seen). The latter skips the harness mounts the
    # former owns, so a skill is emitted once.
    walk=(
        Walk(roots=("user_home_folder", "real_project_cwd", "cwd_root", "system_root")),
        Walk(roots=("folder",), anywhere=True),
    ),
    editor="skill",
    hub_main_file="SKILL.md",
    # The folder IS the skill: a delete takes it, or the next index brings the skill back.
    deletes_files=True,
    fts_content=("name", "description", "body"),
    identity_carrier=frontmatter_identity(),
    asset_hash_fn=skill_asset_hash,
    asset_spec=SkillSpec,
    derive_fields_fn=derive_skill,
    # On receive, a skill is set up by running ITSELF in a Vibe session
    # (setup_skill == type tells ``Entity.setup_on_receive`` to seed "Use the
    # <this skill's name> skill …").
    setup_skill=EntityType.SKILL.value,
    reception_verb="Run",
)
