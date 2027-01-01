"""``/auth/login_callback`` signs a signed-out machine in only for a sign-in the machine started,
or for the hub's hop into a box.

RCA: the route asked for the gate secret only when a DIFFERENT account was signed in. A signed-out
machine has none, so any valid hub key was taken as its user's consent: a link carrying someone
else's key signed the machine in to their account.

The real route on a bare app, with a real gate token on disk. Replaced: the hub's key check (no hub
here) and ``_finalize_login`` (a spy).
"""

from __future__ import annotations

import secrets
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qsl, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from flow_sdk.cli.auth import login_ticket
from flow_sdk.cli.auth.cloud_urls import desktop_login_callback_url
from flow_sdk.server.middleware.cookie_gate_middleware import HEADER_NAME
from flow_sdk.server.routes import auth as auth_route

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(auth_route.router)
    return TestClient(app)


@pytest.fixture
def gate_token(local_gate):
    """A local install: the instance's own gate token is on disk."""
    token = secrets.token_urlsafe(32)
    local_gate.parent.mkdir(parents=True, exist_ok=True)
    local_gate.write_text(token, encoding="utf-8")
    return token


@pytest.fixture
def finalize(gate_token):
    """Nobody is signed in; the hub says the presented key is valid and belongs to someone."""
    with (
        patch.object(auth_route, "is_secrets_enabled", return_value=True),
        patch("flow_sdk.cli.app_config.get_principal", return_value=None),
        patch("flow_sdk.cli.auth.hub_login.validate_api_key_async", new=AsyncMock(return_value={"id": "someone"})),
        patch("flow_sdk.cli.auth.cloud_login._finalize_login", new=AsyncMock()) as spy,
    ):
        yield spy


@pytest.fixture
def runtime_undone():
    """The assignment is a line in the test instance's config, which every later test reads."""
    from flow_sdk.cli import app_config
    from flow_sdk.instance_settings import runtime

    yield
    app_config.set_config("runtime_kind", None)
    runtime.reset_cache()


def _callback(client, headers=None, **params):
    return client.get(
        "/auth/login_callback", params={"flowpad-api-key": "k", **params}, headers=headers or {}, follow_redirects=False
    )


@pytest.mark.parametrize(
    ("params", "lands_on"),
    [
        ({}, "/"),
        ({"oauth_request_id": "never-issued-here"}, "/"),
        ({"next": "/dock/home"}, "/dock/home"),  # "Open in Flowpad": the page opens, the sign-in does not happen
        ({"login_ticket": "1.forged"}, "/"),
    ],
)
def test_a_link_does_not_sign_a_signed_out_machine_in(client, finalize, params, lands_on):
    response = _callback(client, **params)

    finalize.assert_not_awaited()
    assert (response.status_code, response.headers["location"]) == (302, lands_on)


def test_a_ticket_that_ran_out_does_not_sign_in(client, finalize):
    response = _callback(client, login_ticket=login_ticket.mint(-1))

    finalize.assert_not_awaited()
    assert response.status_code == 302


def test_a_sign_in_this_machine_started_completes(client, finalize):
    """The hub sends the browser back to the callback URL the machine built, query kept, key added."""
    own = dict(parse_qsl(urlsplit(desktop_login_callback_url()).query))
    assert login_ticket.QUERY_NAME in own, "control: the machine's callback URL carries its ticket"

    response = _callback(client, **own)

    assert response.status_code == 200
    finalize.assert_awaited_once()


def test_the_hubs_hop_into_a_box_signs_in(client, finalize, gate_token):
    """The hub arms a box's gate, then calls here over the box's loopback with that secret as the
    machine header and `next=/` (`flow auth configure-box`, and the hub's stepwise curl)."""
    response = _callback(client, headers={HEADER_NAME: gate_token}, next="/")

    assert (response.status_code, response.headers["location"]) == (302, "/")
    finalize.assert_awaited_once()


def test_a_wrong_gate_secret_is_refused_as_a_failure(client, finalize):
    """Not a redirect: the hub reads 302 as "signed in"."""
    response = _callback(client, headers={HEADER_NAME: "not-the-secret"}, next="/")

    assert response.status_code == 403
    finalize.assert_not_awaited()


def test_a_sign_in_without_the_gate_secret_does_not_set_the_runtime(client, finalize):
    """A machine with a runtime asks pages for no state key, so only the hub sets it."""
    from flow_sdk.core.webapp import page_key
    from flow_sdk.instance_settings.runtime import get_assigned_runtime

    own = dict(parse_qsl(urlsplit(desktop_login_callback_url()).query))

    response = _callback(client, runtime="agent", **own)

    assert response.status_code == 403
    assert get_assigned_runtime() is None
    assert page_key.enforced()


def test_the_hubs_hop_sets_the_runtime(client, finalize, gate_token, runtime_undone):
    from flow_sdk.instance_settings.runtime import get_assigned_runtime

    _callback(client, headers={HEADER_NAME: gate_token}, next="/", runtime="agent")

    assert get_assigned_runtime() == "agent"
