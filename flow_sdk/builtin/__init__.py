# builtin package — Asset entity removed
# ruff: noqa: E402 — the type declarations load between two imports, see below
from flow_sdk.builtin.feed_entry import FeedEntry, FeedStatus
from flow_sdk.builtin.helpdesk import Helpdesk
from flow_sdk.builtin.invitation import Invitation
from flow_sdk.builtin.journey import Journey
from flow_sdk.fs_store.schema_registry import SchemaRegistry

# Before the entities below register themselves: the first TypeInfo of a type is the one the registry keeps, and it
# must be the declaration in ``schema/type_info``, whatever a process happens to import first.
SchemaRegistry._ensure_loaded()

from flow_sdk.builtin.mcp import Mcp
from flow_sdk.builtin.project_manifest import ProjectManifest
from flow_sdk.builtin.journey_journal import JourneyJournal
from flow_sdk.builtin.message_suggest import MessageSuggest
from flow_sdk.builtin.process_result import ProcessResult
from flow_sdk.builtin.browser_tab import BrowserTab
from flow_sdk.builtin.needs_you_mark import NeedsYouMark
from flow_sdk.builtin.spec import Spec
from flow_sdk.builtin.user_note import UserNote
from flow_sdk.core.network.connection import Notification
