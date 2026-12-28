"""The browser setup action opens a page with a key of its own, so only a caller that may mint one gets it."""
import httpx

from flow_sdk import browsers
from flow_sdk.builtin.project import Project
from flow_sdk.schema.data_spec.page_state_spec import PageState
from flow_sdk.server import page_state

BROWSER = "chrome:agent-setup"


async def test_only_a_caller_that_may_open_a_page_gets_the_browser_setup_page(app, local_gate, tmp_path, monkeypatch):
    store = tmp_path / "page_states.json"
    monkeypatch.setattr(page_state, "_path", lambda: store)
    monkeypatch.setattr(browsers, "open_browser", lambda *a, **k: None)  # never a real window
    project = Project(name="browser-setup", fs_storage_mount_path=str(tmp_path))
    await project.save()
    let_in = page_state.mint(PageState(grant="approved", title="http://localhost:5099"))  # what Allow gives a page
    url, body = f"/api/v1/graph/project/{project.id}/browser-open", {"browser": BROWSER, "setup": True}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as c:
        refused = await c.post(url, json=body, headers={page_state.HEADER: let_in})
        assert refused.status_code == 403, "a page the user let in was handed a setup page"
        assert BROWSER not in store.read_text(), "the page got a key that Remove access would never take back"
        own_window = await c.post(url, json=body, headers={page_state.HEADER: page_state.app_key()})
    assert page_state.QUERY + "=" in own_window.json()["data"]["url"], "Flowpad's own window still gets the setup page"
