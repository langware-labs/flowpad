"""NavigationCause — why the app moved, or why a tab is there.

One value per navigation: the browser mints it at the click, the backend at the ``flow show`` / callback /
auto-open. Its ``id`` stays the same through redirects and on the tab the navigation opens, so the
``navigation`` log lines and the tab's own record (``Tab.opened_by``) name the same event.

It travels BESIDE a dock pointer, never inside it: the pointer is the tab's identity and its URL.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Annotated, Any, ClassVar, Literal

from pydantic import BeforeValidator, Field

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.schema.data_spec.spec import DataSpec

#: A label is enough to recognise what was clicked or asked; a whole prompt is not kept.
MAX_TEXT = 200


def _short(value: Any) -> Any:
    """One line of at most ``MAX_TEXT`` characters: it goes into a log line."""
    return " ".join(value.split())[:MAX_TEXT] if isinstance(value, str) else value


Short = Annotated[str, BeforeValidator(_short)]


class NavigationCause(DataSpec):
    spec_kind: ClassVar[str] = "navigation.cause"

    id: Short = Field(default_factory=mint_uuid)
    #: ``session`` — an agent's session asked; ``system`` — the app itself, nobody clicked.
    actor: Literal["user", "session", "system", "unknown"] = "unknown"
    #: How: ``click``, ``link``, ``toast``, ``url``, ``show``, ``navigate``, ``callback``, ``auto_open``, …
    trigger: Short = ""
    #: What exactly: a button's label, a session's or an automation's id.
    source: Short = ""
    why: Short = ""
    #: The window it happened in (``desktop:1b8509f5``).
    window: Short = ""
    at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def label(self) -> str:
        """The prefix of every ``navigation`` log line. The browser writes the same one (``causeLabel``)."""
        said = "".join(f" {k}={json.dumps(v, ensure_ascii=False)}" for k in ("source", "why") if (v := getattr(self, k)))
        return f"nav={self.id[:8]} by={self.actor} trigger={self.trigger or '-'}{said}"


class TabEvent(DataSpec):
    """What happened to a tab after it was opened."""

    spec_kind: ClassVar[str] = "navigation.tab_event"

    event: Literal["reopened", "moved_in", "moved_out"]
    cause: NavigationCause
