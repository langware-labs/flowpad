"""How a markdown doc that holds ``statements`` blocks is shown: its icon and its word.

No row is stored under this type. The doc is a ``markdown`` row (same id, links, comments); ``view_of`` says
which of them this type shows.
"""

from flow_sdk.fs_store.schema_registry import TypeInfo, ViewOf
from flow_sdk.schema.view_mode import ViewMode

STATEMENT_DOC = TypeInfo(
    type_name="statement_doc",
    icon="flowpad.statements",
    display_name="Statements",
    browseable_by=ViewMode.STANDARD,
    view_of=ViewOf(type="markdown", field="statement_doc.blocks"),
)
