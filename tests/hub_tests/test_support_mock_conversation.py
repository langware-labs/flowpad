"""The ticket's correspondence follows the support mock (``mock-support-agents``, journey ``c-ask-person``).

Only the messages and their ORDER are compared with the mock; the screens were changed on purpose. Part one: no
agents -- a customer asks, a person on the desk answers, the customer follows up, the person answers again, the
ticket is closed. Wording only has to be similar (every expected message lists words it must carry).

The test REPORTS gaps against the mock; it fixes none. Every gap is collected, then printed as one report, and the
test fails with that report so a gap is never silent.

Deep tier (``DEEP_TESTING=1``): the agents part drives real models and takes minutes. The hub is the tier's local
hub (``FLOWPAD_HUB_URL``). Two identities: staff (owns the desk and answers) and the customer -- by default the
tier's alice (``ALICE_EMAIL``/``ALICE_PW``) and bob (``BOB_EMAIL``/``BOB_PW``); ``HUB_STAFF_TOKEN`` and
``HUB_CUSTOMER_TOKEN`` replace them when given. The agents part also needs ``HUB_AGENT_BACKEND``: the backend of a
signed-in instance of the staff user, where the two agents run.
"""

from __future__ import annotations

import os
import uuid
from urllib.parse import urlparse

import httpx
import pytest

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.hub,
    pytest.mark.skipif(not os.environ.get("DEEP_TESTING"), reason="deep tier: a ticket's whole correspondence"),
    pytest.mark.timeout(30),  # do not increase timeout without approval
]

#: The mock's people-only journey, in order: (who, words the message must carry). From the mock's own copy:
#: c-sent, s-reply1, c-followup, s-reply2.
MOCK_PEOPLE_ONLY = [
    ("customer", ["invoices", "empty"]),
    ("staff", ["Add from cloud", "Billing"]),
    ("customer", ["Billing", "invoices"]),
    ("staff", ["invoices"]),
]


async def _login_token(base: str, email: str | None, password: str | None) -> str | None:
    if not email or not password:
        return None
    async with httpx.AsyncClient(timeout=10) as h:
        r = await h.post(f"{base}/api/v1/login", json={"email": email, "password": password})
    if r.status_code != 200:
        return None
    data = r.json().get("data") or {}
    return data.get("api_key") or data.get("token")


@pytest.fixture
async def hub(hub_base_url):
    assert urlparse(hub_base_url).hostname in {"localhost", "127.0.0.1", "::1"}, f"local hubs only: {hub_base_url}"
    staff = os.environ.get("HUB_STAFF_TOKEN") or await _login_token(
        hub_base_url, os.environ.get("ALICE_EMAIL"), os.environ.get("ALICE_PW")
    )
    customer = os.environ.get("HUB_CUSTOMER_TOKEN") or await _login_token(
        hub_base_url, os.environ.get("BOB_EMAIL"), os.environ.get("BOB_PW")
    )
    if not staff or not customer:
        pytest.skip("no staff and customer identity: set ALICE_*/BOB_* (or HUB_STAFF_TOKEN/HUB_CUSTOMER_TOKEN)")
    return {"base": hub_base_url, "staff": staff, "customer": customer}


async def _call(base: str, token: str, method: str, path: str, body: dict | None = None):
    async with httpx.AsyncClient(timeout=10) as h:
        r = await h.request(method, f"{base}/api/v1{path}", headers={"Authorization": f"Bearer {token}"}, json=body)
    assert r.status_code == 200, f"{method} {path}: {r.status_code} {r.text[:200]}"
    return r.json().get("data")


@pytest.fixture
async def desk(hub):
    """A desk the staff token owns, deleted after -- asserted, so a leak is loud."""
    base, token = hub["base"], hub["staff"]
    desk_id = (await _call(base, token, "POST", "/graph/project", {"name": f"mock-desk-{uuid.uuid4().hex[:8]}"}))["id"]
    try:
        await _call(
            base,
            token,
            "POST",
            f"/graph/project/{desk_id}/enable_helpdesk",
            {"enabled": True, "display_name": f"Mock {desk_id[:8]}", "mode": "human"},
        )
        yield desk_id
    finally:
        async with httpx.AsyncClient(timeout=20) as h:
            gone = await h.request(
                "DELETE",
                f"{base}/api/v1/graph/project/{desk_id}",
                headers={"Authorization": f"Bearer {token}"},
                json={},
            )
        assert gone.status_code < 400, f"LEAKED desk project {desk_id}: {gone.text[:200]}"
        if os.environ.get("HUB_AGENT_BACKEND"):  # the instance's own sources the desk caused
            await _drop_sources(os.environ["HUB_AGENT_BACKEND"], desk_id[:8])


