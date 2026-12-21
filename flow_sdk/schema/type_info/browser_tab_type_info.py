"""Type metadata for BROWSER_TAB — one real tab in a browser, owned by one user of it.

Row-only: the tab lives in the browser; the row says whose it is and where it is in its life
cycle. Its identity is a lookup on (browser, owner), never a derived id.
"""
from flow_sdk.fs_store.schema_registry import TypeInfo
from flow_sdk.schema.types import EntityType

BROWSER_TAB = TypeInfo(
    type_name=EntityType.BROWSER_TAB,
    icon="AppWindow",
    api_visible=True,
    creatable=False,
    db_only=True,
    index_fields=["name", "browser", "owner", "site", "state"],
    natural_key=("browser", "owner"),
    indexes=(("browser", "owner"),),
)
