"""``decision`` on ``compute_node/@local``: the desk's way to the hub's decision API.

The hub is doubled at ``flow_sdk.decision``'s two seams; what is under test is the box
contract -- the envelope, the ``DecisionResult`` shape, and a failure that carries its
closed reason so the UI can fall back without reading a sentence.
"""

from __future__ import annotations

import pytest

from flow_sdk.external_apis.decision import DecisionError
from flow_sdk.fs_store.indexer.roots import system_project_id
from flow_sdk.schema.data_spec.api_endpoint_spec import APIEndpointOffer
from flow_sdk.schema.data_spec.decision_spec import ChoiceAnswer, DecisionResult

PATH = "/api/v1/graph/compute_node/@local/decision"
DECIDE = "/api/v1/graph/compute_node/@local/navigation-decision"
SPEC = {
    "state": {"utterance": "open data sources"},
    "questions": {"target": {"type": "choice", "instructions": "?", "options": {"a": "A", "agentic": "else"}}},
}
OFFER = APIEndpointOffer(
    id="72575461-9352-4cdb-b2e7-a53be3e3d6e3", name="Jev", kinds=["decision"], host="api.typesafe.ai"
)


@pytest.fixture
def hub(monkeypatch):
    import flow_sdk.decision as decision

    calls: list = []
    state = {"error": None}

    async def _decide(spec, *, endpoint=None):
        calls.append((spec, endpoint))
        if state["error"]:
            raise state["error"]
        return DecisionResult(
            answers={"target": ChoiceAnswer(choice="a", confidence=0.97)}, model="jev-1.13.0", endpoint=OFFER.typeid
        )

    async def _endpoints(**kwargs):
        return [OFFER]

    monkeypatch.setattr(decision, "decide", _decide)
    monkeypatch.setattr(decision, "decision_endpoints", _endpoints)
    return calls, state


@pytest.mark.asyncio
async def test_get_lists_the_decision_apis(bootstrapped_client, hub):
    body = (await bootstrapped_client.get(f"{PATH}/endpoints")).json()
    assert body["status"] == "SUCCESS"
    assert body["data"] == [
        {"id": OFFER.id, "name": "Jev", "kinds": ["decision"], "enabled": True, "host": "api.typesafe.ai", "serves": {}}
    ]


@pytest.mark.asyncio
async def test_post_takes_one_decision(bootstrapped_client, hub):
    calls, _ = hub
    body = (await bootstrapped_client.post(PATH, json={"spec": SPEC})).json()
    assert body["status"] == "SUCCESS", body
    assert body["data"]["answers"]["target"] == {
        "type": "choice",
        "choice": "a",
        "confidence": 0.97,
        "probabilities": {},
    }
    assert body["data"]["endpoint"] == OFFER.typeid
    assert calls == [(SPEC, None)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reason", "status"), [("no_endpoint", 404), ("rate_limited", 429), ("unavailable", 503), ("auth", 403)]
)
async def test_a_failure_carries_its_closed_reason(bootstrapped_client, hub, reason, status):
    """Never 401 (the desk client alerts) and never 502 (it retries, reading a waking sandbox)."""
    _, state = hub
    state["error"] = DecisionError(reason, "a sentence for a person")
    r = await bootstrapped_client.post(PATH, json={"spec": SPEC})
    body = r.json()
    assert body["status"] == "FAIL"
    assert body["data"] == {"reason": reason}
    assert (body.get("status_code") or r.status_code) == status


@pytest.mark.asyncio
async def test_navigation_decision_reads_where_the_active_tab_is(bootstrapped_client, monkeypatch):
    """The magic line sends only what was typed; the route reads the tab's own browser context as
    ``navigation.here`` -- its address, and the entity open there."""
    import flow_sdk.decision as decision
    from flow_sdk.server.routes import websocket

    specs: list = []

    async def _decide(spec, *, endpoint=None):
        specs.append(spec)
        return DecisionResult(answers={"target": ChoiceAnswer(choice="agentic", confidence=0.99)})

    async def _endpoints(**kwargs):
        return [OFFER]

    monkeypatch.setattr(decision, "decide", _decide)
    monkeypatch.setattr(decision, "decision_endpoints", _endpoints)
    asset = "markdown-0d5e6f7a-8b9c-4d4e-8f5a-6b7c8d9e0f1a"
    url = f"/dock/assets/{asset}?viewMode=edit"
    monkeypatch.setattr(
        websocket,
        "_active_connections",
        {
            "tab-1": websocket.ConnectionInfo(
                ws=object(), is_tab=True, browser_context={"CurrentUrl": url, "CurrentActiveEntityTypeId": asset}
            )
        },
    )
    body = (await bootstrapped_client.post(DECIDE, json={"utterance": "summarize this doc"})).json()
    assert (body["data"]["decision"]["route"], body["data"]["prompt"]) == ("agentic", "summarize this doc")
    assert specs[0].state["page"] == url and specs[0].state["context"]["entity"]["typeid"] == asset
    assert f"entity:{asset}" in specs[0].questions["target"].options, "what is open is offered as 'this'"


