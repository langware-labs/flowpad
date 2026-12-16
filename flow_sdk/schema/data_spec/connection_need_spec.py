"""A provider's connection and what its grant must cover — named by a dependency or a Credential's sign-in
method, never holding the token (the hub, or this instance's connection store, does)."""

from __future__ import annotations

from typing import ClassVar

from pydantic import ConfigDict, Field, field_validator

from flow_sdk.schema.data_spec.spec import DataSpec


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
    #: Asked, in place of ``write_scopes``, by a source whose store keeps a dataset's rows.
    row_scopes: list[str] = Field(default_factory=list)

    @field_validator("provider")
    @classmethod
    def _named(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a connection names its provider")
        return value.strip()


__all__ = ["ConnectionNeedSpec"]
