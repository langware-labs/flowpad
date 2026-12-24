"""The ``helpdesk`` data source: hub pool and ticket messages in, replies out.

Offline by construction — the hub is a transport the source is handed, so these hand it a fake
one. Three are about traps: every record carries the hub's OWN ids (or the projection mints a
twin conversation beside the mirrored one); a reply picks the ticket up first (the hub fans a
ticket out to participants only); and "not a member of this desk" must park the source in words
a person can act on, while an unreachable hub must not.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.source_item import HelpdeskMessageSpec
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.cloud_client.shared.errors import HubError
from flow_sdk.ingest.driver_registry import asset_module
from flow_sdk.ingest.health import SourceHealth, classify
from flow_sdk.ingest.testing import position
from flow_sdk.schema.data_spec.choice_spec import Choice
from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind
from flow_sdk.sources import UserProfile
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.errors import InvalidCursor, NotFound
from flow_sdk.sources.testing import Subject, checks_for

HelpdeskSource = asset_module("helpdesk").HelpdeskSource
AppHub = asset_module("helpdesk", "transport").AppHub
hub_refusal = asset_module("helpdesk", "transport").hub_refusal

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

DESK = "4f9f1fd1-39b6-5465-9c20-cb4c59b08318"
TICKET = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ME = "11111111-1111-4111-8111-111111111111"
GUEST = "22222222-2222-4222-8222-222222222222"
POOL = [
    {
        "conversation_id": TICKET,
        "title": None,
        "preview": "my printer is broken",
        "initiated_by": GUEST,
        "message_count": 1,
        "member_count": 1,
        "picked_up": False,
        "created_at": "2026-09-06T10:00:00+00:00",
        "updated_at": "2026-09-06T10:00:00+00:00",
    }
]
MSG = {
    "id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    "text": "my printer is broken",
    "sender_id": GUEST,
    "sender_name": "Guest",
    "created_date": "2026-09-06T10:00:00+00:00",
    "updated_date": "2026-09-06T10:00:00+00:00",
}


class _Hub:
    """A hub that answers what it is told, records what it was asked, and knows its tickets."""

    def __init__(self, *, pool=None, messages=None, user=ME):
        self.pool, self.messages, self.user, self.calls, self.tickets = (
            pool or [],
            list(messages or []),
            user,
            [],
            {TICKET},
        )
        self.params = {}

    async def get(self, entity_type, entity_id, action, *, params=None):
        self.calls.append(("get", entity_type, entity_id, action))
        self.params[action] = dict(params or {})
        return self.pool if action == "helpdesk_conversations" else self.messages

    async def post(self, entity_type, payload, entity_id, action):
        self.calls.append(("post", entity_type, entity_id, action))
        if entity_id not in self.tickets:
            raise NotFound("no such ticket")
        if action == "add_message":
            sent = {
                "id": str(uuid.uuid4()),
                "text": payload["text"],
                "sender_id": ME,
                "created_date": "2026-09-06T11:00:00+00:00",
                "updated_date": "2026-09-06T11:00:00+00:00",
            }
            self.messages.append(sent)
            return sent
        return {}

    def me(self):
        return self.user


def _row(**config):
    return SimpleNamespace(
        id=f"ds-{uuid.uuid4().hex[:8]}",
        name="Desk",
        provider="helpdesk",
        config={"desk_project_id": DESK, **config},
        account_key="",
        account_identities=[],
    )


def _view(prior=None, *, cursor=None):
    return position(prior, cursor=cursor)


@pytest.fixture
def hub(monkeypatch):
    fake = _Hub(pool=POOL, messages=[MSG])
    monkeypatch.setattr(HelpdeskSource, "build", classmethod(lambda cls, binding: cls(binding, hub=fake)))
    return fake


@pytest.mark.parametrize("check", checks_for(HelpdeskSource), ids=str)
async def test_conformance(check):
    fake = _Hub(
        pool=POOL,
        messages=[
            {
                **MSG,
                "id": f"m{n}",
                "created_date": f"2026-09-06T10:0{n}:00+00:00",
                "updated_date": f"2026-09-06T10:0{n}:00+00:00",
            }
            for n in (1, 2, 3)
        ],
    )
    binding = SourceBinding(config={"desk_project_id": DESK})
    probe = HelpdeskSource(binding, hub=fake)
    await check.run(
        Subject(
            source=lambda: HelpdeskSource(binding, hub=fake),
            conversation=probe.ticket_origin(TICKET),
            recipient=UserProfile(origin=probe.origin(GUEST), name="Guest"),
        )
    )


class TestTheSource:
    def test_it_is_registered_sends_and_answers_strangers(self):
        driver = DataDriver.loaded("helpdesk")
        assert driver.sends is True and driver.open_inbound is True and driver.channel_for(_row()) == "helpdesk"

    def test_the_manifest_matches_the_source(self):
        """`spec.name == folder == provider`, or `sends` reads false on the wire."""
        folder = Path(__file__).resolve().parents[1]
        manifest = json.loads((folder / "data_driver.json").read_text())
        assert manifest["name"] == HelpdeskSource.provider == folder.name
        assert manifest["config"]["desk_project_id"]["choices"] is True
        assert DataDriver.loaded("helpdesk").choices is not None, "a choosable field needs its hook"
        assert "traits" not in manifest, "a builtin never declares traits"

    def test_replies_target_the_ticket(self):
        item = SimpleNamespace(thread_key=TICKET, external_id=MSG["id"])
        spec = DataDriver.loaded("helpdesk").outbound_spec(_row()).reply_to(item, body="try restarting it")
        assert isinstance(spec, HelpdeskMessageSpec) and spec.to == [TICKET] and spec.thread_key == TICKET


OTHER = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
OTHER_ROW = {
    **POOL[0],
    "conversation_id": OTHER,
    "preview": "the wifi is down",
    "updated_at": "2026-09-06T09:00:00+00:00",
}
OTHER_MSG = {
    **MSG,
    "id": "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
    "text": "the wifi is down",
    "created_date": "2026-09-06T09:00:00+00:00",
    "updated_date": "2026-09-06T09:00:00+00:00",
}


class _Desk(_Hub):
    """A hub whose tickets each hold their own messages."""

    def __init__(self, threads, pool):
        super().__init__(pool=pool)
        self.threads = threads

    async def get(self, entity_type, entity_id, action, *, params=None):
        self.calls.append(("get", entity_type, entity_id, action))
        self.params[action] = dict(params or {})
        return self.pool if action == "helpdesk_conversations" else self.threads.get(entity_id, [])

    def reads(self):
        return [c[2] for c in self.calls if c[3] == "messages"]


def _serve(monkeypatch, desk):
    monkeypatch.setattr(HelpdeskSource, "build", classmethod(lambda cls, binding: cls(binding, hub=desk)))
    return DataDriver.loaded("helpdesk")


class TestThePool:
    async def test_the_desk_is_one_stream_over_every_ticket_in_the_pool(self, monkeypatch):
        desk = _Desk({TICKET: [MSG], OTHER: [OTHER_MSG]}, [POOL[0], OTHER_ROW])
        result = await _serve(monkeypatch, desk).traverse(_row(), _view())
        assert sorted(i.thread_key for i in result.items) == sorted([TICKET, OTHER])
        assert sorted(desk.reads()) == sorted([TICKET, OTHER])

    async def test_a_ticket_whose_stamp_did_not_move_is_not_read(self, monkeypatch):
        desk = _Desk({TICKET: [MSG], OTHER: [OTHER_MSG]}, [POOL[0], OTHER_ROW])
        driver = _serve(monkeypatch, desk)
        first = await driver.traverse(_row(), _view())
        reply = {
            **MSG,
            "id": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
            "text": "have you tried turning it off",
            "created_date": "2026-09-06T10:05:00+00:00",
            "updated_date": "2026-09-06T10:05:00+00:00",
        }
        desk.threads[TICKET].append(reply)
        desk.pool = [{**POOL[0], "message_count": 2, "updated_at": reply["updated_date"]}, OTHER_ROW]
        desk.calls.clear()
        second = await driver.traverse(_row(), _view(first))
        assert [i.external_id for i in second.items] == [reply["id"]]
        assert desk.reads() == [TICKET], "the idle ticket's stamp did not move, so it costs no fetch"
        desk.calls.clear()
        third = await driver.traverse(_row(), _view(second))
        assert third.items == [] and third.unchanged is True and desk.reads() == []

    async def test_the_pool_asks_for_closed_tickets_too(self, monkeypatch):
        desk = _Desk({TICKET: [MSG]}, [{**POOL[0], "status": "closed"}])
        result = await _serve(monkeypatch, desk).traverse(_row(), _view())
        assert desk.params["helpdesk_conversations"] == {"include_closed": "true"}, "D7: closed tickets stay listed"
        assert [i.external_id for i in result.items] == [MSG["id"]]

    async def test_closing_a_ticket_moves_its_stamp_and_a_reply_after_close_arrives(self, monkeypatch):
        desk = _Desk({TICKET: [MSG]}, [{**POOL[0], "status": "open"}])
        driver = _serve(monkeypatch, desk)
        first = await driver.traverse(_row(), _view())
        desk.pool = [{**POOL[0], "status": "closed"}]
        desk.calls.clear()
        closed = await driver.traverse(_row(), _view(first))
        assert desk.reads() == [TICKET], "a close with no new message still counts as change"
        assert closed.items == []
        reply = {
            **MSG,
            "id": "ffffffff-ffff-4fff-8fff-ffffffffffff",
            "text": "still broken",
            "created_date": "2026-09-06T10:09:00+00:00",
            "updated_date": "2026-09-06T10:09:00+00:00",
        }
        desk.threads[TICKET].append(reply)
        desk.pool = [{**POOL[0], "status": "closed", "message_count": 2, "updated_at": reply["updated_date"]}]
        after = await driver.traverse(_row(), _view(closed))
        assert [i.external_id for i in after.items] == [reply["id"]], "D6: a reply to a closed ticket still arrives"

    async def test_a_new_ticket_is_picked_up_on_the_next_pass(self, monkeypatch):
        desk = _Desk({TICKET: [MSG]}, [POOL[0]])
        driver = _serve(monkeypatch, desk)
        first = await driver.traverse(_row(), _view())
        desk.threads[OTHER] = [OTHER_MSG]
        desk.pool = [POOL[0], OTHER_ROW]
        desk.calls.clear()
        second = await driver.traverse(_row(), _view(first))
        assert [(i.thread_key, i.external_id) for i in second.items] == [(OTHER, OTHER_MSG["id"])]
        assert desk.reads() == [OTHER]

    async def test_a_page_cut_inside_a_ticket_carries_on_inside_it(self):
        many = [{**MSG, "id": f"m{n}", "updated_date": f"2026-09-06T10:0{n}:00+00:00"} for n in (1, 2, 3)]
        desk = _Desk({TICKET: many, OTHER: [OTHER_MSG]}, [POOL[0], OTHER_ROW])
        got, cursor = [], None
        async with HelpdeskSource(SourceBinding(config={"desk_project_id": DESK}), hub=desk) as source:
            while True:
                page = await source.fetch(cursor, page_size=2)
                got.extend(i.origin.key for i in page.items)
                if (cursor := page.next_cursor) is None:
                    break
        assert got == ["m1", "m2", "m3", OTHER_MSG["id"]]

    async def test_a_malformed_desk_cursor_is_invalid(self, hub):
        async with HelpdeskSource(SourceBinding(config={"desk_project_id": DESK}), hub=hub) as source:
            for bad in ("desk:{", 'desk:{"watermark":""}', 'desk:{"watermark":"","tickets":{"t":"x"}}', "mark:{}"):
                with pytest.raises(InvalidCursor):
                    await source.fetch(bad)

    async def test_a_source_without_a_desk_cannot_poll(self, hub):
        with pytest.raises(Exception) as caught:
            await DataDriver.loaded("helpdesk").traverse(_row(desk_project_id=""), _view())
        assert classify(caught.value)[0] is SourceHealth.CONFIG_ERROR and "desk" in str(caught.value)


class TestMapping:
    async def test_a_ticket_message_becomes_a_record_with_the_hub_ids_as_hints(self, hub):
        (item,) = (await DataDriver.loaded("helpdesk").traverse(_row(), _view())).items
        assert item.external_id == MSG["id"] and item.message_id == MSG["id"], (
            "the projection mints the FlowMessage with the hub's id"
        )
        assert item.conversation_id == TICKET, "the projection adopts the hub conversation"
        assert (item.thread_key, item.body, item.kind) == (TICKET, "my printer is broken", "content.message.chat")
        assert (item.author_external_id, item.author_display) == (GUEST, "Guest")

    async def test_the_cursor_holds_each_tickets_change_token_and_message_watermark(self, hub):
        first = await DataDriver.loaded("helpdesk").traverse(_row(), _view())
        stamp = f"{POOL[0]['message_count']}:{POOL[0]['updated_at']}:"
        assert first.cursor == HelpdeskSource.resume_at(
            POOL[0]["updated_at"], {TICKET: (stamp, MSG["updated_date"], [MSG["id"]])}
        )
        again = await DataDriver.loaded("helpdesk").traverse(_row(), _view(first))
        assert again.items == [] and again.unchanged is True

    async def test_an_edit_re_arrives_because_its_stamp_moved(self, hub):
        hub.messages = [{**MSG, "text": "my printer is on fire", "updated_date": "2026-09-06T10:05:00+00:00"}]
        cursor = HelpdeskSource.resume_at(
            POOL[0]["updated_at"], {TICKET: ("1:earlier", MSG["updated_date"], [MSG["id"]])}
        )
        result = await DataDriver.loaded("helpdesk").traverse(_row(), _view(cursor=cursor))
        assert [i.body for i in result.items] == ["my printer is on fire"]


class TestSend:
    async def test_it_picks_the_ticket_up_before_answering_every_time(self, hub):
        out = await DataDriver.loaded("helpdesk").send(_row(), thread_key=TICKET, to=TICKET, text="try restarting it")
        assert [c for c in hub.calls if c[0] == "post"] == [
            ("post", "conversation", TICKET, "pickup"),
            ("post", "conversation", TICKET, "add_message"),
        ]
        assert out.recorded is True, "recorded at send, on the hub's id — the next poll's copy lands on the same row"
        assert out.external_id == hub.messages[-1]["id"]

    async def test_the_recorded_copy_carries_the_hub_ids_like_the_polled_one(self, hub):
        """The send-time copy and the next poll's copy are one message. Without the hub ids on the
        sent copy the projection mints a FlowMessage of its own, and the poll's copy (which has
        them) lands beside it: the staff reply shows twice."""
        from flow_sdk.builtin.source_item import SourceItem

        row = _row()
        out = await DataDriver.loaded("helpdesk").send(row, thread_key=TICKET, to=TICKET, text="try restarting it")
        (item,) = [
            i for i in await SourceItem.get_all({"data_source_id": str(row.id)}) if i.external_id == out.external_id
        ]
        assert item.message_id == out.external_id, "the projection must land the sent copy on the hub's message id"
        assert item.conversation_id == TICKET, "the projection must adopt the hub conversation"

    async def test_a_send_records_who_we_answer_as(self, hub):
        saved = []

        async def save(*_a, **_k):
            saved.append(True)

        row = _row()
        row.save_runtime = save
        await DataDriver.loaded("helpdesk").send(row, thread_key="", to=TICKET, text="on it")
        assert row.account_identities == [ME] and saved

    async def test_a_failed_reply_never_parks_the_source(self, hub):
        hub.tickets = set()
        with pytest.raises(ValueError):
            await DataDriver.loaded("helpdesk").send(_row(), thread_key="", to=TICKET, text="x")


class TestHowTheAgentAnswers:
    """The desk's agent answers the customer; whether a person attends the ticket is asked of the driver."""

    async def test_a_persons_own_desk_source_answers_the_customer_at_once(self, hub):
        """No agent settings: the staffer's own source -- a reply they type goes out, goes out."""
        await DataDriver.loaded("helpdesk").send(_row(), thread_key=TICKET, to=TICKET, text="try restarting it")
        assert [c for c in hub.calls if c[0] == "post"] == [
            ("post", "conversation", TICKET, "pickup"),
            ("post", "conversation", TICKET, "add_message"),
        ]

    @pytest.mark.parametrize(
        "picked_by, attended",
        [
            ([], False),
            (["staff-1"], True),
            ([ME], True),  # the desk's owner picked it up: a person, whose desk it is
            ([ME, "staff-1"], True),
        ],
    )
    async def test_a_person_who_picked_the_ticket_up_attends_it_the_desks_owner_too(self, hub, picked_by, attended):
        hub.pool = [{**POOL[0], "picked_up_by": picked_by}]
        assert await DataDriver.loaded("helpdesk").attended(_row(), TICKET) is attended

    @pytest.mark.parametrize("picked_by, enabled", [([], True), ([], False), (["staff-1"], True), (["staff-1"], False)])
    async def test_the_tickets_assistant_switch_decides_whoever_picked_it_up(self, hub, picked_by, enabled):
        hub.pool = [{**POOL[0], "picked_up_by": picked_by, "assistant_enabled": enabled}]
        driver = DataDriver.loaded("helpdesk")
        assert await driver.attended(_row(), TICKET) is not enabled
        assert await driver.silenced(_row(), TICKET) is not enabled

    async def test_a_hub_without_the_switch_never_silences_the_agent(self, hub):
        hub.pool = [{**POOL[0], "picked_up_by": ["staff-1"]}]
        assert await DataDriver.loaded("helpdesk").silenced(_row(), TICKET) is False

    async def test_a_closed_ticket_counts_as_handled_so_nothing_follows_the_close(self, hub):
        hub.pool = [{**POOL[0], "picked_up_by": [], "status": "closed", "assistant_enabled": True}]
        assert await DataDriver.loaded("helpdesk").attended(_row(), TICKET) is True
        assert await DataDriver.loaded("helpdesk").silenced(_row(), TICKET) is False


