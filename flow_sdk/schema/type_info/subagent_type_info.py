"""Type metadata for SUBAGENT — Claude Code's provider-owned ``.claude/agents/*.md``."""
from flow_sdk.assets.identity import frontmatter_identity
from flow_sdk.assets.layout import Walk
from flow_sdk.assets.process_projection import _subagent as project_process_asset
from flow_sdk.assets.types.subagent_spec import SubAgentSpec
from flow_sdk.fs_store.schema_registry import TypeInfo
from flow_sdk.schema.types import EntityType
from flow_sdk.schema.view_mode import ViewMode

SUBAGENT = TypeInfo(
    type_name=EntityType.SUBAGENT,
    template={"description": "Use for <the task to hand this agent>.", "prompt": "You are {name}. <what you do and how you report back>.\n"},
    process_projection=project_process_asset,
    editor="subagent",
    display_name="Sub-agents",
    fts_content=("name", "description", "prompt"),
    name_from_path=True,
    identity_carrier=frontmatter_identity(),
    indexed_by_default=True,
    browseable_by=ViewMode.STANDARD,
    creatable=True,
    api_visible=True,
    icon="Bot",
    icon_field="icon",
    index_fields=["description"],
    asset_class="shared",
    family="agents",
    # ``<prefix>/agents/*.md`` under EVERY harness dot-dir (the class is
    # shared: a codex-default machine writes ``.agents/agents``), so the read
    # side agrees with wherever placement may write.
    walk=Walk(roots=("user_home_folder", "real_project_cwd", "cwd_root", "system_root")),
    asset_spec=SubAgentSpec,
)
