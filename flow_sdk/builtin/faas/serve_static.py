"""Serving an app folder from the backend: ``core/webapp/serving`` and the scheme the browser is on."""

from __future__ import annotations

from starlette.requests import Request

from flow_sdk.compute.providers.compute_provider import is_e2b_public_host
from flow_sdk.core.webapp.serving import (
    API_ORIGIN_SNIPPET,
    AppNotBuilt,
    content_version,
    inject_api_origin,
    inject_process_id,
    inject_state_key,
    serve_app_bytes,
)


def _browser_scheme(request: Request, api_url_scheme: str | None) -> str:
    """The scheme the BROWSER used to reach us — not the one we speak.

    ``<base>`` is resolved by the browser, so it has to name the origin the
    browser is actually on. Behind any TLS-terminating proxy that is not the
    scheme on our own socket, and getting it wrong is not cosmetic: an https
    page carrying ``<base href="http://…">`` has every relative asset blocked
    as mixed content, and the app renders blank.

    Three sources, most authoritative first:

    1. ``X-Forwarded-Proto`` — the standard announcement, believed when sent.
    2. An E2B public host. Its proxy sends **no** forwarded header at all (the
       request arrives with Host, Via and X-Cloud-Trace-Context and nothing
       else), so the Host is the only surviving evidence — and every url on
       that domain is https by construction (``sandbox_public_url``).
    3. The configured scheme, else our own. The escape hatch for a deployment
       whose proxy this function cannot recognise.

    ``inject_api_origin`` solves the same problem in the browser, where it is
    free (``window.location.origin``). ``<base>`` has to be built server-side,
    which is why it needs this.
    """
    forwarded = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    if forwarded:
        return forwarded
    if is_e2b_public_host(request.headers.get("host") or ""):
        return "https"
    return api_url_scheme or request.url.scheme


__all__ = [
    "API_ORIGIN_SNIPPET",
    "AppNotBuilt",
    "content_version",
    "inject_api_origin",
    "inject_process_id",
    "inject_state_key",
    "serve_app_bytes",
]
