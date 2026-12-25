"""``plugin.json`` as an asset: whose file it is, where its id lives, and that nothing else in it moves."""
import json
import uuid

import pytest

from flow_sdk.assets import AssetFolder
from flow_sdk.assets.identity_carrier import UnclaimedPath
from flow_sdk.assets.types.agent_plugin import extract_agent_plugin, read_manifest
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.indexer.functions.agent_plugin import agent_plugin_fn
from flow_sdk.fs_store.schema_registry import SchemaRegistry
from tests.fixtures.identity import resolve_id
from tests.utils import support_kit

SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"


@pytest.fixture
def info():
    import flow_sdk.fs_store.indexer.registrations  # noqa: F401, PLC0415

    return SchemaRegistry.get("agent_plugin")


def test_the_id_goes_into_flowpads_block_and_every_other_key_stays(tmp_path, info):
    path = tmp_path / "plugin.json"
    path.write_text(json.dumps({"$schema": SCHEMA, "name": "a", "odd": [1], "extensions": {"com.x": {"y": 1}}}))
    first = resolve_id(info, path)
    assert uuid.UUID(first).version == 4
    assert resolve_id(info, path) == first
    assert json.loads(path.read_text()) == {
        "$schema": SCHEMA, "name": "a", "odd": [1], "extensions": {"com.x": {"y": 1}, "ai.flowpad": {"id": first}},
    }


@pytest.mark.parametrize("text", ['{"type": "panel", "id": "grafana-clock"}', "{ // half typed", "[]"])
def test_a_plugin_json_that_is_not_ours_is_no_asset_and_never_written_into(tmp_path, info, text):
    path = tmp_path / "plugin.json"
    path.write_text(text)
    assert AssetFolder(path=tmp_path).assets() == []  # and the rest of the folder still scans
    with pytest.raises(UnclaimedPath):
        resolve_id(info, path)
    assert read_manifest(path) is None
    assert extract_agent_plugin(FSRef(path), str(uuid.uuid4())) == []
    assert agent_plugin_fn([FSRef(tmp_path)], None) == []


def test_the_walk_finds_the_projects_plugins_and_no_others(tmp_path):
    support_kit.write_plugin(tmp_path)
    for name in ("refund-kit", "onboarding-kit"):
        support_kit.write_plugin(tmp_path / "plugins" / name)
    support_kit.write_plugin(tmp_path / "vendor" / "theirs")
    found = agent_plugin_fn([FSRef(tmp_path)], None)
    assert [str(ref._path.relative_to(tmp_path)) for ref in found] == [
        "plugin.json", "plugins/onboarding-kit/plugin.json", "plugins/refund-kit/plugin.json",
    ]
    (record,) = extract_agent_plugin(found[0], support_kit.ID)
    assert (record.name, record.id) == ("support-kit", support_kit.ID)
