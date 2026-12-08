import time

import httpx
import pytest

from flow_sdk.cli.app_config import clear_user, set_user
from flow_sdk.cli.auth.credentials import UserHubCredentials, load_credentials, save_credentials
from flow_sdk.cli.auth.hub_login import is_logged_in
from flow_sdk.cloud_client import ApiConfig, FlowpadClient
from flow_sdk.cloud_client.client_hooks import HubAuthExpiredError


@pytest.fixture()
def memory_keyring(sod_env):
    """Back-compat name. Phase C moved credentials off keyring into the
    per-instance sod, so the shared ``sod_env`` fixture (tests/conftest.py)
    is the right primitive. Tests reference this fixture for parameter
    injection; the yielded value (the active InstanceSettings) isn't
    inspected directly by any test in this file."""
    clear_user()
    yield sod_env
    clear_user()


@pytest.fixture()
def capture_broadcast(monkeypatch):
    from flow_sdk.server.routes import websocket

    messages = []

    async def broadcast(message: str):
        messages.append(message)

    monkeypatch.setattr(websocket, "broadcast", broadcast)
    return messages


@pytest.mark.asyncio
async def test_request_hook_injects_authorization(memory_keyring, monkeypatch):
    """...read off the event loop: a stalled disk under the login file froze every request (2026-12-03)."""
    import threading

    from flow_sdk.cli.auth import credentials

    threads: list[int] = []
    real = credentials.load_credentials
    monkeypatch.setattr(credentials, "load_credentials", lambda *a, **k: threads.append(threading.get_ident()) or real(*a, **k))
    seen = []

    async def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json={"data": {"id": "u1"}}, request=request)

    save_credentials(UserHubCredentials(api_key="token-1"))
    client = FlowpadClient(
        ApiConfig(api_base_url="https://hub.test/api/v1"),
        transport=httpx.MockTransport(handler),
    )

    async with client:
        user = await client.get_user()

    assert user["id"] == "u1"
    assert seen[0].headers["Authorization"] == "Bearer token-1"
    assert threads[0] != threading.get_ident()  # the request hook's read (the first-answer stamp is once)


@pytest.mark.asyncio
async def test_pre_expired_credentials_short_circuit_without_network(memory_keyring, capture_broadcast):
    async def handler(request: httpx.Request):
        raise AssertionError("network should not be called")

    save_credentials(
        UserHubCredentials(
            api_key="expired-token",
            expires_at=time.time() - 10,
            user={"id": "u1"},
        )
    )
    set_user({"id": "u1"})
    client = FlowpadClient(
        ApiConfig(api_base_url="https://hub.test/api/v1"),
        transport=httpx.MockTransport(handler),
    )

    async with client:
        with pytest.raises(HubAuthExpiredError):
            await client.get_user()

    assert load_credentials() is None
    assert not is_logged_in()
    assert any("auth_expired_msg" in message for message in capture_broadcast)


_CORE = ("status_code", "method", "path", "message")


def _core(report: dict) -> dict:
    """The fields a report always had; the debug context (body, url, caller…) is checked on its own."""
    return {k: report[k] for k in _CORE}


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [401, 402, 424])
async def test_auth_failure_status_keeps_credentials_and_reports_warning(
    monkeypatch,
    memory_keyring,
    capture_broadcast,
    status_code,
):
    """A 401/402/424 alone must NOT log the user out.

    The status can't distinguish "credentials rejected" from "RBAC denial on
    this entity/action" (the hub uses 401 for both). Dropping login state on
    every 401 caused the "logged in then suddenly logged out" symptom after
    an authz-denied call like ``GET /conversation/<id>/members``. Real
    credential loss is signalled via the 2xx auth-failure envelope or via the
    WS auth close code, not by the bare status here.

    The request still surfaces — the error reporter receives method/path/
    status/message so ``createHubRequestFailedWarning`` can render the full
    detail for debugging.
    """
    reports = []

    class Reporter:
        async def report(self, **kwargs):
            reports.append(kwargs)

    import flow_sdk.cloud_client.client_hooks as hooks

    monkeypatch.setattr(hooks, "hub_error_reporter", Reporter())

    async def handler(request: httpx.Request):
        return httpx.Response(
            status_code,
            json={"status": "FAIL", "message": "no valid access for role ['member']"},
            request=request,
        )

    save_credentials(UserHubCredentials(api_key="bad-token", user={"id": "u1"}))
    set_user({"id": "u1"})
    client = FlowpadClient(
        ApiConfig(api_base_url="https://hub.test/api/v1"),
        transport=httpx.MockTransport(handler),
    )

    async with client:
        with pytest.raises(ValueError):
            await client.get_user()

    # Login state preserved — no auth_expired broadcast, credentials intact.
    assert load_credentials().api_key == "bad-token"
    assert is_logged_in()
    assert not any("auth_expired_msg" in message for message in capture_broadcast)
    # Full detail forwarded to the warning surface.
    assert [_core(r) for r in reports] == [
        {
            "status_code": status_code,
            "method": "GET",
            "path": "/api/v1/current-user",
            "message": "no valid access for role ['member']",
        }
    ]


