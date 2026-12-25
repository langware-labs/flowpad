"""``cloud_driver.json`` — the command line of one cloud provider, signed in on this machine.

The asset folder is ``agentic-assets/cloud_driver/<name>/``; the loader and the verbs are
``flow_sdk/core/cloud_drivers.py``. The folder's name is the provider a project links to
(``CloudLinkSpec.provider``).
"""
from __future__ import annotations

from enum import StrEnum
from typing import ClassVar

from pydantic import Field

from flow_sdk.schema.data_spec.frontmatter import AssetDocumentSpec
from flow_sdk.schema.data_spec.secret_manager_spec import OsCommandsSpec
from flow_sdk.schema.data_spec.spec import DataSpec


class CloudDriverSpec(AssetDocumentSpec):
    """``cloud_driver.json`` — what a cloud's command line is and the commands that sign it in and out."""

    main_file: ClassVar[str | None] = "cloud_driver.json"

    name: str = Field(min_length=1)
    title: str = ""
    icon: str = ""
    description: str = ""
    #: Signs the command line in on this machine; it may open the provider's page in a browser.
    login: OsCommandsSpec = Field(default_factory=OsCommandsSpec)
    #: Signs it out — for every terminal on this machine. Empty: it cannot be signed out from here.
    logout: str = ""
    #: Exits 0 while the command line is signed in. Must never prompt, and its output is never
    #: read: it may print a token.
    status: str = ""
    #: Prints the signed-in account's name on its first line. Never a credential.
    account: str = ""
    #: The variable the tool's login reads for the program that opens its page (``BROWSER``): how
    #: the page opens in the browser a person linked. Empty: it opens wherever the tool decides.
    browser_env: str = ""
    #: The provider's own page for a ``{project}`` of it. Empty: it has none.
    console_url: str = ""


class CloudAccess(StrEnum):
    """Whether a cloud's command line is signed in on this machine."""

    SIGNED_IN = "signed_in"
    SIGNED_OUT = "signed_out"
    NOT_INSTALLED = "not_installed"


class CloudBrowserSpec(DataSpec):
    """A browser of this machine a cloud's login can be opened in."""

    id: str
    name: str = ""


class CloudAccessSpec(DataSpec):
    """A cloud command line's sign-in on this machine, and what can be done about it. Never a credential."""

    spec_kind: ClassVar[str] = "cloud.access"

    state: CloudAccess
    #: Who is signed in ("" when nobody is, or the driver has no ``account`` command).
    account: str = ""
    can_login: bool = False
    can_logout: bool = False
    #: Why a login or a logout did not work — the tool's last line.
    detail: str = ""
    #: A login runs: the person is being asked in a browser.
    waiting: bool = False
    #: The last login did not work (``detail`` says why), until the next one or until it is signed in.
    failed: bool = False
    #: The browser its login opens in, by id; "" is wherever the tool decides (the default browser).
    browser: str = ""
    #: What that default browser is called on this machine; "" when it cannot be told.
    default_browser: str = ""
    #: The browsers that can be linked; empty when the driver's login cannot be pointed at one.
    browsers: list[CloudBrowserSpec] = Field(default_factory=list)
