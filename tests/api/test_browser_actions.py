"""A browser made, renamed and deleted over HTTP, and each change told to a connected window."""

import uuid

import pytest

pytestmark = pytest.mark.usefixtures("reset_db_for_testclient")


async def test_every_change_reaches_a_connected_window(monkeypatch):
    from starlette.testclient import TestClient

    from flow_sdk.server.app import app

    monkeypatch.setattr("flow_sdk.core.browser_profiles.app_binary", lambda app, os_name=None: f"/bin/{app}")
    with TestClient(app) as client:
        client.get("/api/v1/graph/bootstrap")
        projects = client.get("/api/v1/graph/project").json()["data"]
        project = (projects if isinstance(projects, list) else projects["items"])[0]["id"]

        with client.websocket_connect(f"/api/v1/connect/ws/{uuid.uuid4()}") as window:

            def told_by(action: str, **body) -> dict:
                answer = client.post(f"/api/v1/graph/project/{project}/{action}", json=body)
                assert answer.status_code == 200, answer.text
                while (frame := window.receive_json()).get("event", {}).get("tag") != "browsers.changed":
                    pass
                assert frame["message_type"] == "tag_msg" and not frame["event"]["data"], "read the list again: nothing else is sent"
                return answer.json()["data"]

            def names() -> dict[str, str]:
                rows = client.get(f"/api/v1/graph/project/{project}/browser-status").json()["data"]["browsers"]
                return {row["id"]: row["name"] for row in rows}

            made = told_by("browser-create", name="Burner")["browser"]
            assert names()[made["id"]] == made["name"] == "Burner"
            told_by("browser-name", browser=made["id"], name="Test phone")
            assert names()[made["id"]] == "Test phone"
            assert told_by("browser-delete", browser=made["id"]) == {"browser": made["id"]}
            assert made["id"] not in names()

        for action, body, why in (("browser-create", {"name": ""}, "needs a name"), ("browser-delete", {"browser": made["id"]}, "not one of")):
            refused = client.post(f"/api/v1/graph/project/{project}/{action}", json=body)
            assert refused.status_code == 400 and why in refused.text
