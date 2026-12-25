"""``secret_manager.json`` — what a secret manager is and the commands that set it up.

The asset folder is ``agentic-assets/secret_manager/<name>/``; the loader and the run-time
verbs are ``flow_sdk/secrets/managers.py``.
"""
from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import Field

from flow_sdk.schema.data_spec.frontmatter import AssetDocumentSpec
from flow_sdk.schema.data_spec.spec import DataSpec


class ConfigFieldSpec(DataSpec):
    """One field a vault of this manager is configured with."""

    name: str = Field(min_length=1)
    label: str = ""
    required: bool = False


class OsCommandsSpec(DataSpec):
    """One command per OS (``""``: none on that OS)."""

    darwin: str = ""
    linux: str = ""
    win32: str = ""


class SecretManagerSpec(AssetDocumentSpec):
    """``secret_manager.json`` — what a manager is and the commands that set it up."""

    main_file: ClassVar[str | None] = "secret_manager.json"

    name: str = Field(min_length=1)
    title: str = ""
    icon: str = ""
    description: str = ""
    config_fields: list[ConfigFieldSpec] = Field(default_factory=list)
    install: OsCommandsSpec = Field(default_factory=OsCommandsSpec)
    login: OsCommandsSpec = Field(default_factory=OsCommandsSpec)
    #: Exits 0 when this machine can read the vault.
    check: str = ""
    #: Gives ``{email}`` read access to the vault.
    grant: str = ""
    #: Exits 0 while access is open on this machine (signed in, unlocked). Must never prompt: it is run to
    #: show a state. Empty: the state is not known without asking for a value.
    status: str = ""
    #: Seals access on this machine (sign out, lock); ``login`` opens it again. Empty: it cannot be closed.
    close: str = ""
    #: How long an open access lasts unused before the manager seals it by itself; 0: it does not. Its state is
    #: asked again once that time has passed — not before, because asking may count as using it.
    idle_seconds: int = 0
    #: Environment for every command, filled like a command (``{"OP_ACCOUNT": "{account}"}``); a
    #: variable whose placeholder the vault's config does not fill is left out.
    env: dict[str, str] = Field(default_factory=dict)
    #: What the person does when sign-in fails (a desktop-app setting, an approval): shown by the setup wizard.
    login_help: str = ""
    #: Signs this machine in to the manager itself, before any vault exists (``op signin``). Run by the
    #: add-vault screen's sign-in button, unless ``cloud_provider`` is a cloud driver: its login runs instead.
    sign_in: OsCommandsSpec = Field(default_factory=OsCommandsSpec)
    #: That button's words ("Open 1Password", "Sign in with Google").
    sign_in_label: str = ""
    #: The vault config field a person may change afterwards from the discovered choices (``vault``).
    choice_field: str = ""
    #: The cloud (``CloudLinkSpec.provider``) whose projects this manager can list; its store's
    #: ``discover`` lists them as ``choices`` when no project is linked. A cloud driver by that name
    #: (``cloud_driver.json``) is also what signs this manager in and out. Empty: none.
    cloud_provider: str = ""


class DiscoveryCheckSpec(DataSpec):
    """One thing the add-vault screen checked on this machine."""

    id: str = Field(min_length=1)
    label: str = ""
    state: Literal["ok", "missing", "signed_out", "failed", "pending"] = "ok"
    detail: str = ""


class DiscoveryChoiceSpec(DataSpec):
    """One place the vault could point at (a 1Password vault, a cloud project)."""

    value: str = Field(min_length=1)
    label: str = ""
    detail: str = ""


class ManagerDiscoverySpec(DataSpec):
    """What a manager found on this machine when asked to set itself up — never a value.

    ``needs`` empty: ``name`` + ``config`` are a vault ready to save, nothing to ask. ``install`` /
    ``sign_in``: the person presses the one button, then it is asked again. ``pick``: ``choices`` are listed;
    with ``links_cloud`` the pick links the Flowpad project to that cloud project and it is asked again.
    """

    spec_kind: ClassVar[str] = "secrets.discovery"

    checks: list[DiscoveryCheckSpec] = Field(default_factory=list)
    needs: Literal["", "install", "sign_in", "pick"] = ""
    name: str = ""
    config: dict[str, str] = Field(default_factory=dict)
    choices: list[DiscoveryChoiceSpec] = Field(default_factory=list)
    links_cloud: str = ""
    #: The words over ``choices`` ("Cloud project for shop").
    pick_label: str = ""
    #: Why it stopped (the manager's sign-in help, the tool's last line).
    detail: str = ""
