"""A project's secret vaults (``docs/secret_share.md``).

A **vault** is a group of secrets in one secret manager — the unit of access. A project lists
named vaults in ``project_manifest.json`` (``secret_vaults``); each credential variable points
at ``{vault, key}`` (:class:`SecretRefSpec`). Both name a place, never a value.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, ClassVar

from pydantic import Field

from flow_sdk.schema.data_spec.spec import DataSpec


class SecretVaultSpec(DataSpec):
    """One vault: which secret manager holds it and that manager's config (e.g. its vault name)."""

    spec_kind: ClassVar[str] = "secrets.project_vault"

    #: The secret manager's name — an asset folder under ``agentic-assets/secret_manager/``.
    manager: str
    #: The manager's own config for this vault (its ``config_fields``). Never a value.
    config: dict[str, Any] = Field(default_factory=dict)


class SecretRefSpec(DataSpec):
    """Where one credential variable's shared value lives: a vault the project names, and its key there."""

    vault: str
    key: str


class VaultAccess(StrEnum):
    """Whether this machine can read a vault right now."""

    OPEN = "open"
    SEALED = "sealed"
    NOT_INSTALLED = "not_installed"
    #: The manager declares no ``status``: only a read tells.
    UNKNOWN = "unknown"


class AccessChange(StrEnum):
    """What a person asks of a vault's access."""

    OPEN = "open"
    CLOSE = "close"
    #: Stop asking the person: the open that runs is given up.
    CANCEL = "cancel"


class OpenFailure(StrEnum):
    """Why the last open did not work; ``NONE`` when it did, or none was tried."""

    NONE = ""
    #: The person said no in the manager's app.
    DISMISSED = "dismissed"
    #: Nobody answered the manager's question.
    TIMED_OUT = "timed_out"
    #: Signed in, and this account may not read the vault. A store's answer only: it is told as ``denied``.
    DENIED = "denied"
    #: Anything else; ``detail`` says what.
    OTHER = "other"


class VaultAccessSpec(DataSpec):
    """A vault's access on this machine, and what can be done about it. Never a value.

    ``state`` alone decides whether a read is let through. The rest says what a person sees beside it, and is kept by
    ``flow_sdk/secrets/access.py``."""

    spec_kind: ClassVar[str] = "secrets.vault_access"

    state: VaultAccess
    #: It is not open and the manager has a sign-in to run (``login`` on this OS).
    can_open: bool = False
    #: It is open and the manager can seal it (``close``).
    can_close: bool = False
    #: Why an open or a close did not work — the tool's last line, or the manager's own sign-in help.
    detail: str = ""
    #: An open runs: the person is being asked, in the manager's app or in a browser.
    waiting: bool = False
    #: Why the last open did not work, until the next one or until it is open.
    failure: OpenFailure = OpenFailure.NONE
    #: The signed-in account may not read THIS vault (another vault of the same sign-in may be fine).
    denied: bool = False
    #: Who is signed in, when the manager's cloud says it.
    account: str = ""
    #: How many sessions were refused a value since it was last open, and still run.
    sessions: int = 0
