"""The hub login and inbound event contract for context graph credentials."""

import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest

from flow_sdk.cli import app_config
from flow_sdk.cloud_client import ws_client
from flow_sdk.cloud_client.hub_bridge import HubWsBridge


def test_graph_never_becomes_a_person(monkeypatch):
    state = {}
    monkeypatch.setattr(app_config, "_load_config", lambda: state)
    monkeypatch.setattr(app_config, "_save_config", lambda data: state.update(data))
    app_config.set_principal({"id": "same", "type": "context_graph"})
    assert app_config.get_principal()["typeid"] == "context_graph-same"
    assert app_config.get_user() is None
    assert app_config.is_switching_principal({"id": "same"})
    assert app_config.as_principal({"id": "same", "is_identity": True})["type"] == "identity"
    assert app_config.as_principal({"id": "same", "type": "unknown"}) is None
    app_config.clear_user()
    assert app_config.get_principal() is None


async def test_verify_checks_typed_principal(monkeypatch):
    socket = AsyncMock()

    @asynccontextmanager
    async def connect(*args, **kwargs):
        yield socket

    monkeypatch.setattr(ws_client, "connect_hub_websocket", connect)
    monkeypatch.setattr(app_config, "get_principal", lambda: {"id": "same", "type": "context_graph"})
    publish = AsyncMock()
    monkeypatch.setattr(ws_client, "_publish_device_key", publish)
    manager = ws_client.HubWebSocketManager()
    monkeypatch.setattr(manager, "_set_state", AsyncMock())

    def reply(kind):
        return json.dumps(
            {"message_type": "response_msg", "content": {"status": "SUCCESS", "data": {"type": kind, "id": "same"}}}
        )

    socket.recv.side_effect = [reply("user"), reply("context_graph")]
    with pytest.raises(ws_client.HubWebSocketVerificationError):
        await manager.verify_current_user()
    assert (await manager.verify_current_user())["verified"]
    publish.assert_not_called()


@pytest.mark.parametrize("op", ["child_created", "child_updated", "child_deleted"])
async def test_child_event_relay(op, monkeypatch):
    bridge = HubWsBridge()
    dispatch = Mock()
    monkeypatch.setattr(bridge, "_dispatch_event", dispatch)
    monkeypatch.setattr(bridge, "_handle_child_op", AsyncMock())
    frame = {
        "op": op,
        "from_entity": "page-x",
        "to_entity": "context_graph-root",
        "data": None if op == "child_deleted" else {"id": "x"},
    }
    await bridge._on_data_op(frame)
    dispatch.assert_called_once_with(
        op=op, entity_type="page", entity_id="x", parent_type="context_graph", parent_id="root", data={"id": "x"}
    )
    await bridge._on_data_op({**frame, "data": {"id": "foreign"}})
    dispatch.assert_called_once()


def test_missing_graph_login_never_uses_personal_key(monkeypatch):
    from flow_sdk.cli.auth import credentials

    store = {}
    monkeypatch.setattr(
        credentials, "_sod", lambda: Mock(read=store.get, write=store.__setitem__, delete=lambda k: store.pop(k, None))
    )
    graph = {"type": "context_graph", "id": "same"}
    monkeypatch.setattr(app_config, "get_principal", lambda: graph)
    for person in [{}, {"id": "same", "type": "user"}]:
        credentials.save_credentials(credentials.UserHubCredentials(api_key="personal", user=person))
        assert credentials.load_credentials() is None
    credentials.save_credentials(credentials.UserHubCredentials(api_key="graph", user=graph))
    assert credentials.load_credentials().api_key == "graph"
    assert credentials.load_credentials(user_id="same").api_key == "personal"


async def test_ws_uses_headless_override_and_checks_hub(monkeypatch):
    from flow_sdk import instance_settings
    from flow_sdk.cloud_client.client import ApiConfig
    from flow_sdk.cloud_client.client_hooks import resolve_hub_credential

    monkeypatch.setattr(instance_settings, "get_instance_settings", lambda: Mock(cloud_api_key="configured"))
    creds = await ws_client._load_ws_credentials()
    assert creds.api_key == await resolve_hub_credential() == "configured"
    with pytest.raises(ws_client.HubWebSocketAuthError, match="another hub"):
        async with ws_client.connect_hub_websocket(
            ApiConfig(api_base_url="http://127.0.0.1:8/api/v1"), credentials=creds
        ):
            pytest.fail("foreign hub received the credential")