@pytest.mark.asyncio
async def test_navigation_decision_answers_then_logs_into_smart_navigation_log(
    bootstrapped_client, monkeypatch, tmp_path
):
    """With SmartNavigationLog on, the real action answers a dock and the decision lands as a row of
    the instance's SmartNavigationLog dataset in Flowpad's temp folder -- indexed, so the UI lists it, and found again (one
    dataset) on the next decision."""
    from pathlib import Path

    from flow_sdk import config
    from flow_sdk.core import navigation_log
    from flow_sdk.preferences import PREF_SMART_NAVIGATION_LOG, write_instance_pref

    monkeypatch.setattr(config, "FLOWPAD_TEMP_DIR", str(tmp_path))
    import flow_sdk.decision as decision

    async def _endpoints(**kwargs):
        return [OFFER]

    monkeypatch.setattr(decision, "decision_endpoints", _endpoints)
    write_instance_pref(PREF_SMART_NAVIGATION_LOG, True)
    try:
        here = {"view": "home", "address": "/dock/home"}
        for utterance in ("open data sources", "take me to preferences"):
            body = (await bootstrapped_client.post(DECIDE, json={"utterance": utterance, "here": here})).json()
            assert body["data"]["address"] in ("/dock/data-sources", "/dock/preferences")
            assert body["data"]["dock"]["viewType"] in ("data-sources", "preferences")
        await navigation_log.drain()
        listed = (await bootstrapped_client.get('/api/v1/graph/dataset?filter={"name":"SmartNavigationLog"}')).json()
        # This instance's log, by where it lives: an earlier test's log (its own temp) is indexed too.
        here = navigation_log.folder().resolve()
        [row] = [r for r in listed["data"] if Path(r["asset_ref"]).resolve() == here]
        assert (row["title"], row["num_rows"]) == ("SmartNavigationLog", 2)
        # Flowpad's own log, not the user's work: system scope under the system project, so it is not
        # listed in every user project.
        assert row["scope"] == "system"
        assert row.get("project_id") == await system_project_id()
    finally:
        write_instance_pref(PREF_SMART_NAVIGATION_LOG, False)


@pytest.mark.asyncio
async def test_the_classifier_opens_its_own_log_in_its_editor(bootstrapped_client, monkeypatch, tmp_path):
    """'open smart navigation log' answers the SmartNavigationLog open in its dataset editor; with no
    log yet, Preferences > Advanced, where the switch is."""
    import flow_sdk.decision as decision
    from flow_sdk import config
    from flow_sdk.core import navigation_log
    from flow_sdk.preferences import PREF_SMART_NAVIGATION_LOG, write_instance_pref

    from tests.api.test_dataset_editors import _app, _index

    monkeypatch.setattr(config, "FLOWPAD_TEMP_DIR", str(tmp_path / "temp"))
    # The generic dataset editor the app ships (`edits: ["dataset"]`), indexed like the real one.
    _app(tmp_path / "apps" / "agentic-assets" / "webapp" / "dataset-editor", edits=["dataset"])
    await _index(tmp_path / "apps")

    async def _endpoints(**kwargs):
        return [OFFER]

    monkeypatch.setattr(decision, "decision_endpoints", _endpoints)
    ask = {"utterance": "open smart navigation log", "here": {"view": "home"}}
    before = (await bootstrapped_client.post(DECIDE, json=ask)).json()["data"]
    assert (before["decision"]["route"], before["address"]) == ("quick", "/dock/preferences/advanced")

    write_instance_pref(PREF_SMART_NAVIGATION_LOG, True)
    try:
        await bootstrapped_client.post(DECIDE, json={"utterance": "open data sources", "here": {"view": "home"}})
        await navigation_log.drain()
        from pathlib import Path

        rows = (await bootstrapped_client.get('/api/v1/graph/dataset?filter={"name":"SmartNavigationLog"}')).json()["data"]
        [log] = [r for r in rows if Path(r["asset_ref"]).resolve() == navigation_log.folder().resolve()]
        after = (await bootstrapped_client.post(DECIDE, json=ask)).json()["data"]
        assert after["address"].startswith("/dock/app/micro_app-")
        assert after["address"].endswith(f"?subject=dataset-{log['id']}")
        assert after["dock"]["viewType"] == "app"
    finally:
        write_instance_pref(PREF_SMART_NAVIGATION_LOG, False)


