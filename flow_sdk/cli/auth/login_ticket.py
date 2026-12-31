"""The proof that a hub sign-in was started on THIS machine.

``/auth/login_callback`` signs the machine in with the hub key it is handed. On a signed-out
machine a valid key alone must not be enough: a link carrying someone else's key would sign the
machine in to their account. So the callback URL this machine builds carries a ticket -- an expiry
signed with the instance's gate token -- and the hub returns the browser to that URL as it was.

Nothing is stored: the process that opens the browser (``flow auth login``) and the backend that
answers the callback are often two, and both read the same token file.
"""

from __future__ import annotations

import hashlib
import hmac
import time

from flow_sdk.instance_settings import cookie_gate, get_instance_settings

QUERY_NAME = "login_ticket"


def mint(ttl_seconds: float | None = None) -> str | None:
    """A ticket good for ``ttl_seconds`` (as long as a sign-in may take, by default), or ``None``
    on an instance with no gate token."""
    if ttl_seconds is None:
        ttl_seconds = get_instance_settings().cloud_login_timeout_seconds
    header = cookie_gate.get_header()
    return _signed(header.value, int(time.time() + ttl_seconds)) if header else None


def is_valid(ticket: str | None) -> bool:
    """Whether ``ticket`` was minted with this instance's token and has not run out."""
    expires = (ticket or "").partition(".")[0]
    token = cookie_gate.get_cookie_gate()
    if not token or not expires.isdigit() or int(expires) < time.time():
        return False
    return hmac.compare_digest(ticket.encode(), _signed(token, int(expires)).encode())


def _signed(token: str, expires: int) -> str:
    signature = hmac.new(token.encode(), f"flowpad.login-ticket.{expires}".encode(), hashlib.sha256).hexdigest()
    return f"{expires}.{signature}"
