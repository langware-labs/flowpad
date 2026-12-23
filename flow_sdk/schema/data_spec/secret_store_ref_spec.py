"""``SecretStoreRef``: a secret store named as a value. A schema, so the schemas that hold one (a data source's,
a deployment's) need not import the store machinery above them."""
from __future__ import annotations

import json
from typing import Any, ClassVar

from pydantic import ConfigDict, Field

from flow_sdk.schema.data_spec.spec import DataSpec


class SecretStoreRef(DataSpec):
    """A store as a value — what a consumer persists to find its store again. Never a value."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "secrets.store_ref"

    type: str
    config: dict[str, Any] = Field(default_factory=dict)
    #: The provider of the connection a store that acts as an account is bound to (``""``: none).
    #: Not config: the account comes from the connection, and a restart re-binds it from here.
    #: Omitted when empty, so an unbound store — every local store's ref, and every row saved
    #: before a store could act as an account — dumps byte-identical as ``{type, config}``.
    connection: str = Field(default="", exclude_if=lambda v: not v)

    @property
    def key(self) -> tuple[str, str]:
        """Equal for two refs that name the same place."""
        return (self.type, json.dumps(self.config, sort_keys=True))