@pytest.mark.asyncio
async def test_current_user_fail_envelope_clears_credentials(memory_keyring, capture_broadcast):
    async def handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={"status": "FAIL", "message": "400: User not found", "data": False},
            request=request,
        )

    save_credentials(UserHubCredentials(api_key="bad-token", user={"id": "u1"}))
    set_user({"id": "u1"})
    client = FlowpadClient(
        ApiConfig(api_base_url="https://hub.test/api/v1"),
        transport=httpx.MockTransport(handler),
    )

    async with client:
        with pytest.raises(ValueError):
            await client.get_user()

    assert load_credentials() is None
    assert not is_logged_in()
    assert any("auth_expired_msg" in message for message in capture_broadcast)


@pytest.mark.asyncio
async def test_500_reports_error_without_clearing_credentials(monkeypatch, memory_keyring):
    reports = []

    class Reporter:
        async def report(self, **kwargs):
            reports.append(kwargs)

    import flow_sdk.cloud_client.client_hooks as hooks

    monkeypatch.setattr(hooks, "hub_error_reporter", Reporter())

    async def handler(request: httpx.Request):
        return httpx.Response(500, json={"message": "server broke"}, request=request)

    save_credentials(UserHubCredentials(api_key="token-1", user={"id": "u1"}))
    set_user({"id": "u1"})
    client = FlowpadClient(
        ApiConfig(api_base_url="https://hub.test/api/v1"),
        transport=httpx.MockTransport(handler),
    )

    async with client:
        with pytest.raises(ValueError):
            await client.get("/broken")

    assert load_credentials().api_key == "token-1"
    assert is_logged_in()
    assert [_core(r) for r in reports] == [
        {
            "status_code": 500,
            "method": "GET",
            "path": "/api/v1/broken",
            "message": "server broke",
        }
    ]


@pytest.mark.asyncio
async def test_non_auth_status_does_not_clear_credentials(monkeypatch, memory_keyring):
    class Reporter:
        async def report(self, **kwargs):
            pass

    import flow_sdk.cloud_client.client_hooks as hooks

    monkeypatch.setattr(hooks, "hub_error_reporter", Reporter())

    async def handler(request: httpx.Request):
        return httpx.Response(403, json={"detail": "not auth expiry"}, request=request)

    save_credentials(UserHubCredentials(api_key="token-1", user={"id": "u1"}))
    set_user({"id": "u1"})
    client = FlowpadClient(
        ApiConfig(api_base_url="https://hub.test/api/v1"),
        transport=httpx.MockTransport(handler),
    )

    async with client:
        with pytest.raises(ValueError):
            await client.get("/maybe-auth")

    assert load_credentials().api_key == "token-1"
    assert is_logged_in()