class TestTheAppHub:
    @pytest.mark.parametrize(
        "error,signed_in,health,words",
        [
            (HubError(403, "forbidden"), True, SourceHealth.CONFIG_ERROR, "member"),
            (HubError(401, "Forbidden access"), True, SourceHealth.CONFIG_ERROR, "member"),
            (HubError(401, "Forbidden access"), False, SourceHealth.CONFIG_ERROR, "Log in"),
            (HubError(404, "gone"), True, SourceHealth.CONFIG_ERROR, "no longer exists"),
            (HubError(0, "hub not configured"), True, SourceHealth.CONFIG_ERROR, "not configured"),
            # HubProxy.call's own no-hub error: told by its kind, whatever the reason's words.
            (
                HubError(0, "no hub configured", kind=HubFailureKind.NOT_CONFIGURED),
                True,
                SourceHealth.CONFIG_ERROR,
                "not configured",
            ),
            (HubError(0, "connection reset"), True, SourceHealth.TRANSIENT_ERROR, "reached"),
            (HubError(429, "slow down"), True, SourceHealth.TRANSIENT_ERROR, "429"),
        ],
    )
    def test_a_hub_failure_maps_to_the_health_a_person_needs(self, error, signed_in, health, words):
        refusal = hub_refusal(error, signed_in=signed_in)
        assert classify(refusal)[0] is health and words in str(refusal)

    async def test_the_app_hub_raises_the_mapped_refusal(self, monkeypatch):
        async def refuse(*_a, **_k):
            raise HubError(403, "forbidden")

        monkeypatch.setattr(HubProxy, "call", staticmethod(refuse))
        monkeypatch.setattr(AppHub, "me", lambda self: ME)
        with pytest.raises(Exception) as caught:
            await AppHub().get("project", DESK, "helpdesk_conversations")
        assert classify(caught.value)[0] is SourceHealth.CONFIG_ERROR and "member" in str(caught.value)


