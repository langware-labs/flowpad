"""Hub placement addressing survives adoption and subsequent bridge refreshes."""

from datetime import UTC, datetime, timedelta

from flow_sdk.builtin.deployment import Deployment
from flow_sdk.cloud_client.hub_bridge import HubWsBridge


async def test_hub_placement_origin_survives_adoption_and_bridge_refresh():
    deployment_id = "93666852-34ef-44ef-b4b5-43cf5e13570d"
    node_id = "d0aa95c4-2d52-4e11-bcc8-befb869a3614"
    body = {
        "id": deployment_id,
        "name": "Cloud placement",
        "target": {"provider": "e2b", "scope": "agent-11111111-1111-4111-8111-111111111111"},
        "origin": None,
    }
    await Deployment.adopt_from_hub(body)
    origin = {"kind": "compute_node", "provider": "e2b", "external_id": node_id}
    body.update(origin=origin, updated_date=(datetime.now(UTC) + timedelta(seconds=1)).isoformat())
    await HubWsBridge()._on_data_op({"op": "update", "to_entity": f"deployment-{deployment_id}", "data": body})
    stored = await Deployment.get_by_id(deployment_id)
    assert stored.compute_node_id == node_id


async def test_direct_cloud_adoption_persists_node_address():
    node_id = "01948819-a873-47d8-a152-2955a794f11e"
    row = await Deployment.adopt_from_hub(
        {
            "id": "4d818f03-ac14-415b-87c2-7453b828bdab",
            "name": "Placed",
            "target": {"provider": "e2b", "scope": "agent-11111111-1111-4111-8111-111111111111"},
            "origin": {"kind": "compute_node", "provider": "e2b", "external_id": node_id},
        }
    )
    assert row.compute_node_id == node_id
    assert (await Deployment.get_by_id(row.id)).compute_node_id == node_id


def test_cloud_merge_accepts_explicit_removal_but_preserves_omitted_origin():
    row = Deployment(
        name="Cloud", target={"provider": "e2b", "scope": "agent-test"}, origin={"external_id": "node-before"}
    )
    assert Deployment.merge_hub_payload(row, {"origin": None})["origin"] is None
    assert Deployment.merge_hub_payload(row, {})["origin"] == row.origin


def test_local_origin_stays_private_during_hub_merge():
    row = Deployment(name="Local", target={"provider": "local", "scope": "local"}, origin={"external_id": "local-node"})
    assert Deployment.merge_hub_payload(row, {"origin": {"external_id": "foreign-node"}})["origin"] == row.origin
    assert "origin" in Deployment.fields_not_sent_to_hub()


async def test_bridge_first_cloud_placement_keeps_credentials_in_hub():
    from flow_sdk.builtin.credential_store import Placement
    from flow_sdk.schema.data_spec.deployment_secrets_spec import hub_store

    deployment_id = "64460a95-d85a-49db-8304-11fe0f491998"
    body = {
        "id": deployment_id,
        "name": "New cloud placement",
        "target": {"provider": "e2b", "scope": "agent-11111111-1111-4111-8111-111111111111"},
    }
    await HubWsBridge()._on_data_op(
        {
            "op": "update",
            "to_entity": f"deployment-{deployment_id}",
            "data": body,
        }
    )
    stored = await Deployment.get_by_id(deployment_id)
    placement = await Placement.of(stored)
    assert placement.secrets.store == hub_store(deployment_id)


