"""Type metadata for NEEDS_YOU_MARK — one thing the user put off their "needs you" list.

Row-only and this instance's own: found by ``target`` (``NeedsYouMark.put``), never a derived id.
"""
from flow_sdk.fs_store.schema_registry import TypeInfo
from flow_sdk.schema.types import EntityType

NEEDS_YOU_MARK = TypeInfo(
    type_name=EntityType.NEEDS_YOU_MARK,
    icon="BellOff",
    api_visible=True,
    db_only=True,
    index_fields=["target"],
)