class TestChoices:
    async def test_the_default_desk_is_offered(self, monkeypatch):
        from flow_sdk.app.actions.flow_message_action import HelpdeskTarget

        async def default():
            return HelpdeskTarget(DESK, None)

        async def none(_q):
            return []

        monkeypatch.setattr("flow_sdk.app.actions.flow_message_action._hub_default_helpdesk", default)
        monkeypatch.setattr("flow_sdk.builtin.helpdesk.Helpdesk.get_all", none)
        offered = await DataDriver.loaded("helpdesk").choices(_row(), "desk_project_id")
        assert offered and isinstance(offered[0], Choice) and offered[0].id == DESK
        assert await DataDriver.loaded("helpdesk").choices(_row(), "other") == []

    async def test_a_desk_this_login_is_not_on_is_flagged(self, monkeypatch):
        from flow_sdk.app.actions.flow_message_action import HelpdeskTarget

        async def default():
            return HelpdeskTarget(DESK, None)

        async def none(_q):
            return []

        async def walk(_type):
            return SimpleNamespace(rows=[{"id": "other", "helpdesk": {"enabled": True}}], complete=True)

        monkeypatch.setattr("flow_sdk.app.actions.flow_message_action._hub_default_helpdesk", default)
        monkeypatch.setattr("flow_sdk.builtin.helpdesk.Helpdesk.get_all", none)
        monkeypatch.setattr(HubProxy, "walk", walk)
        offered = await DataDriver.loaded("helpdesk").choices(_row(), "desk_project_id")
        assert "not on this desk" in offered[0].detail

    def test_a_picked_desk_is_accepted_and_read_by_its_id(self):
        driver = DataDriver.loaded("helpdesk")
        config = driver.cls.Config.validated({"desk_project_id": {"id": DESK, "name": "Flowpad Support"}})
        assert config.desk_project_id.id == DESK
        picked = SourceBinding(config={"desk_project_id": {"id": DESK, "name": "Flowpad Support"}})
        assert HelpdeskSource(picked, hub=_Hub()).desk == DESK