async def test_people_only_ticket_follows_the_mock(hub, desk):
    base, staff, customer = hub["base"], hub["staff"], hub["customer"]
    gaps: list[str] = []
    customer_say = [
        "My invoices page stays empty since this morning. I expected last month's 12 invoices.",
        "Thanks! Billing is back, but it shows only 9 invoices. The 3 from the last quarter are missing.",
    ]
    staff_say = [
        'Hi Dana, the invoices page is empty because its project is not on this computer. Open Projects -> Add from cloud -> "Billing".',
        "The other 3 invoices are archived. I restored them, refresh the invoices page.",
    ]

    ticket = (
        await _call(
            base, customer, "POST", f"/graph/project/{desk}/start_guest_conversation", {"text": customer_say[0]}
        )
    )["id"]
    await _call(base, staff, "POST", f"/graph/conversation/{ticket}/pickup", {})
    await _call(
        base,
        staff,
        "POST",
        f"/graph/conversation/{ticket}/add_message",
        {"conversation_id": ticket, "text": staff_say[0]},
    )
    await _call(
        base,
        customer,
        "POST",
        f"/graph/conversation/{ticket}/add_message",
        {"conversation_id": ticket, "text": customer_say[1]},
    )
    await _call(
        base,
        staff,
        "POST",
        f"/graph/conversation/{ticket}/add_message",
        {"conversation_id": ticket, "text": staff_say[1]},
    )

    from flow_sdk.builtin.flow_message import FlowMessageKind

    # The hub's own ``ticket_event`` lines (a pickup) are the ticket's log, not what people said.
    got = [
        m
        for m in await _call(base, staff, "GET", f"/graph/conversation/{ticket}/messages") or []
        if m.get("kind") != FlowMessageKind.TICKET_EVENT.value
    ]
    guest = str(got[0].get("sender_id") or "") if got else ""
    seen = [("customer" if str(m.get("sender_id")) == guest else "staff", str(m.get("text") or "")) for m in got]

    if len(seen) != len(MOCK_PEOPLE_ONLY):
        gaps.append(
            f"messages: mock has {len(MOCK_PEOPLE_ONLY)}, ticket has {len(seen)}: {[(w, t[:40]) for w, t in seen]}"
        )
    for i, (who, words) in enumerate(MOCK_PEOPLE_ONLY[: len(seen)]):
        sender, text = seen[i]
        if sender != who:
            gaps.append(f"message {i + 1}: mock has {who}, ticket has {sender}")
        missing = [w for w in words if w.lower() not in text.lower()]
        if missing:
            gaps.append(f"message {i + 1} ({who}): lacks {missing}")

    await _call(base, staff, "POST", f"/graph/conversation/{ticket}/close", {})
    closed = await _call(base, staff, "GET", f"/graph/conversation/{ticket}")
    if "close" not in str((closed or {}).get("status") or (closed or {}).get("state") or "").lower():
        gaps.append(f"closing: the ticket does not read as closed: {str(closed)[:120]}")

    assert not gaps, "GAPS vs the mock (people only):\n  - " + "\n  - ".join(gaps)


# ── part two: the support agent and the team agent ──────────────────────────────────────────────────────────────
#
# Real agents on a real model, so the wording only has to be SIMILAR: each step lists words it must carry. The
# customer's lines are scripted; everything the desk and the team write is what the agents wrote. Needs
# ``DEEP_TESTING=1``, ``HUB_AGENT_BACKEND`` (the backend of a signed-in instance of the staff user, where the two
# agents run) and a ``claude`` login there.

#: The shape of the customer's view in the mock (c-ack .. c-closed-agent): the customer asks, the desk acknowledges,
#: the desk asks for what it is missing, the customer answers, the desk gives the fix, the customer confirms, the desk
#: closes. The scenario is NOT the mock's invoices one: the agents run in a workspace with no project code, so the
#: question is a general one (a screenshot shortcut). How many question rounds the agent needs is NOT part of the
#: shape -- an agent with no answer yet may reasonably ask again -- so the customer keeps answering (up to the
#: answers below) until the desk writes something that is not a question.
CUSTOMER_ANSWERS = [
    "I am on a Mac, and Command+Shift+4 does nothing.",
    "macOS Sonoma 14. Command+Shift+3 and Command+Shift+5 do nothing either.",
    "No, I have not changed any settings recently.",
]
CUSTOMER_THANKS = "It works again now, thank you!"
#: The human on the team (s-team-response): what a teammate tells the support agent to send, in the team conversation.
STAFF_STEER = (
    "Tell the customer to open System Settings > Keyboard > Keyboard Shortcuts > Screenshots and make sure the "
    "screenshot shortcuts are switched on."
)
#: Words the fix must carry (c-response), and what the team conversation must hold (s-team-relay, s-team-report).
FIX_WORDS = ["Settings"]
MOCK_TEAM_SIDE = [["screenshot"], ["Mac"]]