async def test_late_bridge_materialization_preserves_adopted_private_binding(monkeypatch):
    import asyncio

    from flow_sdk.schema.data_spec.deployment_secrets_spec import DeploymentSecretsSpec
    from flow_sdk.secrets import SecretStoreRef

    deployment_id = "39185678-6352-4fb9-b3aa-6f6e3379c089"
    body = {
        "id": deployment_id,
        "name": "Racing placement",
        "target": {"provider": "e2b", "scope": "agent-11111111-1111-4111-8111-111111111111"},
    }
    read_empty = asyncio.Event()
    resume = asyncio.Event()
    original = Deployment.get_one

    async def pause_first_read(cls, *args, **kwargs):
        row = await original(*args, **kwargs)
        if not read_empty.is_set():
            read_empty.set()
            await resume.wait()
        return row

    monkeypatch.setattr(Deployment, "get_one", classmethod(pause_first_read))
    pushed = asyncio.create_task(
        HubWsBridge()._on_data_op(
            {
                "op": "update",
                "to_entity": f"deployment-{deployment_id}",
                "data": body,
            }
        )
    )
    await read_empty.wait()
    try:
        adopted = await Deployment.adopt_from_hub(body)
        binding = DeploymentSecretsSpec(store=SecretStoreRef(type="vault", config={"prefix": "private-placement"}))
        adopted.secrets = binding
        await adopted.save()
    finally:
        resume.set()
    await pushed
    assert (await Deployment.get_by_id(deployment_id)).secrets == binding


async def test_bridge_local_placement_inherits_this_computer_binding():
    from flow_sdk.builtin.faas.compute_node import ComputeNode

    deployment_id = "9ddbaef4-c5d7-4bd3-948b-d8c03eb16120"
    await HubWsBridge()._on_data_op(
        {
            "op": "update",
            "to_entity": f"deployment-{deployment_id}",
            "data": {
                "id": deployment_id,
                "name": "Local placement",
                "target": {"provider": "local", "scope": "local"},
                "origin": {"external_id": ComputeNode._local_id()},
            },
        }
    )
    stored = await Deployment.get_by_id(deployment_id)
    assert stored.is_local
    assert stored.secrets is None


async def test_hub_refresh_keeps_the_box_serving_its_agent():
    """`serving` is this machine's own flag: the hub never holds it, so a hub refresh must not reset it.
    It did -- every resume pushed the row, `serving` came back False, and the box stopped its agent."""
    deployment_id = "5b1c7a52-8d0e-4c1f-9a77-3f0f6b2d9e11"
    body = {
        "id": deployment_id,
        "name": "Agent on its box",
        "target": {"provider": "gcp_vm", "scope": "agent-11111111-1111-4111-8111-111111111111"},
    }
    row = await Deployment.adopt_from_hub(body)
    row.serving = True
    await row.save()
    body.update(
        status={"provider_state": "running"}, updated_date=(datetime.now(UTC) + timedelta(seconds=1)).isoformat()
    )
    await HubWsBridge()._on_data_op({"op": "update", "to_entity": f"deployment-{deployment_id}", "data": body})
    assert (await Deployment.get_by_id(deployment_id)).serving is True
    assert "serving" in Deployment.fields_not_sent_to_hub()


def test_a_placement_running_on_this_machine_keeps_its_local_target_across_hub_refresh():
    """The box that runs a cloud placement holds it as local. A hub refresh carried the hub's view of the
    target (`gcp_vm`), the row stopped being local here, and the box's supervisor dropped its agent."""
    row = Deployment(name="On this box", target={"provider": "local", "scope": "agent-test"}, serving=True)
    hub = {
        "name": "On this box",
        "target": {"provider": "gcp_vm", "scope": "agent-test", "location": "https://hub/compute_node/x/open"},
        "origin": {"kind": "gcp_vm", "provider": "gcp_vm", "external_id": "compute_node-x"},
    }
    merged = Deployment.merge_hub_payload(row, hub)
    assert merged["target"] == row.target
    assert merged["origin"] == row.origin
    assert Deployment(**merged).is_local


