"""``hub`` — a cloud deployment's values, held by the hub (its confidential env vars, in the hub SOD).

The store a cloud deployment keeps its values in. From here a value goes IN (``save``: "use mine",
``flow credentials set --deployment``) and can be removed (``forget``); names can be listed. A value
never comes back out: ``load`` answers nothing — the hub places the values on the deployment's machine
when it starts, and that machine reads them from its own env file.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, ClassVar, Iterable, Mapping

from pydantic import ConfigDict, Field, SecretStr

from flow_sdk.schema.data_spec.secret_vault_spec import SecretRefSpec
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.secrets.active import VAULT_REFS_VAR, dump_vault_refs, parse_vault_refs
from flow_sdk.secrets.store import SecretStore, plain_values, register_store

if TYPE_CHECKING:
    from flow_sdk.core.entity.entity_env.env_types import EnvVarType

logger = logging.getLogger(__name__)


def _confidential() -> tuple[EnvVarType, ...]:
    """The hub's confidential kinds: a stored value, never a plain variable."""
    from flow_sdk.core.entity.entity_env.env_types import EnvVarType  # noqa: PLC0415 - the contract imports no core

    return (EnvVarType.API_KEY, EnvVarType.OAUTH_TOKEN)


class HubStoreConfig(DataSpec):
    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "secrets.hub"

    #: The hub Deployment (its id) whose store this is.
    deployment_id: str = Field(min_length=1)


@register_store
class HubStore(SecretStore):
    type_name: ClassVar[str] = "hub"
    config_spec: ClassVar[type[DataSpec]] = HubStoreConfig
    config: HubStoreConfig

    @property
    def where(self) -> str:
        return f"hub deployment {self.config.deployment_id}"

    async def _all(self) -> list[dict]:
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415

        # Raises on an unreachable hub: an outage must not read as "holds nothing" (a save would then
        # create instead of update, a forget would report success).
        rows = await HubProxy.call("GET", BuiltinEntityType.DEPLOYMENT, self.config.deployment_id, "env-var")
        return [r for r in rows or [] if isinstance(r, dict)]

    async def _rows(self) -> list[dict]:
        return [r for r in await self._all() if r.get("var_type") in _confidential()]

    async def visible_value(self, name: str) -> str | None:
        """The value the hub shows of variable ``name`` (a plain variable's own value); None when it holds none."""
        row = next((r for r in await self._all() if r.get("name") == name), None)
        return row.get("visible_value") if row else None

    async def load(self, names: Iterable[str]) -> dict[str, SecretStr]:
        """Nothing: a value stored on the hub is only ever placed on the deployment's machine."""
        return {}

    async def names(self) -> list[str]:
        return [str(r.get("name")) for r in await self._rows()]

    async def save(
        self, values: Mapping[str, Any], *, description: str = "", var_type: EnvVarType | None = None
    ) -> None:
        """``values`` into the deployment's store, each a ``var_type`` row (default: a confidential ``api_key``)."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.core.entity.entity_env.env_types import EnvVarType  # noqa: PLC0415
        from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415

        var_type = var_type or EnvVarType.API_KEY
        held = (
            set(await self.names()) if var_type in _confidential() else {str(r.get("name")) for r in await self._all()}
        )
        for name, value in plain_values(values).items():
            if name in held:
                await HubProxy.call(
                    "PUT",
                    BuiltinEntityType.DEPLOYMENT,
                    self.config.deployment_id,
                    "env-var",
                    name,
                    payload={"value": value},
                )
            else:
                await HubProxy.call(
                    "POST", BuiltinEntityType.DEPLOYMENT, self.config.deployment_id, "env-var",
                    payload={"name": name, "var_type": var_type, "value": value, "description": description or name},
                )  # fmt: skip

    async def forget(self, names: Iterable[str]) -> tuple[list[str], list[str]]:
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
        from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415

        held = set(await self.names())
        deleted: list[str] = []
        kept: list[str] = []
        for name in names:
            if name not in held:
                continue
            try:
                await HubProxy.call("DELETE", BuiltinEntityType.DEPLOYMENT, self.config.deployment_id, "env-var", name)
                deleted.append(name)
            except HubError as e:
                logger.warning("[secrets] the hub kept %s: %s", name, e.status_code)
                kept.append(name)
        return deleted, kept


async def save_vault_refs(deployment_id: str, picked: Mapping[str, SecretRefSpec], drop: Iterable[str]) -> None:
    """The deployment's vault choices (``VAULT_REFS_VAR``): ``picked`` added over what it holds, ``drop`` (variables
    that now have a value of their own) removed. A plain value: names, placed on the machine as they are."""
    from flow_sdk.core.entity.entity_env.env_types import EnvVarType  # noqa: PLC0415

    store = HubStore(HubStoreConfig(deployment_id=deployment_id))
    before = parse_vault_refs(await store.visible_value(VAULT_REFS_VAR) or "")
    gone = set(drop)
    after = {var: ref for var, ref in {**before, **picked}.items() if var not in gone}
    if after != before:
        await store.save(
            {VAULT_REFS_VAR: dump_vault_refs(after)}, description="Secret vault choices", var_type=EnvVarType.PLAIN
        )


__all__ = ["HubStore", "HubStoreConfig", "save_vault_refs"]
