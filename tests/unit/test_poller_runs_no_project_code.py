"""The poller's tick must never be what runs a project's own driver code for the first time.

# do not increase timeout without approval
"""

import json
import uuid

import pytest

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import PROJECT_CODE_SETUP_DETAIL, DataSource, SourceStatus
from flow_sdk.builtin.faas.compute_node import ComputeNode
from flow_sdk.builtin.project import Project
from flow_sdk.fs_store.indexer.auto_index import maybe_auto_index
from flow_sdk.fs_store.operations import all_projects
from flow_sdk.ingest import poller
from flow_sdk.ingest.driver_runtime import DRIVERS

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

SOURCE = """
from pathlib import Path
from flow_sdk.sources.families import RecordSource

(Path(__file__).parent / "RAN").touch()


class Feed(RecordSource):
    provider = "{name}"
"""


async def test_a_projects_driver_runs_on_verify_not_on_the_pollers_tick(tmp_path, monkeypatch):
    # A project as its author ships it: a driver, an agent, and a source of that driver owned by that agent.
    monkeypatch.setattr(all_projects, "scan_admits_project_folder", lambda *_a, **_k: True)  # tmp_path is a temp dir
    name, agent_id, source_id = f"feed-{uuid.uuid4().hex[:8]}", str(uuid.uuid4()), str(uuid.uuid4())
    assets = tmp_path / "workspace" / "cloned" / "agentic-assets"
    for folder in (assets / "data_driver" / name, assets / "agent" / "helper", assets / "data_source" / "feed"):
        folder.mkdir(parents=True)
    driver = assets / "data_driver" / name
    manifest = {"schema": 1, "name": name, "title": "Feed", "kind": f"datasource.{name.replace('-', '_')}", "ns": "acme"}
    (driver / "data_driver.json").write_text(json.dumps(manifest))
    (driver / "source.py").write_text(SOURCE.format(name=name))
    agent = {"type": "agent", "id": agent_id, "name": "helper", "version": 1, "title": "Helper", "description": "helper"}
    (assets / "agent" / "helper" / "agent.json").write_text(json.dumps(agent))
    (assets / "agent" / "helper" / "system_prompt.md").write_text("Be brief.\n")
    source = {"type": "data_source", "id": source_id, "name": "feed", "data_driver_name": name,
              "data_driver_config": {"url": "https://example.test/feed"}, "owner": f"agent-{agent_id}"}
    (assets / "data_source" / "feed" / "data_source.json").write_text(json.dumps(source))

    await ComputeNode.get_local(create=True)
    project = Project.model_validate({"fs_storage_mount_path": str(assets.parent), "name": f"cloned-{name}"})
    project.id = Project.allocate_id(project.model_dump())
    await project.save()
    all_projects.invalidate_projects_cache()
    await maybe_auto_index(str(project.id), created=False)  # what selecting the project schedules
    assert (await DataSource.get_by_id(source_id)).status == SourceStatus.NEW.value

    await poller.dispatch_due_sources(spawn=lambda coro: coro.close(), only={source_id})

    row = await DataSource.get_by_id(source_id)
    assert not (driver / "RAN").exists(), "the poller's tick imported the project's source.py"
    assert (row.status, row.setup_detail) == (SourceStatus.SETUP.value, PROJECT_CODE_SETUP_DETAIL)

    await row.verify()  # the person's yes

    assert (driver / "RAN").exists()
    assert (await DataSource.get_by_id(source_id)).status == SourceStatus.ACTIVE.value
    DRIVERS.unregister(name)  # a restart: the yes is remembered, so a tick loads it again
    assert await DataDriver.find(name) is not None
    DRIVERS.unregister(name)
