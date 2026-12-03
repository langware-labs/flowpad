"""``gcp`` sets itself up: the GCP project comes from the Flowpad project's cloud link; with none it lists the
projects (Secret Manager on first) and the pick links the project. Against a fake ``gcloud``."""
from __future__ import annotations

import json
import shutil
import sys
import types

import httpx
import pytest

from flow_sdk.schema.data_spec.project_manifest_spec import CloudLinkSpec
from flow_sdk.secrets.managers import cloud_manager, discover, store_class

GcpStore = store_class("gcp")

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(10)]  # do not increase timeout without approval


@pytest.fixture
def gcloud(monkeypatch):
    calls: list[list[str]] = []

    async def run(args):
        calls.append(list(args))
        answers = {
            "version": json.dumps({"Google Cloud SDK": "592.0.0"}), "config": "noa@acme.dev\n", "auth": "user-token\n",
            "projects": json.dumps([{"projectId": "acme-sandbox"}, {"projectId": "acme-prod"}]),
        }
        return 0, answers.get(args[0], ""), ""

    async def token():
        return "adc-token"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer user-token"
        on = "/projects/acme-prod/" in request.url.path
        return httpx.Response(200, json={"state": "ENABLED" if on else "DISABLED"})

    module = sys.modules[GcpStore.__module__]
    fake_httpx = types.SimpleNamespace(AsyncClient=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(module, "httpx", fake_httpx)
    monkeypatch.setattr(GcpStore, "run", staticmethod(run))
    monkeypatch.setattr(GcpStore, "token", staticmethod(token))
    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
    return calls


async def test_a_linked_project_needs_nothing(gcloud):
    found = await discover("gcp", project_name="my shop", cloud=CloudLinkSpec(provider="gcp", project_id="acme-prod"))
    assert found.needs == "" and found.name == "acme-prod"
    assert found.config == {"project": "acme-prod", "prefix": "my_shop_"}
    assert found.checks[-1].detail == "acme-prod · linked to this project"


async def test_another_clouds_link_is_not_a_gcp_project(gcloud):
    found = await discover("gcp", project_name="shop", cloud=CloudLinkSpec(provider="aws", project_id="123456789012"))
    assert found.needs == "pick" and found.links_cloud == "gcp"


async def test_no_link_lists_projects_secret_manager_on_first(gcloud):
    found = await discover("gcp", project_name="shop")
    assert found.needs == "pick"
    assert [(c.value, c.detail) for c in found.choices] == [("acme-prod", "Secret Manager on"), ("acme-sandbox", "")]
    assert cloud_manager("gcp").name == "gcp" and cloud_manager("azure") is None


async def test_signed_out_asks_for_sign_in(gcloud, monkeypatch):
    async def none():
        return None

    monkeypatch.setattr(GcpStore, "token", staticmethod(none))
    found = await discover("gcp", project_name="shop")
    assert found.needs == "sign_in" and [(c.id, c.state) for c in found.checks][1:] == [("signin", "signed_out"), ("project", "pending")]
