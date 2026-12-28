"""Who may put an event on the backend bus by hand: this machine and the app's own window, never a page's key."""
import httpx

from flow_sdk.server import page_state
from flow_sdk.tags.bus import drain, on_tag

EMIT = "/api/v1/debug/emit_tag"
EVENT = {"tag": "qa.forged", "target": "qa:x"}


async def test_a_page_key_cannot_put_an_event_on_the_backend_bus(app, local_gate, tmp_path, monkeypatch):
    local_gate.parent.mkdir(parents=True)
    local_gate.write_text("t0ken", encoding="utf-8")
    page_state.reset_for_tests()
    monkeypatch.setattr(page_state, "_path", lambda: tmp_path / "page_states.json")  # this test's own key store
    page_key = page_state.mint(page_state.PageState(title="a page the app showed"))
    heard: list = []
    stop = on_tag("qa.forged", heard.append)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as c:
        for allowed in ({"x-cookie-gate": "t0ken"}, {"x-flowpad-state": page_state.app_key()}):
            await c.post(EMIT, json=EVENT, headers=allowed)
        await drain()
        assert len(heard) == 2  # the CLI and the app's Bus view still send one by hand
        refused = await c.post(EMIT, json=EVENT, headers={"x-flowpad-state": page_key})
        await drain()
    stop()

    assert refused.status_code == 403 and len(heard) == 2
