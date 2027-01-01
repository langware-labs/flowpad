"""Type metadata for PLUGIN, a Claude Code plugin installed on this machine, and AGENT_PLUGIN, a plugin a project makes."""
import uuid

from flow_sdk.assets.identity import derived_identity
from flow_sdk.assets.layout import File
from flow_sdk.assets.types.agent_plugin import PLUGIN_IDENTITY, extract_agent_plugin
from flow_sdk.assets.types.plugin import extract_plugin, plugin_id_from_file, plugin_identity_key
from flow_sdk.fs_store.schema_registry import TypeInfo
from flow_sdk.schema.data_spec.agent_plugin_spec import PLUGIN_JSON
from flow_sdk.schema.types import EntityType
from flow_sdk.schema.view_mode import ViewMode

PLUGIN = TypeInfo(
    type_name=EntityType.PLUGIN,
    icon="Plug",
    indexed_by_default=True,
    api_visible=True,
    from_disk_fn=extract_plugin,
    shape=File(ext=".json"),
    identity_carrier=derived_identity(plugin_id_from_file),
    identity_key_fn=plugin_identity_key,
    id_namespace=uuid.NAMESPACE_DNS,
)

#: Claimed by file name and found by its own walker: a declared walk of ``plugin.json`` would make the project's
#: root that asset's folder, and the project's ``docs/`` would leave the index with it.
AGENT_PLUGIN = TypeInfo(
    type_name=EntityType.AGENT_PLUGIN,
    icon="Puzzle",
    display_name="Plugins",
    browseable_by=ViewMode.STANDARD,
    creatable=True,
    indexed_by_default=True,
    api_visible=True,
    index_fields=["version"],
    shape=File(ext=".json", names=(PLUGIN_JSON,)),
    from_disk_fn=extract_agent_plugin,
    identity_carrier=PLUGIN_IDENTITY,
)
