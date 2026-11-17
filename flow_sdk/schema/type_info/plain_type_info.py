"""Types that declare only a name, an icon and API visibility — no parser, capsules or identity rules.

Not the registry's "row-only" (``db_only``) types: those keep their own modules.
"""
from flow_sdk.fs_store.schema_registry import TypeInfo
from flow_sdk.schema.types import EntityType

ANNOTATION = TypeInfo(type_name=EntityType.ANNOTATION, api_visible=True)
API_KEY = TypeInfo(type_name=EntityType.API_KEY, api_visible=True)
ARTIFACT_RELATION = TypeInfo(type_name=EntityType.ARTIFACT_RELATION, api_visible=False)
COLLABORATION_ROOM = TypeInfo(type_name=EntityType.COLLABORATION_ROOM, api_visible=True)
GRAPH_WORKFLOW_NODE = TypeInfo(type_name=EntityType.GRAPH_WORKFLOW_NODE, api_visible=True, icon="Workflow")
GRAPH_WORKFLOW_RUN = TypeInfo(type_name=EntityType.GRAPH_WORKFLOW_RUN, api_visible=True, icon="Play")
INVITATION = TypeInfo(type_name=EntityType.INVITATION, api_visible=True)
JOURNEY_JOURNAL = TypeInfo(type_name=EntityType.JOURNEY_JOURNAL, api_visible=True)
KNOWLEDGE_BASE = TypeInfo(type_name=EntityType.KNOWLEDGE_BASE, api_visible=True)
NOTIFICATION = TypeInfo(type_name=EntityType.NOTIFICATION, api_visible=True)
ORGANIZATION = TypeInfo(type_name=EntityType.ORGANIZATION, icon="Building2", api_visible=True)
PROCESS_RESULT = TypeInfo(type_name=EntityType.PROCESS_RESULT, api_visible=True)
TEAM = TypeInfo(type_name=EntityType.TEAM, icon="Users", api_visible=True)
USER = TypeInfo(type_name=EntityType.USER, icon="User", api_visible=True)
VISITOR = TypeInfo(type_name=EntityType.VISITOR, api_visible=True)
WORKSPACE = TypeInfo(type_name=EntityType.WORKSPACE, icon="Users", api_visible=True)