async def test_a_cloud_machines_own_placement_reads_its_local_store(monkeypatch):
    """On the box a deployment runs on, its values are placed LOCALLY (``place_values``): a process under that
    deployment must read them there, not from the write-only hub store a desktop binds the same row to.
    Seen live: an invite box's agent reported its approved env vars unset while the box's env file held them."""
    import flow_sdk.instance_settings.runtime as runtime
    from flow_sdk.builtin.credential_store import Placement
    from flow_sdk.schema.data_spec.deployment_secrets_spec import hub_store

    deployment_id = "a1b2c3d4-0000-4000-8000-000000000001"
    node = "a5cf8b08-8954-4123-8464-94e89ae9233c"
    body = {
        "id": deployment_id,
        "name": "Invite box",
        "target": {"provider": "e2b", "scope": "agent-11111111-1111-4111-8111-111111111111"},
        "origin": {"external_id": f"compute_node-{node}"},
    }
    await HubWsBridge()._on_data_op({"op": "update", "to_entity": f"deployment-{deployment_id}", "data": body})
    stored = await Deployment.get_by_id(deployment_id)

    # A desktop looking at that cloud deployment: the hub keeps its values.
    monkeypatch.setattr(runtime, "get_assigned_compute_node", lambda: None)
    assert (await Placement.of(stored)).secrets.store == hub_store(deployment_id)

    # The box itself: its own placement reads this machine's store, where the hub put the values.
    monkeypatch.setattr(runtime, "get_assigned_compute_node", lambda: f"compute_node-{node}")
    here = await Placement.of(stored)
    assert here.secrets.store != hub_store(deployment_id)
    assert here.deployment_id == str((await Deployment.this_computer()).id)


async def test_a_project_deployed_on_this_machine_reads_the_placed_environment(monkeypatch):
    """Seen live on an invite box: the agent's process runs under a provider-``local`` project deployment whose node is
    the box's OWN local node (not the hub-assigned id) and whose stored environment is ``development``. The values were
    placed in the box's default environment, so the process must resolve as this computer."""
    import flow_sdk.instance_settings.runtime as runtime
    from flow_sdk.builtin.credential_store import Placement
    from flow_sdk.builtin.faas.compute_node import ComputeNode

    deployment_id = "a1b2c3d4-0000-4000-8000-000000000002"
    body = {
        "id": deployment_id,
        "name": "Project here",
        "environment": "development",
        "target": {"provider": "local", "scope": "project-11111111-1111-4111-8111-111111111111"},
        "origin": {"external_id": ComputeNode._local_id()},
    }
    await HubWsBridge()._on_data_op({"op": "update", "to_entity": f"deployment-{deployment_id}", "data": body})
    monkeypatch.setattr(
        runtime, "get_assigned_compute_node", lambda: "compute_node-dad8871a-0000-4000-8000-000000000000"
    )
    here = await Placement.of(await Deployment.get_by_id(deployment_id))
    assert here.deployment_id == str((await Deployment.this_computer()).id)


async def test_a_mirrored_placement_stays_under_the_project_it_places():
    """The hub's ``project_id`` names the clone on the machine; here the row is listed by its owning project."""
    deployment_id, owning = "5f0f4f0e-4a3e-4f43-9d5a-3f5a1f0c6a11", "006421bf-aa96-4428-bc9b-ea8dbf75bde1"
    await Deployment.mirror_from_hub(
        {
            "id": deployment_id,
            "name": "eran-desk (e2b)",
            "parent_type_id": f"project-{owning}",
            "project_id": "ecf82baf-3c60-49bb-9d29-7899beb9b870",
            "target": {"provider": "e2b", "scope": f"project-{owning}"},
        }
    )
    assert (await Deployment.get_by_id(deployment_id)).project_id == owning


async def test_an_adopted_placement_is_listed_under_its_project(tmp_path):
    from flow_sdk.builtin.project import Project

    project = Project(name=f"placed-{tmp_path.name}", fs_storage_mount_path=str(tmp_path))
    await project.save()

    row = await Deployment.adopt_from_hub(
        {
            "id": "7c0d1f3a-9a2e-4c64-9d0b-2f4f7a1c5e11",
            "name": "Placed",
            "parent_type_id": str(project.typeid),
            "target": {"provider": "e2b", "scope": str(project.typeid)},
        }
    )

    assert [d.id for d in await Deployment.get_all({}, project.typeid)] == [row.id]


