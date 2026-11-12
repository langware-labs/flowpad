"""Backward-compat shim: delegates entity-class lookups to SchemaRegistry."""
from flow_sdk.fs_store.schema_registry import SchemaRegistry


class _EntityRegistryShim:
    """What is left of the old TypeRegistry: the lookup the DB driver uses."""

    def get(self, name: str):
        return SchemaRegistry.get_entity_cls(name)

    def register(self, type_name: str, entity=None) -> None:
        pass  # no-op — registration now via __init_subclass__ → SchemaRegistry


type_registry = _EntityRegistryShim()
