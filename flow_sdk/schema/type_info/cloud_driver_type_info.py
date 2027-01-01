"""Type metadata for CLOUD_DRIVER — the command line of one cloud provider.

A REPO folder asset, ``agentic-assets/cloud_driver/<name>/``: ``cloud_driver.json`` (the
``CloudDriverSpec``). The row is the index; the commands are run by
``flow_sdk/core/cloud_drivers.py`` from the SHIPPED folder only — a project never supplies one.

Identity is derived from the manifest's ``name`` (a shipped folder's path is the install's).
"""
from flow_sdk.assets.identity import derived_identity
from flow_sdk.assets.types.named_manifest import name_identity_key
from flow_sdk.fs_store.schema_registry import TypeInfo
from flow_sdk.schema.data_spec.cloud_driver_spec import CloudDriverSpec
from flow_sdk.schema.types import EntityType

CLOUD_DRIVER = TypeInfo(
    type_name=EntityType.CLOUD_DRIVER,
    icon="Cloud",
    display_name="Cloud providers",
    api_visible=True,
    creatable=False,
    asset_class="repo",
    family="cloud_driver",
    asset_spec=CloudDriverSpec,
    fts_content=("name", "description"),
    identity_carrier=derived_identity(),
    identity_key_fn=name_identity_key(CloudDriverSpec.main_file),
    index_fields=["name", "title"],
)
