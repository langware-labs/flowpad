from __future__ import annotations

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.artifact import Artifact
from flow_sdk.builtin.deployment import Deployment
from flow_sdk.responses.response import ApiResponse
from flow_sdk.worldview.models import (
    DeploymentTarget,
    InventoryOrganization,
    InventorySnapshot,
    OrganizationInventory,
)
from flow_sdk.worldview.service import link_artifact

pytestmark = pytest.mark.asyncio


async def test_worldview_load_shows_a_manually_linked_artifact(client):
    artifact = Artifact(id=mint_uuid(), name="API artifact", kind="application.web")
    deployment = Deployment(
        id=mint_uuid(),
        name="API deployment",
        target=DeploymentTarget(provider="local", scope="machine"),
    )
    await artifact.save(notify=False)
    await deployment.save(notify=False)

    linked = await link_artifact(deployment.id, artifact.id)
    assert linked.artifact_link_source == "manual"

    loaded = await client.get("/api/v1/worldview/deployment")
    loaded_body = ApiResponse(**loaded.json())
    assert loaded_body.status == "SUCCESS"
    assert loaded_body.data["schema_version"] == 1
    assert loaded_body.data["projection"] == "deployment"
    assert loaded_body.data["counts"]["nodes"] == len(loaded_body.data["nodes"])
    assert any(
        edge["kind"] == "deployed_as" and edge["topology"] == "association" for edge in loaded_body.data["edges"]
    )


@pytest.mark.parametrize(
    ("method", "projection"),
    [("get", "world"), ("get", "organization"), ("get", "unknown"), ("post", "world")],
)
async def test_worldview_rejects_unsupported_local_projections(client, method, projection):
    suffix = "/refresh" if method == "post" else ""
    response = await getattr(client, method)(f"/api/v1/worldview/{projection}{suffix}")
    body = ApiResponse(**response.json())
    assert response.status_code == 400
    assert body.status == "FAIL"
    assert body.message == f"WorldView projection '{projection}' is not supported by this backend"
    assert body.data == {
        "code": "worldview_projection_not_supported",
        "supported_projections": ["deployment"],
    }


async def test_worldview_sync_endpoint_accepts_a_fake_read_only_provider(client, monkeypatch):
    import flow_sdk.server.routes.worldview as route_module
    from flow_sdk.worldview.service import sync_worldview as sync_with

    class FakeProvider:
        name = "gcp"

        async def collect(self):
            return InventorySnapshot(
                provider="gcp",
                observed_at="2026-07-18T13:00:00Z",
                organizations=[
                    OrganizationInventory(
                        organization=InventoryOrganization(
                            id="api-fake-org",
                            name="API Fake Org",
                            full_resource_name=("//cloudresourcemanager.googleapis.com/organizations/api-fake-org"),
                        )
                    )
                ],
            )

    async def fake_sync():
        return await sync_with(FakeProvider())

    monkeypatch.setattr(route_module, "sync_worldview", fake_sync)
    response = await client.post("/api/v1/worldview/deployment/refresh")
    body = ApiResponse(**response.json())
    assert body.status == "SUCCESS"
    assert body.data["sync"]["organizations_succeeded"] == 1
    # No synthetic root row stands in for the provider any more — the sync
    # report travels in the response instead of in a fake entity's labels.
    assert body.data["root"] is None
