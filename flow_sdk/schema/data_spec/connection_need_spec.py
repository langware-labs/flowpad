"""A provider's connection and what its grant must cover — named by a dependency or a Credential's sign-in
method, never holding the token (the hub, or this instance's connection store, does)."""

from __future__ import annotations

from typing import ClassVar

from pydantic import ConfigDict, Field, field_validator

from flow_sdk.schema.data_spec.spec import DataSpec


class ConnectionRef(DataSpec):
    """Which connection: a provider, one of its scope groups, and (from phase 7) the account."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "connection.ref"

    provider: str
    #: The provider's scope group; empty — its default group, whose token is the provider's own.
    group: str = ""
    #: The account signed in; empty — the one account a provider has today.
    account: str = ""

    def token_name(self, base: str, default_group: str = "") -> str:
        """The name its token is stored under, from the provider's own (:func:`token_name`)."""
        return token_name(base, self.group, default_group)


def token_name(base: str, group: str, default_group: str = "") -> str:
    """A scope group's stored token name, from the provider's own (``google_credentials`` + ``gmail`` →
    ``google_gmail_credentials``). The default group's token is the provider's own."""
    if not group or group == default_group:
        return base
    stem = base.removesuffix("_credentials")
    return f"{stem}_{group}_credentials" if stem != base else f"{base}_{group}"


class ConnectionNeedSpec(DataSpec):
    """A provider's connection and what its grant must cover. Never a token: the hub holds that."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "dependency.connection"

    provider: str
    #: The provider's scope group (``<group>``); empty — the provider's default group.
    group: str = ""
    scopes: list[str] = Field(default_factory=list)
    #: Asked only by an asset that writes (a source that is not read-only).
    write_scopes: list[str] = Field(default_factory=list)
    #: Asked, beside ``write_scopes``, by a source whose store keeps a dataset's rows.
    row_scopes: list[str] = Field(default_factory=list)

    @field_validator("provider")
    @classmethod
    def _named(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a connection names its provider")
        return value.strip()


__all__ = ["ConnectionNeedSpec", "ConnectionRef", "token_name"]
