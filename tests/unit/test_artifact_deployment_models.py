from __future__ import annotations

import asyncio
import uuid

import pytest

from flow_sdk.builtin.artifact import Artifact
from flow_sdk.builtin.deployment import Deployment
from flow_sdk.worldview.models import DeploymentObservation, DeploymentTarget


def test_artifact_reads_legacy_shape_but_emits_new_contract(tmp_path):
    artifact = Artifact(
        name="Web",
        artifact_type="WEBAPP",
        path=str(tmp_path / "web"),
        port="8080",
    )
    payload = artifact.model_dump(mode="json")
    assert artifact.kind == "application.web"
    assert artifact.origin.kind == "local"
    assert all(key not in payload for key in ("artifact_type", "path", "port", "metadata"))
    assert uuid.UUID(artifact.id).version == 4


def test_an_inventoried_resource_kind_rides_its_origin_and_artifact_references_are_valid():
    """No stored kind on a Deployment (what it places is its parent); an inventoried cloud resource's
    own kind (``gcp.run.service``) rides on what it carries — its origin."""
    deployment = Deployment(
        name="Service",
        target=DeploymentTarget(provider="gcp", scope="organizations/1"),
        origin={"kind": "gcp.run.service", "provider": "gcp", "external_id": "//run.googleapis.com/x"},
        provider_labels={"team": 7},
    )
    assert "kind" not in deployment.model_dump()
    assert deployment.origin.kind == "gcp.run.service"
    assert deployment.provider_labels == {"team": "7"}
    with pytest.raises(ValueError, match="artifact_id"):
        Deployment(
            name="bad",
            artifact_id="not-an-id",
            target={"provider": "gcp", "scope": "organizations/1"},
        )


def test_deployment_observations_distinguish_real_zero_from_missing_data():
    deployment = Deployment(
        name="Service",
        target={"provider": "gcp", "scope": "projects/demo"},
        observations={
            "cost": DeploymentObservation(
                metric="cost.net",
                value=0,
                unit="USD",
                observed_at="2026-07-19T00:00:00Z",
                window_start="2026-06-19T00:00:00Z",
                window_end="2026-07-19T00:00:00Z",
                source="gcp.billing.detailed_export",
            ),
            "activity": DeploymentObservation(
                metric="activity.requests",
                coverage="unavailable",
                observed_at="2026-07-19T00:00:00Z",
                window_start="2026-07-18T00:00:00Z",
                window_end="2026-07-19T00:00:00Z",
                source="gcp.monitoring",
            ),
        },
    )

    assert deployment.observations["cost"].value == 0
    assert deployment.observations["activity"].value is None
    with pytest.raises(ValueError, match="must not carry a value"):
        DeploymentObservation(
            metric="activity.requests",
            coverage="unavailable",
            value=0,
            observed_at="2026-07-19T00:00:00Z",
            source="gcp.monitoring",
        )
    with pytest.raises(ValueError, match="finite"):
        DeploymentObservation(
            metric="cost.net",
            value=float("nan"),
            unit="USD",
            observed_at="2026-07-19T00:00:00Z",
            source="gcp.billing.detailed_export",
        )


def test_deployment_observation_contract_rejects_coercion_and_incomparable_windows():
    with pytest.raises(ValueError, match="number"):
        DeploymentObservation(
            metric="cost.net",
            value="12.5",
            unit="USD",
            observed_at="2026-07-19T00:00:00Z",
            source="gcp.billing.detailed_export",
        )
    with pytest.raises(ValueError, match="RFC3339"):
        DeploymentObservation(
            metric="size.provisioned_bytes",
            value=10,
            unit="bytes",
            observed_at="2026-07-19 00:00:00",
            source="gcp.asset_inventory",
        )
    with pytest.raises(ValueError, match="RFC3339"):
        DeploymentObservation(
            metric="size.provisioned_bytes",
            value=10,
            unit="bytes",
            observed_at="2026-02-30T00:00:00Z",
            source="gcp.asset_inventory",
        )
    with pytest.raises(ValueError, match="declared window"):
        Deployment(
            name="No cost window",
            kind="gcp.run.service",
            target={"provider": "gcp", "scope": "projects/demo"},
            observations={
                "cost": {
                    "metric": "cost.net",
                    "value": 12.5,
                    "unit": "USD",
                    "observed_at": "2026-07-19T00:00:00Z",
                    "source": "gcp.billing.detailed_export",
                }
            },
        )
    with pytest.raises(ValueError, match="cost|size|activity"):
        Deployment(
            name="Unknown observation",
            kind="gcp.run.service",
            target={"provider": "gcp", "scope": "projects/demo"},
            observations={
                "latency": {
                    "metric": "activity.latency",
                    "value": 10,
                    "unit": "ms",
                    "observed_at": "2026-07-19T00:00:00Z",
                    "source": "gcp.monitoring",
                }
            },
        )


@pytest.mark.asyncio
async def test_two_upserts_at_the_same_time_make_one_placement(tmp_records_root, monkeypatch):
    """Two web apps of one project indexed at once both ask for the project's local placement."""
    parent, find = f"project-{uuid.uuid4()}", Deployment.find_existing

    async def slow_find(*args, **kwargs):
        found = await find(*args, **kwargs)
        await asyncio.sleep(0.05)  # long enough for the other one to look too
        return found

    monkeypatch.setattr(Deployment, "find_existing", slow_find)
    payload = {"name": "p (local)", "target": {"provider": "local", "scope": "s"}}
    first, second = await asyncio.gather(
        *(Deployment.upsert(parent_type_id=parent, provider="local", payload=dict(payload)) for _ in range(2))
    )

    assert first.id == second.id
    assert len(await Deployment.get_all({"match": {"parent_type_id": parent}})) == 1


@pytest.mark.asyncio
async def test_a_placement_made_meanwhile_keeps_what_it_has(tmp_records_root):
    """A plain launch that saw no placement must not reset the one a deploy has made since."""
    parent = f"project-{uuid.uuid4()}"
    target = {"provider": "local", "scope": "s"}
    made = await Deployment.upsert(
        parent_type_id=parent, provider="local", payload={"name": "deployed", "target": target, "identity": "user"}
    )
    launched = await Deployment.upsert(
        parent_type_id=parent,
        provider="local",
        payload={"name": "launched", "target": target, "identity": "none"},
        keep_existing=True,
    )

    stored = await Deployment.get_by_id(made.id)
    assert launched.id == made.id
    assert (stored.name, stored.identity) == ("deployed", "user")
