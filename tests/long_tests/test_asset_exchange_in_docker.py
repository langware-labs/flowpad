"""The asset exchange between two isolated machines over a hub: asked for in a conversation, shared while the one who
asked was off, installed when they are back, and it works there.

Two clean containers of this tree's backend image and the hub of ``FLOWPAD_HUB_URL`` (loopback): nothing else is shared.
A has a skill and a channel. B is asked for both, has neither, requests them and goes off; A shares. Back on, B gets the
skill by itself, with no session started, and a claude turn says the word only that skill knows; the channel, whose code
Flowpad itself would run, waits for B's Install.

Needs docker, a hub and the long tests' LLM default or ``OPENROUTER_API_KEY``; skips otherwise.
"""
from __future__ import annotations

import uuid

import httpx
import pytest

from flow_sdk.cli.commands._docker_enroll import rewrite_hub_url_for_container
from tests.long_tests import _llm_default
from tests.long_tests._deployments import until
from tests.long_tests.test_offline_share_in_docker import (
    RECEIVER,
    SENDER,
    _api,
    _claude,
    _driver_loads,
    _drop,
    _fund,
    _image,
    _index,
    _project,
    _rows,
    _seed,
    _sh,
    _start,
    _up,
    _words,
)

HUB = _llm_default.hub_url() or "http://localhost:8093"
pytestmark = [pytest.mark.timeout(900)]  # two fresh containers + one model turn; do not increase without approval


def _signed_in(c: dict) -> str:
    """Its account's id, once it is signed in to the hub."""
    def login() -> dict | None:
        said = _api(c, "GET", "cloud/status").get("login") or {}
        return said if said.get("status") == "logged_in" else None

    return str(until(f"{c['name']} is signed in", login, within=60)["principal"]["id"])


@pytest.fixture(scope="module")
def two():
    try:
        httpx.get(f"{HUB}/api/v1/health/status", timeout=5)
    except httpx.HTTPError:
        pytest.skip(f"no hub at {HUB}")
    _image()
    boxes: list[dict] = []
    try:
        for name in ("Dana Levi", "Noa Bar"):
            account = {"email": f"ax-{uuid.uuid4().hex[:8]}@local.test", "password": uuid.uuid4().hex}
            httpx.post(f"{HUB}/api/v1/signup", json={"name": name, **account}, timeout=30).raise_for_status()
            box = _start("ax", FLOWPAD_HUB_URL=rewrite_hub_url_for_container(HUB), FLOWPAD_CLOUD_USER_EMAIL=account["email"], FLOWPAD_CLOUD_USER_PASSWORD=account["password"])
            boxes.append(box)
            _api(box, "POST", "cloud/login")
            box.update(who=name, email=account["email"], user_id=_signed_in(box))
        for me, other in (boxes, boxes[::-1]):
            _api(me, "POST", "graph/contact-add", json={"user_id": other["user_id"], "name": other["who"], "trusted": True})
        yield boxes
    finally:
        _drop(boxes)


def test_what_was_shared_while_one_was_off_is_there_when_they_are_back(two, tmp_path):
    a, b = two
    tag, words = uuid.uuid4().hex[:6], _words()
    places = {t: p for t, p in _seed(tmp_path / "sender", tag, words).items() if t in ("skill", "data_driver")}
    _sh("docker", "cp", str(tmp_path / "sender"), f"{a['name']}:/root/")
    _project(a, SENDER)
    _index(a, SENDER)
    skill, channel = (_rows(a, SENDER, places)[t]["typeid"] for t in ("skill", "data_driver"))

    talk = _api(a, "POST", "graph/conversation", json={"title": f"Release {tag}"})["id"]
    _api(a, "POST", f"graph/conversation/{talk}/share", json={"recipients": [b["email"]]})

    def exchange(c: dict, verb: str, asset: str) -> None:
        _api(c, "POST", f"graph/conversation/{talk}/asset-exchange", json={"verb": verb, "asset": asset})

    def line(c: dict, asset: str) -> dict:
        lines = _api(c, "GET", f"graph/conversation/{talk}/assets", params={"wait": "true"}) or []
        return next((x for x in lines if x["asset"]["typeid"] == asset), {})

    for asset in (skill, channel):
        exchange(a, "need", asset)
    _api(b, "POST", "graph/conversation-message-sync", json={"conversation_id": talk})
    project = _project(b, RECEIVER)
    _api(b, "PUT", f"graph/conversation/{talk}", json={"project_id": project})
    for asset in (skill, channel):
        until("B is told it has neither", lambda asset=asset: line(b, asset).get("state") == "not_found", within=60)
        exchange(b, "request", asset)

    _sh("docker", "stop", b["name"])
    for asset in (skill, channel):
        until("A hears of the request", lambda asset=asset: line(a, asset).get("requesters"), within=60)
        exchange(a, "share", asset)
    _sh("docker", "start", b["name"])
    _up(b)
    _signed_in(b)

    until("the skill installs by itself", lambda: line(b, skill).get("state") == "available", within=120)
    assert _api(b, "GET", "graph/agentic_process") in ([], {}), "nothing starts because something was shared"
    until("the channel waits for a click", lambda: line(b, channel).get("state") == "install", within=60)
    exchange(b, "install", channel)
    assert line(b, channel)["state"] == "available"
    _driver_loads(b, f"ext{tag}")

    _fund(b)
    said = _claude(b, project, f"Use the skill-{tag} skill and tell me its word.")
    assert words["skill"] in said["final"], said["raw"][-3000:]

    exchange(b, "remove", skill)
    assert line(b, skill)["state"] == "install"
    assert _sh("docker", "exec", b["name"], "ls", f"{RECEIVER}/{places['skill']}", check=False).returncode != 0
