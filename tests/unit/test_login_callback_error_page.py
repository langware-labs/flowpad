"""``/auth/login_callback`` shows why a sign-in failed as text, never as markup.

RCA (pentest 1228-AUTHN-5): the error page pasted the exception's text into its HTML, and the HTTP
client quotes a key it refuses to send (``Illegal header value b'Bearer <key>\\n'``), so a link whose
key ended in a newline put its own markup on Flowpad's origin.

The real route, the real key check and the real HTTP client. Replaced: the hub, by a loopback socket
that only accepts the connection (the client refuses the header before it sends anything).
"""

from __future__ import annotations

import html
import socket

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import flow_sdk.cloud_client.client as hub_client
from flow_sdk.server.routes import auth as auth_route

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

MARKUP = "<img src=x onerror=alert(1)>"


@pytest.fixture
def hub_that_only_listens(monkeypatch):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        monkeypatch.setattr(
            hub_client.default_service_config, "flowpad_hub_url", f"http://127.0.0.1:{listener.getsockname()[1]}"
        )
        yield


def test_a_key_the_client_refuses_is_shown_as_text(hub_that_only_listens):
    app = FastAPI()
    app.include_router(auth_route.router)

    page = TestClient(app).get("/auth/login_callback", params={"flowpad-api-key": MARKUP + "\n"})

    assert page.status_code == 400
    assert "Illegal header value" in page.text  # the client's own refusal, which quotes the key
    assert MARKUP not in page.text
    assert html.escape(MARKUP) in page.text