class TestReadingBackwards:
    """``narrow={"before": t}``: one page of what was sent strictly before ``t``, newest first, trimmed,
    with the desk cursor untouched."""

    @staticmethod
    def _desk():
        mine = [
            {
                **MSG,
                "id": f"m{n}",
                "created_date": f"2026-09-06T10:0{n}:00+00:00",
                "updated_date": f"2026-09-06T10:0{n}:00+00:00",
            }
            for n in (1, 2, 3)
        ]
        return _Desk(
            {TICKET: mine, OTHER: [OTHER_MSG]}, [{**POOL[0], "updated_at": "2026-09-06T10:03:00+00:00"}, OTHER_ROW]
        )

    async def test_only_older_newest_first_and_trimmed(self):
        from datetime import datetime  # noqa: PLC0415

        bound = datetime.fromisoformat("2026-09-06T10:03:00+00:00")
        async with HelpdeskSource(SourceBinding(config={"desk_project_id": DESK}), hub=self._desk()) as source:
            page = await source.fetch(None, page_size=10, narrow={"before": bound})
            assert [i.origin.key for i in page.items] == ["m2", "m1", OTHER_MSG["id"]]
            assert page.next_cursor is None and page.resume_cursor is None
            trimmed = await source.fetch(None, page_size=2, narrow={"before": bound})
            assert [i.origin.key for i in trimmed.items] == ["m2", "m1"]

    async def test_the_forward_read_is_unchanged(self):
        from datetime import datetime  # noqa: PLC0415

        desk = self._desk()
        async with HelpdeskSource(SourceBinding(config={"desk_project_id": DESK}), hub=desk) as source:
            before = await source.fetch(None)
            await source.fetch(None, narrow={"before": datetime.fromisoformat("2026-09-06T10:02:00+00:00")})
            after = await source.fetch(None)
        assert [i.origin.key for i in before.items] == [i.origin.key for i in after.items]
        assert before.resume_cursor == after.resume_cursor