@pytest.mark.asyncio
async def test_an_anonymous_request_sends_no_login_and_a_lapsed_one_does_not_stop_it(memory_keyring, capture_broadcast):
    """The id is the credential (a diagnosis request's ``brief``): this box's login is not attached,
    an EXPIRED one does not short-circuit the call, and the hub's answer signs no one out."""
    from flow_sdk.cloud_client.client_hooks import ANONYMOUS_EXTENSION

    seen = []

    async def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(401, json={"status": "FAIL", "data": {"error_code": "unauthenticated"}}, request=request)

    save_credentials(UserHubCredentials(api_key="expired-token", expires_at=time.time() - 10, user={"id": "u1"}))
    set_user({"id": "u1"})
    client = FlowpadClient(ApiConfig(api_base_url="https://hub.test/api/v1"), transport=httpx.MockTransport(handler))

    async with client:
        resp = await client.request("GET", "/graph/diagnosis_request/x/brief", extensions={ANONYMOUS_EXTENSION: True})

    assert resp.status_code == 401
    assert "Authorization" not in seen[0].headers
    assert load_credentials() is not None and is_logged_in(), "an answer to no credential says nothing about ours"


@pytest.mark.asyncio
async def test_a_hub_answer_clears_the_error_of_the_same_request_only(monkeypatch, memory_keyring):
    """A request that failed and then got an answer clears its error; others keep theirs."""
    import flow_sdk.cloud_client.client_hooks as hooks
    from flow_sdk.cloud_client.error_reporter import _HubErrorReporter

    messages = []

    async def broadcast(message):
        messages.append(message)

    from flow_sdk.cloud_client.network_error_rules import NetworkErrorRule

    show_all = (NetworkErrorRule(show="always", action="Report it", reason="test"),)
    monkeypatch.setattr(hooks, "hub_error_reporter", _HubErrorReporter(broadcast_func=broadcast, rules=show_all))
    answers = {"/api/v1/flaky": [502, 200], "/api/v1/down": [502, 502], "/api/v1/fine": [200]}

    async def handler(request: httpx.Request):
        return httpx.Response(answers[request.url.path].pop(0), json={"data": {}}, request=request)

    save_credentials(UserHubCredentials(api_key="token-1", user={"id": "u1"}))
    set_user({"id": "u1"})
    client = FlowpadClient(ApiConfig(api_base_url="https://hub.test/api/v1"), transport=httpx.MockTransport(handler))

    async with client:
        for path in ("/flaky", "/down", "/flaky", "/down", "/fine"):
            try:
                await client.get(path)
            except ValueError:
                pass

    recovered = [m.path for m in messages if m.message_type == "hub_client_recovered_msg"]
    assert recovered == ["/api/v1/flaky"], "only the request the hub went on to answer is cleared"


@pytest.mark.asyncio
async def test_a_forwarded_small_json_error_reports_the_hubs_answer_and_still_relays_it(monkeypatch):
    from flow_sdk.cloud_client import client_hooks as hooks
    from flow_sdk.cloud_client.caller import as_caller
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    reports = []

    class Reporter:
        async def report(self, **kwargs):
            reports.append(kwargs)

        async def recovered(self, **kwargs):
            pass

    monkeypatch.setattr(hooks, "hub_error_reporter", Reporter())
    body = {"status": "FAIL", "message": "filter.status: not a valid value", "data": {"error_code": "validation"}}

    async def handler(request: httpx.Request):
        return httpx.Response(422, json=body, headers={"x-request-id": "req-1"}, request=request)

    # Secrets in the query never reach the report.

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), event_hooks={"response": [hooks._on_response]}
    ) as c:
        req = c.build_request(
            "GET",
            "https://hub.test/api/v1/graph/issue?filter=open&api_key=s3cr3tvalue",
            extensions={hooks.PASSTHROUGH_EXTENSION: True},
        )
        with as_caller("help desk"):
            resp = await c.send(req, stream=True)
        relayed = HubProxy.relay(resp)

    [r] = reports
    assert r["message"] == "filter.status: not a valid value"
    d = r["detail"]
    assert (d["response"]["errorCode"], d["response"]["requestId"], d["request"]["caller"]) == (
        "validation",
        "req-1",
        "help desk",
    )
    assert d["request"]["url"] == "https://hub.test/api/v1/graph/issue?filter=open&api_key=[redacted]"
    assert r["path"] == "/api/v1/graph/issue?filter=open&api_key=[redacted]"
    assert b"not a valid value" in relayed.body, "the caller still gets the hub's full answer"