AGENT_STEP_SECONDS = 180  # one agent turn, bounded so the failure reads as a gap rather than a pytest kill


async def _until(what: str, probe, gaps: list[str]):
    import asyncio

    deadline = asyncio.get_event_loop().time() + AGENT_STEP_SECONDS
    while asyncio.get_event_loop().time() < deadline:
        found = await probe()
        if found:
            return found
        await asyncio.sleep(3)
    gaps.append(f"{what}: nothing within {AGENT_STEP_SECONDS}s")
    return None


async def _drop_sources(backend: str, marker: str) -> None:
    """The instance's own data sources the desk caused (named after the desk), so a run leaves none behind."""
    async with httpx.AsyncClient(timeout=30) as h:
        rows = (
            await h.get(f"{backend}/api/v1/graph/data_source", params={"filter": '{"match": {}, "limit": 300}'})
        ).json()
        for row in rows.get("data") or []:
            if marker in str(row.get("name") or ""):
                gone = await h.request("DELETE", f"{backend}/api/v1/graph/data_source/{row['id']}", json={})
                assert gone.status_code < 400, f"LEAKED data source {row['id']}: {gone.text[:200]}"


@pytest.fixture
async def desk_agents(hub, desk):
    """The desk's support agent and team agent, set up on the staff user's instance and removed after."""
    from flow_sdk.schema.data_spec.helpdesk_agent_spec import HelpdeskAgentSide

    backend = os.environ.get("HUB_AGENT_BACKEND")
    if not backend:
        pytest.skip("HUB_AGENT_BACKEND is not set")
    made: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=60) as h:
            for side in (HelpdeskAgentSide.CUSTOMER, HelpdeskAgentSide.TEAM):
                r = await h.post(
                    f"{backend}/api/v1/graph/helpdesk-agent",
                    json={"desk_project_id": desk, "side": side.value, "desk_name": f"Mock {desk[:8]}"},
                )
                assert r.status_code == 200, f"setting up the {side.value} agent: {r.text[:200]}"
                made.append(str((r.json().get("data") or {}).get("agent_id") or ""))
        yield made
    finally:
        async with httpx.AsyncClient(timeout=30) as h:
            for agent_id in filter(None, made):
                gone = await h.request("DELETE", f"{backend}/api/v1/graph/agent/{agent_id}", json={})
                assert gone.status_code < 400, f"LEAKED agent {agent_id}: {gone.text[:200]}"


