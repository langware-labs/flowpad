"""A ``DataDriver`` is a folder asset whose main doc is the FLAT manifest:
the header is the whole document, under the file's own keys."""
from __future__ import annotations

import json

import pytest

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.dependencies.declared import dependencies_of_auth
from flow_sdk.fs_store.origin.local_origin import local_origin_for_path
from flow_sdk.fs_store.schema_registry import SchemaRegistry
from flow_sdk.schema.data_spec.data_driver_spec import AuthSpec, DataDriverSpec, FieldHints
from flow_sdk.schema.types import EntityType

pytestmark = pytest.mark.timeout(5)


def test_store_writes_a_flat_manifest_and_load_reads_it_back(tmp_path):
    ser = SchemaRegistry.get(EntityType.DATA_DRIVER).serializer()
    spec = DataDriver(
        name="wiki", title="Wiki", description="d", icon_name="Book", setup_wiki="setup",
        requires={"flow_sdk": ">=0.2"}, dependencies=dependencies_of_auth(AuthSpec(connector="google", scopes=["s"])),
        reflect=["none", "copy"],
        config={"root": FieldHints(type="path", label="Root")},
    )
    root = tmp_path / "wiki"
    ser.store(spec, local_origin_for_path(root))

    doc = json.loads((root / "data_driver.json").read_text())
    assert "metadata" not in doc, "no data_field ⇒ the header IS the document"
    assert doc["schema"] == 1 and "manifest_schema" not in doc, "the file keeps its own key"
    assert doc["config"]["root"]["type"] == "path"
    assert "runtime" not in doc, "derived from the folder, never authored"

    back = ser.load(DataDriver, local_origin_for_path(root))
    for name in set(DataDriverSpec.model_fields) - {"auth"}:  # auth: computed from dependencies, never written
        assert getattr(back, name) == getattr(spec, name), name
    assert "auth" not in doc and back.auth.connector == "google"
