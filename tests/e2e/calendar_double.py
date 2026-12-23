"""A stand-in Google Calendar as ONE process a running backend can talk to: the driver's own ``Double``
(``google_calendar/tests/matrix.py``), with a control API a browser test drives it by::

    FLOW_INSTANCE=cal-1 FLOWPAD_HUB_URL=http://localhost:8093 uv run python tests/e2e/calendar_double.py

    GET  /config       {base_url}: what a source pointing at it is configured with
    POST /calendars    {<id>: {name, events}} → replaces every calendar ("me" is the main one)
    POST /fail         {status, message} | {} → every request fails so, until {}
    POST /connect      {token?} → plants the machine's Google *calendar* sign-in (its own scope group)
    POST /disconnect   removes it
    GET  /requests     → [[method, path]] the backend made, so a test can say nothing was written
    POST /shutdown

It prints ``{"control": "http://127.0.0.1:<port>"}`` once it is up.
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from flow_sdk.ingest.driver_registry import SHIPPED_ROOT, load_module, read_manifest  # noqa: E402
from flow_sdk.ingest.testing import local_http_server  # noqa: E402

FOLDER = SHIPPED_ROOT / "google_calendar"


async def _sign_in(token: str | None) -> None:
    """Writes (or removes) the sign-in where the poll reads it: the user's credential for the driver's scope group."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.core.oauth.provider_registry import group_credentials  # noqa: PLC0415
    from flow_sdk.request_context.methods import delete_user_credentials, set_user_credentials  # noqa: PLC0415

    auth = read_manifest(FOLDER).auth
    user = await User.get_local()
    name = await group_credentials(auth.connector, auth.group)
    if user is None or not name:
        raise RuntimeError(f"cannot plant the calendar sign-in: local user {user!r}, credential {name!r}")
    if token is None:
        await delete_user_credentials(user, name, str(user.id))
        return
    value = {"access_token": token, "token_type": "bearer", "scope": " ".join(auth.scopes)}
    await set_user_credentials(user, name, value, str(user.id))


def main() -> None:
    double = load_module(FOLDER / "tests", "matrix").Double().__enter__()
    google = double.google
    me = next(iter(google.calendars))
    loop, lock, stop = asyncio.new_event_loop(), threading.Lock(), threading.Event()

    def respond(path: str, headers):
        route = urlparse(path).path
        body = json.loads(headers["_body"]) if headers.get("_body") else {}
        answer: object = {"ok": True}
        status = 200
        with lock:
            try:
                if route == "/config":
                    answer = double.config
                elif route == "/calendars":
                    google.calendars = {me if key == "me" else key: value for key, value in body.items()}
                elif route == "/fail":
                    google.fail = (int(body["status"]), str(body.get("message") or "")) if body else None
                elif route == "/connect":
                    loop.run_until_complete(_sign_in(body.get("token") or double.secrets["token"]))
                elif route == "/disconnect":
                    loop.run_until_complete(_sign_in(None))
                elif route == "/requests":
                    answer = [[method, at] for method, at, _ in google.requests]
                elif route == "/shutdown":
                    stop.set()
                else:
                    status, answer = 404, {"error": "no such route"}
            except Exception as exc:  # noqa: BLE001 — reported to the caller, never swallowed
                status, answer = 500, {"error": f"{type(exc).__name__}: {exc}"}
        return status, json.dumps(answer).encode(), {"Content-Type": "application/json"}

    with local_http_server(respond) as control:
        print(json.dumps({"control": control}), flush=True)
        stop.wait()
    double.__exit__(None, None, None)


if __name__ == "__main__":
    main()