@pytest.mark.timeout(900)  # approved by the owner for THIS test only: several real-model turns; do not raise
async def test_agents_ticket_follows_the_mock(hub, desk, desk_agents):
    from flow_sdk.schema.data_spec.guest_message_spec import GuestMessageStatus
    from flow_sdk.schema.data_spec.steer_run_spec import SteerStatus

    base, staff, customer = hub["base"], hub["staff"], hub["customer"]
    gaps: list[str] = []

    async def messages(conv: str, token: str = staff) -> list[dict]:
        return list(await _call(base, token, "GET", f"/graph/conversation/{conv}/messages") or [])

    async def say(conv: str, token: str, text: str) -> None:
        await _call(
            base, token, "POST", f"/graph/conversation/{conv}/add_message", {"conversation_id": conv, "text": text}
        )

    ticket = (
        await _call(
            base,
            customer,
            "POST",
            f"/graph/project/{desk}/start_guest_conversation",
            {"text": "My screenshot shortcut stopped working since this morning."},
        )
    )["id"]
    guest = str((await messages(ticket))[0].get("sender_id") or "")

    async def desk_words() -> list[str]:
        return [str(m.get("text") or "") for m in await messages(ticket) if str(m.get("sender_id")) != guest]

    async def team_texts() -> list[str]:
        team = await _call(base, staff, "GET", f"/graph/conversation/{ticket}/team_conversation")
        team_id = str((team or {}).get("id") or "")
        return [str(m.get("text") or "") for m in await messages(team_id)] if team_id else []

    async def next_desk_message(already: int):
        return await _until(
            f"the desk's message {already + 1}",
            lambda: _more(desk_words(), already),
            gaps,
        )

    # The desk acknowledges, then asks; the customer answers every question; a teammate steers once the team has
    # something to react to; the fix is the teammate's, so only a desk message after the steer can be it (a question
    # of the agent's own may name the same words).
    seen_desk, answers, steered, fix = 0, iter(CUSTOMER_ANSWERS), False, None
    while True:
        words = await next_desk_message(seen_desk)
        if words is None:
            break
        seen_desk = len(words)
        last = words[-1]
        if steered and any(w.lower() in last.lower() for w in FIX_WORDS):
            fix = last
            break
        if not steered and len(await team_texts()) >= 2:
            team = await _call(base, staff, "GET", f"/graph/conversation/{ticket}/team_conversation")
            await say(str(team["id"]), staff, STAFF_STEER)
            steered = True
        if seen_desk > 1:  # the first desk message is the acknowledgement: nothing to answer yet
            answer = next(answers, None)
            if answer is None:
                gaps.append("the desk is still asking after every scripted answer")
                break
            await say(ticket, customer, answer)

    if fix is not None:
        if missing := [w for w in FIX_WORDS if w.lower() not in fix.lower()]:
            gaps.append(f"the fix lacks {missing} (a teammate told the agent to send it): {fix[:120]}")
        await say(ticket, customer, CUSTOMER_THANKS)
        closing = await _until("the desk's closing message", lambda: _more(desk_words(), seen_desk), gaps)
        if closing and "clos" not in closing[-1].lower():
            gaps.append(f"the last desk message does not close the ticket: {closing[-1][:120]}")
    elif not gaps:
        gaps.append("the desk never gave a fix")

    team_all = await team_texts()
    for i, words in enumerate(MOCK_TEAM_SIDE):
        if not any(all(w.lower() in t.lower() for w in words) for t in team_all):
            gaps.append(f"team side, step {i + 1}: no message carries {words}")

    # The diagram's cards in the team conversation: the customer's messages as screened guest messages, the teammate's
    # steer with how it ended on the machine.
    team_conv = await _call(base, staff, "GET", f"/graph/conversation/{ticket}/team_conversation")
    team_id = str((team_conv or {}).get("id") or "")
    if not team_id:
        gaps.append("team conversation: none was opened for this ticket")
    else:
        team_rows = await messages(team_id)
        if "close" not in str((team_conv or {}).get("status") or (team_conv or {}).get("state") or "").lower():
            gaps.append(f"closing: the internal conversation does not read as closed: {str(team_conv)[:120]}")
        screened = [((m.get("metadata") or {}).get("guest_message") or {}).get("status") for m in team_rows]
        if GuestMessageStatus.PASSED not in screened:
            gaps.append(f"guest messages: none shows as screened and passed (saw {screened})")
        steers = [((m.get("metadata") or {}).get("steer") or {}).get("status") for m in team_rows]
        if SteerStatus.RAN not in steers:
            gaps.append(f"steer: the teammate's steer never shows as run (saw {steers})")

        # A teammate tags the team agent for a detail of the ticket (the diagram's "@agent" ask) and it answers in the team.
        before = len(await team_texts())
        await say(team_id, staff, "@agent in one line: what did the customer report, and is the ticket closed?")
        before += 1  # the ask itself
        asked = await _until(
            "the team agent's answer to the @agent ask",
            lambda: _more(team_texts(), before),
            gaps,
        )
        if asked and "screenshot" not in asked[-1].lower():
            gaps.append(f"the team agent's answer does not name the customer's problem: {asked[-1][:120]}")

    # A person picks the ticket up: the ticket reads as staffed, which is what tells the support agent to go quiet.
    await _call(base, staff, "POST", f"/graph/conversation/{ticket}/pickup")
    picked = await _call(base, staff, "GET", f"/graph/conversation/{ticket}")
    if not (picked or {}).get("staffed"):
        gaps.append(f"after a person picked the ticket up, it does not read as staffed: {str(picked)[:120]}")

    held = [
        ("customer" if str(m.get("sender_id")) == guest else "desk", str(m.get("text") or ""))
        for m in await messages(ticket)
    ]
    transcript = [f"{who}: {text[:160]}" for who, text in held] + [f"team: {t[:160]}" for t in team_all]
    assert not gaps, (
        "GAPS vs the mock (with agents):\n  - "
        + "\n  - ".join(gaps)
        + "\nWHAT THE TICKET HOLDS:\n  "
        + "\n  ".join(transcript)
    )


async def _more(rows_coro, count: int):
    rows = await rows_coro
    return rows if len(rows) > count else None