async def test_the_update_in_progress_on_the_hub_is_shown_here_and_update_now_reaches_it(monkeypatch):
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    deployment_id = "5b0c1c53-6f5c-4a0e-9a3b-0f6f1f3f7c11"
    version = {
        "project_id": "6d0a7a1e-58c5-4d0c-8f0e-6f1f0b8f1a22",
        "number": 4,
        "commit": "b" * 40,
        "state": "saved",
        "saved_at": "2026-12-16T08:00:00Z",
    }
    body = {
        "id": deployment_id,
        "name": "Cloud",
        "target": {"provider": "e2b", "scope": "m"},
        "source_version": 3,
        # As the hub keeps it: the source and the way back are its own.
        "pending_upgrade": {
            "origin": {"url": "x"},
            "commit": "b" * 40,
            "version": version,
            "now": False,
            "asked_at": "2026-12-16T08:00:00+00:00",
            "previous_facts": {"n": 1},
            "send_id": "s",
        },
    }
    await Deployment.adopt_from_hub(body)
    stored = await Deployment.get_by_id(deployment_id)
    assert (stored.source_version, stored.pending_upgrade.version.number, stored.pending_upgrade.now) == (3, 4, False)

    sent = []

    async def _call(*args, payload=None, **_):
        sent.append((args[-1], payload))
        return body

    monkeypatch.setattr(HubProxy, "call", _call)
    await stored.update(now=True, send_id=stored.pending_upgrade.send_id)
    assert sent == [("update", {"now": True, "send_id": "s"})]

    body.update(
        pending_upgrade=None, source_version=4, updated_date=(datetime.now(UTC) + timedelta(seconds=1)).isoformat()
    )
    assert await Deployment.mirror_hub_row(body)
    stored = await Deployment.get_by_id(deployment_id)
    assert (stored.source_version, stored.pending_upgrade) == (4, None)


async def test_update_publishes_this_computers_newer_version_first(monkeypatch, tmp_path):
    from flow_sdk.builtin.project import Project
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    from flow_sdk.utils.git import _sync

    folder = tmp_path / "trial"  # ``tmp_path`` itself holds this instance's own records
    folder.mkdir()

    def git(*args):
        return _sync(str(folder), "-c", "user.name=t", "-c", "user.email=t@example.test", *args)

    git("init", "-q")
    (folder / "a.txt").write_text("one", encoding="utf-8")
    project = Project(name="Trial", fs_storage_mount_path=str(folder))
    await project.save()
    git("add", "-A")
    git("commit", "-qm", "one")
    deployed = git("rev-parse", "HEAD")
    row = await Deployment.adopt_from_hub(
        {
            "id": "0e0f5d0b-6a55-4a5c-9d0d-5a0f3c1f7a44",
            "name": "Cloud",
            "target": {"provider": "e2b", "scope": "m"},
            "parent_type_id": f"project-{project.id}",
            "source_revision": deployed,
        }
    )
    assert (await row.local_version()).newer == 0

    (folder / "a.txt").write_text("two", encoding="utf-8")
    assert (await row.local_version()).uncommitted == 1
    git("commit", "-qam", "two")
    version = await row.local_version()
    assert (version.commit, version.newer, version.uncommitted) == (git("rev-parse", "HEAD"), 1, 0)
    row.source_revision = "f" * 40
    assert (await row.local_version()).newer is None, "a revision this computer does not have is unknown, not new"

    steps = []

    async def _step(self, *_, **__):
        steps.append("publish")

    async def _call(*args, **_):
        steps.append(args[-1])
        return {}

    monkeypatch.setattr(Project, "ensure_on_hub", _step)
    monkeypatch.setattr(Project, "publish_files_to_hub", _step)
    monkeypatch.setattr(HubProxy, "call", _call)
    await row.publish_local(project.typeid)
    await row.update()
    assert steps == ["publish", "publish", "update"]
