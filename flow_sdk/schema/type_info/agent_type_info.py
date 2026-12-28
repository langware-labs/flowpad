"""Type metadata for AGENT — the launchable agent (identity + launch bundle).

A flowpad-native REPO asset at ``agentic-assets/agent/<name>/``, found by the shared
``repo_assets_fn`` walker via its main document. It is an ENTITY DOCUMENT: every field lives in
``agent.json`` (``type``, ``id``, ``name``, then the spec's fields) and the system prompt beside it
in ``system_prompt.md``. A folder still carrying the retired ``agent.md`` is reported, not indexed,
until ``migration_2026_09_entity_json_mains`` converts it.
Distinct from SUBAGENT, which is the provider-owned ``.claude/agents/*.md``.
"""
from contextlib import asynccontextmanager

from flow_sdk.fs_store.schema_registry import TypeInfo
from flow_sdk.schema.data_spec.agent_spec import AgentSpec
from flow_sdk.schema.types import EntityType
from flow_sdk.schema.view_mode import ViewMode


@asynccontextmanager
async def _agent_document_edit(path, patch, *, project_id=None):
    # Imported on use: a type declaration loads without the application layer.
    from flow_sdk.builtin.agent_authoring import agent_document_edit  # noqa: PLC0415

    async with agent_document_edit(path, patch, project_id=project_id):
        yield


AGENT = TypeInfo(
    type_name=EntityType.AGENT,
    template={"system_prompt": "You are {name}.\n\nYour job: <what you do>.\nNever: <what you must not do>.\n"},
    display_name="Agents",
    # Not Bot — that is SUBAGENT's; Brain is claude_memory's; graph_context has its own pack glyph.
    icon="BrainCog",
    icon_field="avatar",
    browseable_by=ViewMode.STANDARD,
    creatable=True,
    indexed_by_default=True,
    api_visible=True,
    cloud_file_transport="git",
    index_fields=["description"],
    asset_class="repo",
    family="agent",
    editor="agent",
    name_from_path=True,
    fts_content=("system_prompt",),
    asset_spec=AgentSpec,
    # The entity document: fields in agent.json, the prompt in system_prompt.md, the id in agent.json.
    retired_mains=("agent.md",),
    # The entity is the authoring surface for its fields, so it re-renders
    # the document on every save rather than writing once.
    owns_main_ref=True,
    document_edit_context=_agent_document_edit,
)