@pytest.mark.asyncio
async def test_a_401_to_a_call_that_carried_no_login_keeps_ours(memory_keyring, capture_broadcast):
    """A call that reached the hub bare (``unwatch`` / ``mailbox`` of a deleted agent, 2026-11-02) got
    ``unauthenticated`` back, and the box wiped a login that never went out with it."""
    from flow_sdk.cloud_client.client_hooks import _on_response

    save_credentials(UserHubCredentials(api_key="live-token", expires_at=time.time() + 3600, user={"id": "u1"}))
    set_user({"id": "u1"})
    bare = httpx.Request("POST", "https://hub.test/api/v1/graph/agent/a1/unwatch")
    await _on_response(httpx.Response(401, json={"status": "FAIL", "data": {"error_code": "unauthenticated"}}, request=bare))
    assert load_credentials().api_key == "live-token" and is_logged_in()

    sent = httpx.Request("GET", "https://hub.test/api/v1/me", headers={"Authorization": "Bearer live-token"})
    await _on_response(httpx.Response(401, json={"status": "FAIL", "data": {"error_code": "unauthenticated"}}, request=sent))
    assert load_credentials() is None, "the login that went out and was refused is dead"


@pytest.mark.asyncio
async def test_a_sign_in_is_not_sent_to_another_hub_and_that_hubs_refusal_keeps_it(memory_keyring, capture_broadcast):
    """A process pointed at a different hub (a stray FLOWPAD_HUB_URL) used to send this sign-in
    there; that hub answered ``unauthenticated`` and the sign-in was wiped."""
    seen = []

    async def handler(request: httpx.Request):
        seen.append(request)
        if request.url.host == "other.test":
            return httpx.Response(401, request=request, json={
                "status": "FAIL", "message": "Forbidden access", "data": {"error_code": "unauthenticated"}})
        return httpx.Response(200, json={"data": {"id": "u1"}}, request=request)

    signed_in = UserHubCredentials(api_key="token-1", user={"id": "u1"}, hub="https://hub.test/api/v1")
    save_credentials(signed_in)
    set_user({"id": "u1"})

    async with FlowpadClient(ApiConfig(api_base_url="https://other.test/api/v1"), transport=httpx.MockTransport(handler)) as other:
        with pytest.raises(Exception):  # noqa: B017, PT011 — the refusal itself is not the subject
            await other.get_user()
    assert "Authorization" not in seen[0].headers
    assert load_credentials() == signed_in and is_logged_in()

    async with FlowpadClient(ApiConfig(api_base_url="https://hub.test/api/v1"), transport=httpx.MockTransport(handler)) as own:
        await own.get_user()
    assert seen[-1].headers["Authorization"] == "Bearer token-1"


@pytest.mark.asyncio
async def test_a_sign_in_stored_without_its_hub_learns_it_from_the_hub_that_accepts_it(memory_keyring, monkeypatch):
    """A sign-in stored before the hub was recorded stayed sendable anywhere. The first hub that
    accepts it is the one that issued it: from then on it goes nowhere else."""
    from flow_sdk.cloud_client import client_hooks as hooks

    monkeypatch.setattr(hooks, "_issuing_hub_checked", False)
    seen = []

    async def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json={"data": {"id": "u1"}}, request=request)

    old = UserHubCredentials(api_key="token-1", refresh_token="r-1", expires_at=time.time() + 3600, user={"id": "u1"})
    save_credentials(old)
    set_user({"id": "u1"})

    async with FlowpadClient(ApiConfig(api_base_url="https://hub.test/api/v1"), transport=httpx.MockTransport(handler)) as own:
        await own.get_user()
    assert load_credentials() == old.model_copy(update={"hub": "https://hub.test"})

    async with FlowpadClient(ApiConfig(api_base_url="https://other.test/api/v1"), transport=httpx.MockTransport(handler)) as other:
        await other.get_user()
    assert "Authorization" not in seen[-1].headers