class TestTwoDesksOneName:
    """A person may staff two desks that carry the same name: each still gets its own ticket source."""

    async def test_each_desk_gets_its_own_source(self, monkeypatch):
        import uuid  # noqa: PLC0415

        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

        name = f"Support {uuid.uuid4().hex[:6]}"
        first, second = str(uuid.uuid4()), str(uuid.uuid4())

        async def walk(_type):
            desk = {"enabled": True, "display_name": name}
            return SimpleNamespace(
                rows=[{"id": first, "helpdesk": desk}, {"id": second, "helpdesk": desk}], complete=True
            )

        monkeypatch.setattr(HubProxy, "walk", walk)
        assert await HelpdeskSource.ensure_sources() == 2
        for desk_id in (first, second):
            held = await DataSource.find_for_account("helpdesk", "desk_project_id", desk_id)
            assert held is not None, f"desk {desk_id} has no source: its staff would never get its tickets"
        assert await HelpdeskSource.ensure_sources() == 0

    async def test_a_desk_agents_source_does_not_stand_in_for_the_staffers_own(self, monkeypatch):
        import uuid  # noqa: PLC0415

        from flow_sdk.builtin.data_driver import DataDriver as Driver  # noqa: PLC0415
        from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

        desk_id = str(uuid.uuid4())
        driver = Driver.loaded("helpdesk")
        agent_owned = driver.create_source(
            driver.create_config(desk_project_id=desk_id),
            name=f"agent {desk_id[:6]}",
            owner=TypeId(f"agent-{uuid.uuid4()}"),
        )
        await agent_owned.save()

        async def walk(_type):
            return SimpleNamespace(
                rows=[{"id": desk_id, "helpdesk": {"enabled": True, "display_name": "Acme"}}], complete=True
            )

        import flow_sdk.stream_inbox.projection as projection  # noqa: PLC0415

        me = TypeId(f"user-{uuid.uuid4()}")

        async def default_owner():
            return me

        monkeypatch.setattr(HubProxy, "walk", walk)
        monkeypatch.setattr(projection, "default_owner", default_owner)  # the signed-in staffer, as in the app
        assert await HelpdeskSource.ensure_sources() == 1, "the staffer gets their own source beside the agent's"
        assert await HelpdeskSource.ensure_sources() == 0

        # Both sources read one ticket here; whichever stored a message first does not decide who a reply is from.
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
        from flow_sdk.stream_inbox.outbound import _from_the_sender, _reply_target  # noqa: PLC0415

        mine = await DataSource.find_for_account("helpdesk", "desk_project_id", desk_id, owner=me)
        asked = SimpleNamespace(name="", thread_key="t-1", external_id="m-1", author_external_id="dana", origin_namespace="")
        agent = SimpleNamespace(typeid=agent_owned.owner)
        for stored_by in (agent_owned, mine):
            target = _reply_target(stored_by, asked, "helpdesk")
            assert (await _from_the_sender(target, None)).source.id == mine.id, "a person's words, never the agent's"
            assert (await _from_the_sender(target, agent)).source.id == agent_owned.id

        # The hub says what the desk calls its agent; that name stays on the agent's own copy.
        said = SimpleNamespace(author_external_id="identity-1", author_display="Acme's assistant")
        assert (await projection._sender_for(said, agent_owned, "helpdesk", ours=True))[1] == "Acme's assistant"


async def test_a_message_the_requester_did_not_write_is_the_teams():
    staff = {**MSG, "id": str(uuid.uuid4()), "sender_id": ME, "updated_date": "2026-09-06T10:05:00+00:00"}
    source = HelpdeskSource(SourceBinding(config={"desk_project_id": DESK}), hub=_Hub(pool=POOL, messages=[MSG, staff]))
    async with source:
        page = await source.fetch()
    assert [HelpdeskSource.team_author(item.data) for item in page.items] == [False, True]
