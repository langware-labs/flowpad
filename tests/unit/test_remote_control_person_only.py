"""Letting a key or a device in to Remote control is answered only by Flowpad's own window."""
import httpx
import pytest

from flow_sdk.instance_settings import cookie_gate
from flow_sdk.server import page_state


@pytest.mark.parametrize(("route", "field"), [("allow", "credential_id"), ("device-approve", "device_id")])
async def test_only_flowpads_own_window_lets_a_key_or_a_device_in(app, local_gate, route, field):
    machine = dict([cookie_gate.get_header()])
    url = f"/api/v1/remote-control/{route}"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as c:
        page = (await c.post("/api/v1/page-state", json={"title": "a page"}, headers=machine)).json()["data"]["key"]
        own = await c.post(url, json={}, headers={page_state.HEADER: page_state.app_key()})
        assert f"{field} is required" in own.text  # the app's window reaches the route
        assert (await c.post(url, json={}, headers={page_state.HEADER: page})).status_code == 403
        assert (await c.post(url, json={}, headers=machine)).status_code == 403
