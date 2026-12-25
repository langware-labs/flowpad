"""``browser_driver.json`` — one way a session drives a browser.

The asset folder is ``agentic-assets/browser_driver/<name>/``: this manifest, whose ``about`` is
what a session using it is told about it. The loader and the verbs are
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


class BrowserState(StrEnum):
    """One word for a browser on this machine — what a menu and ``flow browser list`` write."""

    #: Something is missing before a session can be given it: :attr:`BrowserSpec.needs` says what.
    SETUP_REQUIRED = "setup_required"
    READY = "ready"
    #: Proof only: a window that answers, or a session that checked which profile it is in.
    CONNECTED = "connected"
    #: A session reported it failing (:attr:`BrowserSpec.error`), and nothing has worked since.
    FAILING = "failing"


class BrowserWorkerCheckSpec(DataSpec):
    """Setup's last round trip to a browser with one worker (``core/browser_check.py``)."""

    #: The worker type (``claude_code_cli``).
    worker: str
    #: The vendor's own name for it, as a person reads it.
    title: str = ""
    ok: bool = False
    at: str = ""
    #: What went wrong, when it did not pass.
    error: str = ""


class BrowserSpec(DataSpec):
    """One browser a session can be given: a browser app and one profile of it. ``id`` names it —
    ``<app>:<profile>`` (``chrome:Profile 2``). How it is reached (``driver``) is not in its name."""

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
    #: The driver folder that reaches it.
    driver: str = ""
    state: BrowserState = BrowserState.READY
    #: What is missing when ``state`` is ``setup_required``: ``name`` (the person has not set this
    #: browser up yet), ``app`` (the browser itself) or ``extension``.
    needs: str = ""
    install_url: str = ""
    #: What a session said, when ``state`` is ``failing``.
    error: str = ""
    #: Setup's last round trip with each worker it was run with: a browser can be reached by one
    #: worker and not by another.
    checks: list[BrowserWorkerCheckSpec] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def id(self) -> str:
        return f"{self.app}:{self.profile}"

    async def create_tab(self, url: str = ""):
        """A new tab in this browser (a ``BrowserTab``, ready, held by nobody yet), opened in the background.
        Give it to a session with ``AgenticProcess.use_tab``."""
        from flow_sdk.core import browser_tabs  # noqa: PLC0415

        return await browser_tabs.create(self.id, url)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def pickable(self) -> bool:
        """It is set up: it can be selected and a session can be given it."""
        return self.state is not BrowserState.SETUP_REQUIRED

    @computed_field  # type: ignore[prop-decorator]
    @property
    def action(self) -> Literal["setup", "install", "open", "show"]:
        """The one thing a person can do on its row: set it up (its setup page names it, adds the
        extension and checks the round trip), install the browser app itself when that is what is
        missing, else bring its window up — ``show`` when it is known to be up already (connected),
        ``open`` when it may have to start."""
        if self.needs in ("name", "extension"):
            return "setup"
        if self.state is BrowserState.SETUP_REQUIRED and self.install_url:
            return "install"
        return "show" if self.state is BrowserState.CONNECTED else "open"


class MadeBrowserSpec(DataSpec):
    """``browser.json`` in the folder of a browser that was made here (``core/own_browsers.py``)."""

    #: What it was called when it was made; a later rename is kept with the machine's other names.
    name: str
    #: The browser app its profile belongs to: another app must not open it.
    app: str
    created: str


class BrowserCheckSpec(DataSpec):
    """Setup's round trip for one browser with one worker: what the worker needs is there
    (``connect``), its turn opens Flowpad's whoami page in the browser, and the page says which
    browser answered (``verify``)."""

    spec_kind: ClassVar[str] = "browser.check"

    browser: str
    #: The worker type the check runs with; "" when none ran.
    worker: str = ""
    #: ``pending`` (not run), ``running``, ``ok``, ``missing`` (the extension is not in this
    #: profile), ``no_answer`` (the transport did not reach it).
    connect: Literal["pending", "running", "ok", "missing", "no_answer"] = "pending"
    #: ``ok``: the page opened in this browser. ``wrong_profile``: in another one (``found``), or in
    #: one never set up here (``found`` empty). ``failed``: no page answered.
    verify: Literal["pending", "running", "ok", "wrong_profile", "failed"] = "pending"
    found: str = ""
    found_name: str = ""
    #: What went wrong, in words, when a step did not pass.
    error: str = ""
    at: str = ""


class WorkerSetupSpec(DataSpec):
    """One supported worker: how the driver reaches it and what a person does first."""

    attach: BrowserAttach = BrowserAttach.MCP_SERVER
    #: What to set up for this worker, in plain words; shown in the menu and the editor.
    setup: str = ""


class BrowserMcpSpec(DataSpec):
    """The MCP server a session gets. ``command`` and ``args`` are templates over the driver's
    config plus ``{python}`` (this interpreter), ``{driver}`` (its name) and ``{browser}`` (the browser's id); a value fills ONE
    argument and is never shell syntax."""

    name: str = Field(min_length=1)
    command: str = Field(min_length=1)
    args: list[str] = Field(default_factory=list)


class BrowserDriverSpec(AssetDocumentSpec):
    main_file: ClassVar[str | None] = "browser_driver.json"

    #: The registry key AND the folder name.
    name: str = Field(min_length=1)
    title: str = ""
    icon: str = ""
    description: str = ""
    #: What a session using it is told about it, in one sentence (``instructions/browser_control.md``'s ``{about}``).
    about: str = ""
    #: The workers it supports, by vendor key (``claude``, ``codex``…); ``*`` is every other
    #: worker. A worker with no entry is unsupported: its session has no browser.
    workers: dict[str, WorkerSetupSpec] = Field(default_factory=dict)
    mcp: Optional[BrowserMcpSpec] = None
    #: Flowpad starts and owns the window (a profile of its own); else the worker owns it.
    managed: bool = False
    #: Its browser is in this machine's list and can be selected. ``false``: a browser that is
    #: used only when a person or a launch names it.
    listed: bool = True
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
