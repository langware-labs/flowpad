"""Type metadata for BROWSER_TAB — one real tab in a browser, owned by one user of it.

Row-only: the tab lives in the browser; the row says whose it is and where it is in its life
cycle. A tab is found by a query (``BrowserTab.find_for``), never a derived id; a tab nobody holds yet
(``BrowserSpec.create_tab``) has no owner, so (browser, owner) is not a key.
"""
from flow_sdk.fs_store.schema_registry import TypeInfo
from flow_sdk.schema.types import EntityType

BROWSER_TAB = TypeInfo(
    type_name=EntityType.BROWSER_TAB,
    icon="AppWindow",
    api_visible=True,
    creatable=True,
    db_only=True,
    index_fields=["name", "browser", "owner", "site", "state"],
    indexes=(("browser", "owner"),),
)
