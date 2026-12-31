"""``PageState`` — what a page's state key stands for.

A page that runs in Flowpad (a shown HTML file, a mock, an MCP UI, a served app) presents a state
key on every call it makes to the local server; the key names this value. ``context`` is what the
page was opened about: ``process`` (the session it was shown beside, ``agentic_process-<id>``), and for a nano-app
what it opens on: ``message`` (the app message that carries it, ``flow_message-<id>``) or ``app`` (the path of the
``app.html`` an agent showed). A page a person let in names the app it is (``webapp``, ``micro_app-<id>``), so taking
its access back ends its keys. ``grant`` is ``app`` for the app's own shell (the only holder that may mint more
keys), ``page`` for everything it opens, and ``approved`` for a page Flowpad did not open that the user let in
(``flow_sdk/core/webapp/page_access.py``).

The value is immutable: a different context is a different key. Live data a page reports about
itself goes through ``setDisplayContext``, not here.

``PageAccessRequest`` is such a page's request, as its line in App access shows it; ``PageAccessAnswer`` is what
the page itself is told.
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Literal, Optional

from pydantic import Field

from flow_sdk.schema.data_spec.spec import DataSpec


class PageState(DataSpec):
    spec_kind: ClassVar[str] = "page.state"

    context: dict[str, str] = Field(default_factory=dict)
    grant: Literal["app", "page", "approved"] = "page"
    #: What the Allow card and the logs call the page.
    title: str = ""


class PageAccessRequest(DataSpec):
    spec_kind: ClassVar[str] = "page.access_request"

    id: str
    #: Who asks, as the browser named it (``http://localhost:5099``) -- never as the page did.
    origin: str
    #: The page's own path. The page says it, so it is shown as plain text and decides nothing.
    path: str = ""
    #: The app that answers there, by its title. Empty for a page that is no app's.
    app: str = ""
    #: The folder its server runs from, when a yes goes to that and not to an app (``~/dev/desk``).
    folder: str = ""
    #: How long a yes lasts: until Flowpad restarts, until its one file changes, or until it is taken back. The screens
    #: that ask only put it into words.
    lasts: Literal["restart", "change", "removed"] = "restart"
    #: ``ended``: it was let in, and another program answers there now.
    status: Literal["open", "approved", "rejected", "expired", "removed", "ended"] = "open"
    #: When the page last asked, and how many times it has.
    asked_at: Optional[datetime] = None
    times: int = 1
    #: When an open request stops waiting for an answer.
    closes_at: Optional[datetime] = None


class PageAccessAnswer(DataSpec):
    """What a page is told. ``allowed``: it holds a key already. ``approved``: here is one. ``busy``: too many pages wait for an answer.
    ``unknown``: this server never heard of its ticket (it restarted), so the page may ask again."""

    status: Literal["allowed", "waiting", "approved", "declined", "blocked", "busy", "expired", "unknown"]
    ticket: Optional[str] = None
    key: Optional[str] = None


__all__ = ["PageAccessAnswer", "PageAccessRequest", "PageState"]