@pytest.mark.asyncio
async def test_navigation_decision_reads_the_tab_that_typed_not_the_active_one(bootstrapped_client, monkeypatch):
    """Two windows open: the one in front shows the eval browser, the sentence was typed in the other
    (a transcript). The request names its tab, so the decision -- and the log -- read that tab."""
    import flow_sdk.decision as decision
    from flow_sdk.server.routes import websocket

    specs: list = []

    async def _decide(spec, *, endpoint=None):
        specs.append(spec)
        return DecisionResult(answers={"target": ChoiceAnswer(choice="agentic", confidence=0.99)})

    async def _endpoints(**kwargs):
        return [OFFER]

    monkeypatch.setattr(decision, "decide", _decide)
    monkeypatch.setattr(decision, "decision_endpoints", _endpoints)
    front = websocket.ConnectionInfo(ws=object(), is_tab=True, visible=True, focused=True, browser_context={"CurrentUrl": "/dock/desktop"})
    typed = websocket.ConnectionInfo(ws=object(), is_tab=True, visible=True, focused=False, browser_context={"CurrentUrl": "/dock/automations"})
    monkeypatch.setattr(websocket, "_active_connections", {"front": front, "typed": typed})
    await bootstrapped_client.post(DECIDE, json={"utterance": "show me its log"}, headers={"X-Flow-Connection-Id": "typed"})
    await bootstrapped_client.post(DECIDE, json={"utterance": "show me its log"})
    assert [s.state["page"] for s in specs] == ["/dock/automations", "/dock/desktop"], "named tab first; the guess only without one"


@pytest.mark.asyncio
@pytest.mark.parametrize("here", [{"view": 7}, {"garbage": 1}])
async def test_a_malformed_here_is_ignored_not_a_server_error(bootstrapped_client, monkeypatch, here):
    """The endpoint never fails: a ``here`` that is not a ``navigation.here`` is no ``here`` at all --
    the decision reads the tab instead (a stress run got HTTP 500)."""
    import flow_sdk.decision as decision

    async def _endpoints(**kwargs):
        return [OFFER]

    monkeypatch.setattr(decision, "decision_endpoints", _endpoints)
    r = await bootstrapped_client.post(DECIDE, json={"utterance": "open data sources", "here": here})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["address"] == "/dock/data-sources"


@pytest.mark.asyncio
async def test_logging_a_decision_never_rereads_the_log(bootstrapped_client, monkeypatch, tmp_path):
    """Each logged decision used to re-read EVERY row twice (``Dataset.at`` + a full re-index): a
    stress run's log fell ~10 minutes behind at 1,100 rows. A row now costs the row, and the indexed
    count still follows."""
    from pathlib import Path

    import flow_sdk.decision as decision
    from flow_sdk import config
    from flow_sdk.builtin.dataset import Dataset
    from flow_sdk.core import navigation_log
    from flow_sdk.core.navigation_decision import call
    from flow_sdk.preferences import PREF_SMART_NAVIGATION_LOG, write_instance_pref
    from flow_sdk.schema.data_spec.layout import FolderLayout

    monkeypatch.setattr(config, "FLOWPAD_TEMP_DIR", str(tmp_path / "temp"))

    async def _endpoints(**kwargs):
        return [OFFER]

    monkeypatch.setattr(decision, "decision_endpoints", _endpoints)
    write_instance_pref(PREF_SMART_NAVIGATION_LOG, True)
    try:
        request = {"utterance": "open data sources", "here": {"view": "home"}}
        for _ in range(3):
            await call(request)
            await navigation_log.drain()
        reads = []
        real = FolderLayout.read
        monkeypatch.setattr(FolderLayout, "read", lambda self, *a, **k: reads.append(1) or real(self, *a, **k))
        await call(request)
        await navigation_log.drain()
        assert reads == [], "appending one row read the whole log"
        here = navigation_log.folder().resolve()
        [row] = [r for r in await Dataset.get_all({"name": navigation_log.TITLE}) if Path(r.asset_ref).resolve() == here]
        assert row.num_rows == 4
    finally:
        write_instance_pref(PREF_SMART_NAVIGATION_LOG, False)
