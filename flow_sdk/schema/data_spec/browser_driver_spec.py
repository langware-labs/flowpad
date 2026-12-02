"""``browser_driver.json`` — one way a session drives a browser.

The asset folder is ``agentic-assets/browser_driver/<name>/``: this manifest and
``instructions.md`` (what a session using it is told). The loader and the verbs are
``flow_sdk/core/browser_drivers.py``; which one a session gets is ``browser_choice``.

Everything a new browser needs is declared here, so adding one is adding a folder: which
workers it supports and how it reaches each (``workers``), the MCP server it brings (``mcp``),
what a person can configure (``config_fields`` / ``defaults``), and how its state is read
(``managed`` / ``probe``).
"""
from __future__ import annotations

from enum import StrEnum
from typing import ClassVar, Literal, Optional

from pydantic import Field, computed_field

from flow_sdk.schema.data_spec.frontmatter import AssetDocumentSpec
from flow_sdk.schema.data_spec.secret_manager_spec import ConfigFieldSpec
from flow_sdk.schema.data_spec.spec import DataSpec

#: The key in ``workers`` that stands for every worker not named there.
ANY_WORKER = "*"


class BrowserAttach(StrEnum):
    """How a driver reaches a session."""

    #: The driver's own MCP server (``mcp``), added to the session — works on any worker.
    MCP_SERVER = "mcp_server"
    #: The worker's own browser switch (``AgentOptions.EXTENSION_FLAG``) — only where it has one.
    HARNESS_EXTENSION = "harness_extension"


class BrowserProbe(StrEnum):
    """How a driver's availability is read. Never starts anything."""

    #: The window's debugging port answers.
    CDP = "cdp"
    #: The worker's own record of its extension.
    EXTENSION = "extension"


#: An OLD browser id (a "kind": ``<app>.<driving>.name.<profile>``), still read wherever one was stored.
_OLD_KIND = ".name."


def parse_browser_id(value: object) -> tuple[str, str]:
    """``<app>:<profile>`` → ``(app, profile)``; the old kind form
    (``chrome.extension.name.Profile 1``) reads the same way. Two empty strings when ``value`` is
    neither. The profile is kept whole: a folder id may hold a space or a dot."""
    text = str(value or "")
    head, old, profile = text.partition(_OLD_KIND)
    if old:
        app, dot, _ = head.rpartition(".")
        return (app, profile) if dot and app and profile else ("", "")
    app, sep, profile = text.partition(":")
    return (app, profile) if sep and app and profile else ("", "")


def browser_id_of(value: object) -> str:
    """The browser id a stored value names — ``<app>:<profile>``, whichever form it was written
    in; "" when it names no browser (a driver's name, say)."""
    app, profile = parse_browser_id(value)
    return f"{app}:{profile}" if app else ""


class BrowserSetup(StrEnum):
    """Whether a transport can be used at all. Read from disk; never starts anything."""

    READY = "ready"
    #: Something is missing: :attr:`BrowserTransportSpec.needs` says what.
    NEEDS_SETUP = "needs_setup"


class BrowserConnection(StrEnum):
    """Whether a transport works right now. ``live`` only ever comes from proof."""

    #: A window that answers, or a session's own call that worked.
    LIVE = "live"
    IDLE = "idle"
    #: A call that failed, or a failure a session reported (:attr:`BrowserTransportSpec.error`).
    FAILED = "failed"


class BrowserScope(StrEnum):
    """Whose connection it is."""

    #: This profile's own.
    PROFILE = "profile"
    #: The whole browser's: which of its profiles is connected is not known.
    BROWSER = "browser"


class BrowserStatus(StrEnum):
    """One word for a transport on ITS browser, decided once here from the facts above — what a
    menu and ``flow browser list`` write."""

    UNSUPPORTED = "unsupported"
    NEEDS_SETUP = "needs_setup"
    FAILED = "failed"
    LIVE = "live"
    IDLE = "idle"


class BrowserTransportSpec(DataSpec):
    """One way a browser is reached. A browser can have several."""

    #: How it is reached — the driver's ``probe`` (``extension``, ``cdp``). Open: a new way is a new word.
    kind: str
    #: The driver folder that provides it.
    driver: str
    setup: BrowserSetup = BrowserSetup.READY
    #: What is missing when ``setup`` is ``needs_setup``: ``name`` (the person has not set this
    #: browser up yet), ``app`` (the browser itself) or ``extension``.
    needs: str = ""
    install_url: str = ""
    connection: BrowserConnection = BrowserConnection.IDLE
    scope: BrowserScope = BrowserScope.PROFILE
    #: What failed, when ``connection`` is ``failed`` and a session said.
    error: str = ""
    #: The session's worker can use it.
    supported: bool = True

    @computed_field  # type: ignore[prop-decorator]
    @property
    def status(self) -> BrowserStatus:
        if not self.supported:
            return BrowserStatus.UNSUPPORTED
        if self.setup is BrowserSetup.NEEDS_SETUP:
            return BrowserStatus.NEEDS_SETUP
        # A connection that is the whole browser's proves nothing about THIS profile: its word
        # stays at rest. A failure a session reported on this browser (``error``) is its own.
        if self.scope is BrowserScope.BROWSER and not self.error:
            return BrowserStatus.IDLE
        return BrowserStatus(self.connection.value)

    @property
    def usable(self) -> bool:
        return self.supported and self.setup is BrowserSetup.READY


class BrowserSpec(DataSpec):
    """One browser a session can be given: a browser app and one profile of it. ``id`` names it —
    ``<app>:<profile>`` (``chrome:Profile 2``). How it is reached is in ``transports``, not in its name."""

    #: The browser app, by ``browser_profiles`` id (``chrome``, ``canary``).
    app: str
    #: The profile's folder id, never its displayed name: a displayed name can repeat and change.
    profile: str
    #: ``user``: one of the person's own profiles. ``flowpad``: a profile of Flowpad's own.
    owner: Literal["user", "flowpad"] = "user"
    #: What a person reads; starts as the profile's displayed name.
    name: str
    icon: str = ""
    #: The person hid it from this machine's list; the browser itself is untouched.
    hidden: bool = False
    created: Optional[str] = None
    last_used: Optional[str] = None
    #: The ways it is reached, the best first.
    transports: list[BrowserTransportSpec] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def id(self) -> str:
        return f"{self.app}:{self.profile}"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def pickable(self) -> bool:
        """A session can be given it: some transport is set up and its worker can use it."""
        return any(t.usable for t in self.transports)


class WorkerSetupSpec(DataSpec):
    """One supported worker: how the driver reaches it and what a person does first."""

    attach: BrowserAttach = BrowserAttach.MCP_SERVER
    #: What to set up for this worker, in plain words; shown in the menu and the editor.
    setup: str = ""


class BrowserMcpSpec(DataSpec):
    """The MCP server a session gets. ``command`` and ``args`` are templates over the driver's
    config plus ``{python}`` (this interpreter) and ``{driver}`` (its name); a value fills ONE
    argument and is never shell syntax."""

    name: str = Field(min_length=1)
    command: str = Field(min_length=1)
    args: list[str] = Field(default_factory=list)


class BrowserDriverSpec(AssetDocumentSpec):
    main_file: ClassVar[str | None] = "browser_driver.json"

    #: The registry key AND the folder name; what a project's ``browser`` and a person's pick hold.
    name: str = Field(min_length=1)
    title: str = ""
    icon: str = ""
    description: str = ""
    #: The workers it supports, by vendor key (``claude``, ``codex``…); ``*`` is every other
    #: worker. A worker with no entry is unsupported and gets the default driver instead.
    workers: dict[str, WorkerSetupSpec] = Field(default_factory=dict)
    mcp: Optional[BrowserMcpSpec] = None
    #: Flowpad starts and owns the window (a profile of its own); else the worker owns it.
    managed: bool = False
    #: The browser apps a managed driver may run, by ``browser_profiles`` id; the first installed
    #: one is the default.
    apps: list[str] = Field(default_factory=list)
    probe: BrowserProbe = BrowserProbe.CDP
    #: Its setup page opens as a Flowpad tab, not in the driver's own window.
    setup_in_flowpad: bool = False
    #: What a person can configure (the editor's form); values are kept per machine.
    config_fields: list[ConfigFieldSpec] = Field(default_factory=list)
    defaults: dict[str, str] = Field(default_factory=dict)
    #: The tool-name prefixes that mean "this session drove this browser" (``mcp__<server>__``).
    tool_prefixes: list[str] = Field(default_factory=list)
    #: Where a person installs what this driver needs; "" when there is nothing to install.
    install_url: str = ""
