"""Truth-table test for the stream inbox unread rule (``flow_sdk.stream_inbox.project_unread``).

Table-driven over the SHARED fixture ``tests/fixtures/stream_inbox_unread_truth_table.json``.
The backend owns unread: this pins both the badge count (``expected``) and each
conversation's ``is_unread`` flag (``facets.isUnread``) from one rule, and the frontend
vitest over the same file pins that rows render that flag instead of recomputing it.
Pure: plain namespaces in, a projection out; no DB, no mocks. The last tests give the rule what a
recount gives it, rows read from a SQLite file.
"""

import json
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import DeliveryStatus, FlowMessage
from flow_sdk.db.drivers.db_driver import DBConfig
from flow_sdk.db.drivers.query import QueryFilter
from flow_sdk.db.drivers.sqlite.connection import EntitySchema
from flow_sdk.db.drivers.sqlite.sqlite_driver import SQLiteDBDriver
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.data_spec.chat_room_spec import ChatRoom
from flow_sdk.schema.data_spec.guest_message_spec import TicketEventRef
from flow_sdk.schema.data_spec.message_sender_spec import MessageSender
from flow_sdk.stream_inbox import project_unread
from flow_sdk.stream_inbox._rows import ConversationRow, MessageRow

FIXTURE = Path(__file__).parent.parent / "fixtures" / "stream_inbox_unread_truth_table.json"
TABLE = json.loads(FIXTURE.read_text())


def _dt(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def _conversation(row: dict) -> Conversation:
    # The REAL entity, no DB — message-ref parsing (message_refs) and the
    # archive auto-revive rule (is_archived) are Conversation behavior, so the
    # truth table exercises them where they live.
    pointers = [{"typeid": f"flow_message-{p['fm']}", "ts": p["ts"]} for p in row.get("pointers", [])]
    return Conversation(
        id=row["id"],
        owner=TypeId(row["owner"]) if row.get("owner") else None,
        archived_at=_dt(row.get("archived_at")),
        channel=row.get("channel"),
        room=ChatRoom(channel="slack", address=row["room"]) if row.get("room") else None,
        message_ids=json.dumps(pointers) if pointers else None,
    )


def _message(mid: str, row: dict) -> SimpleNamespace:
    return SimpleNamespace(
        id=mid,
        is_read=bool(row.get("is_read")),
        sender=MessageSender.from_wire(row.get("sender_id") or ""),
        is_draft=bool(row.get("is_draft")),
        kind=row.get("kind", "user"),
        ticket_event=TicketEventRef.from_hub(row.get("ticket_event")),
        mentions=row.get("mentions") or [],
    )


def _trusts(sender) -> bool:
    return (sender.id or sender.address) in TABLE["viewer"]["trusted"]


def _invitation(row: dict) -> SimpleNamespace:
    return SimpleNamespace(
        id=row["id"],
        accepted=row.get("accepted"),
        recipient_email=row.get("recipient_email"),
        expiration_at=_dt(row.get("expiration_at")),
        target_url_path=row.get("target_url_path"),
        target_type=row.get("target_type"),
        target_id=row.get("target_id"),
    )


@pytest.mark.parametrize("case", TABLE["cases"], ids=[c["name"] for c in TABLE["cases"]])
def test_unread_truth_table(case):
    viewer = TABLE["viewer"]
    projection = project_unread(
        conversations=[_conversation(c) for c in case["conversations"]],
        fm_by_id={mid: _message(mid, m) for mid, m in case["messages"].items()},
        invitations=[_invitation(i) for i in case["invitations"]],
        self_ids={viewer["cloud_user_id"], viewer["local_user_id"]},
        viewer_email=viewer["email"],
        now=_dt(TABLE["now"]),
        stream_inbox_owner=TypeId(case["stream_inbox_owner"]) if case.get("stream_inbox_owner") else None,
        trusts=_trusts,
    )
    assert projection.total == case["expected"], case["name"]
    facets = case.get("facets")
    if facets:
        assert projection.by_conversation[facets["conversation"]] is facets["isUnread"], case["name"]
        # The per-conversation COUNT (a Vibe help task's badge) — > 0 exactly when the flag is set.
        assert projection.counts[facets["conversation"]] == facets["unreadCount"], case["name"]
        assert (projection.counts[facets["conversation"]] > 0) is facets["isUnread"], case["name"]
        # The message the Messages "needs you" list holds the conversation for; "" is not on it.
        assert projection.needing_you[facets["conversation"]] == facets["needsYou"], case["name"]


def test_an_invite_the_viewer_already_joined_does_not_keep_the_row_unread():
    """Prod shape: the viewer joined (approved member) and replied, but the hub left the
    invitation ``accepted=False`` — opening the conversation must still clear unread."""
    viewer = TABLE["viewer"]
    conv = Conversation(
        id="conv-joined",
        members=[
            {
                "type": "user",
                "id": viewer["cloud_user_id"],
                "user_id": viewer["cloud_user_id"],
                "email": viewer["email"],
                "status": "approved",
                "roles": ["reader"],
            }
        ],
        message_ids=json.dumps(
            [
                {"typeid": "flow_message-m-theirs", "ts": "2026-07-15T10:00:00+00:00"},
                {"typeid": "flow_message-m-mine", "ts": "2026-07-15T11:00:00+00:00"},
            ]
        ),
    )
    projection = project_unread(
        conversations=[conv],
        fm_by_id={
            "m-theirs": _message("m-theirs", {"is_read": True, "sender_id": "user:someone-else"}),
            "m-mine": _message("m-mine", {"is_read": True, "sender_id": f"user:{viewer['cloud_user_id']}"}),
        },
        invitations=[
            _invitation(
                {
                    "id": "inv-1",
                    "accepted": False,
                    "recipient_email": viewer["email"],
                    "target_url_path": "/conversation/conv-joined",
                }
            )
        ],
        self_ids={viewer["cloud_user_id"], viewer["local_user_id"]},
        viewer_email=viewer["email"],
        now=_dt(TABLE["now"]),
    )
    assert projection.counts["conv-joined"] == 0
    assert projection.by_conversation["conv-joined"] is False


def _project(case, fm_by_id, conversations=None):
    viewer = TABLE["viewer"]
    return project_unread(
        conversations=conversations or [_conversation(c) for c in case["conversations"]],
        fm_by_id=fm_by_id,
        invitations=[_invitation(i) for i in case["invitations"]],
        self_ids={viewer["cloud_user_id"], viewer["local_user_id"]},
        viewer_email=viewer["email"],
        now=_dt(TABLE["now"]),
        stream_inbox_owner=TypeId(case["stream_inbox_owner"]) if case.get("stream_inbox_owner") else None,
        trusts=_trusts,
    )


def _reader(messages: dict):
    """``fetch(ids)`` over a dict, recording every id asked for."""
    asked: list = []

    async def fetch(ids):
        asked.extend(ids)
        return [messages[i] for i in ids if i in messages]

    return fetch, asked


@pytest.mark.parametrize("case", TABLE["cases"], ids=[c["name"] for c in TABLE["cases"]])
async def test_reading_only_what_the_rule_walks_projects_the_same(case):
    # The recompute no longer loads every message: it reads, window by window, the ones the rule
    # walks. Over every truth-table case the projection must be the one the full load gives.
    from flow_sdk.stream_inbox import _messages_the_formula_reads

    viewer = TABLE["viewer"]
    messages = {mid: _message(mid, m) for mid, m in case["messages"].items()}
    fetch, _asked = _reader(messages)
    read = await _messages_the_formula_reads(
        [_conversation(c) for c in case["conversations"]], {viewer["cloud_user_id"], viewer["local_user_id"]}, fetch
    )
    full, lazy = _project(case, messages), _project(case, read)
    assert lazy == full, case["name"]


async def test_a_read_conversation_costs_one_message_and_an_unread_streak_only_its_length():
    from flow_sdk.stream_inbox import _messages_the_formula_reads

    them = "user-00000000-0000-4000-8000-0000000000aa"
    pointers = lambda prefix, n: [{"fm": f"{prefix}{i}", "ts": f"2026-01-01T00:{i:02d}:00Z"} for i in range(n)]  # noqa: E731
    quiet = _conversation({"id": "quiet", "pointers": pointers("q", 40)})
    streak = _conversation({"id": "streak", "pointers": pointers("s", 40)})
    messages = {f"q{i}": _message(f"q{i}", {"is_read": True, "sender_id": them}) for i in range(40)}
    # The 5 newest of "streak" are unread, the rest read.
    messages.update({f"s{i}": _message(f"s{i}", {"is_read": i < 35, "sender_id": them}) for i in range(40)})
    fetch, asked = _reader(messages)
    read = await _messages_the_formula_reads([quiet, streak], {"user-self"}, fetch)
    assert [i for i in asked if i.startswith("q")] == ["q39"], "a read conversation: its newest message only"
    assert {i for i in asked if i.startswith("s")} >= {f"s{i}" for i in range(34, 40)}, (
        "the streak and the read one ending it"
    )
    assert len([i for i in asked if i.startswith("s")]) <= 8, "windows of 1, 2, 4: never the whole conversation"
    assert len(read) < len(messages)


@pytest_asyncio.fixture
async def store(tmp_path):
    driver = SQLiteDBDriver(DBConfig(database=str(tmp_path / "rows.db")))
    await driver.open()
    yield driver
    await driver.close()


async def _stored(store, row_class) -> list:
    return [row_class(row) for row in await store.get_all_rows(row_class.entity.get_type(), row_class.fields)]


@pytest.mark.parametrize("case", TABLE["cases"], ids=[c["name"] for c in TABLE["cases"]])
async def test_stored_rows_project_the_same(case, store):
    for row in case["conversations"]:
        await store.save(_conversation(row))
    for mid, row in case["messages"].items():
        status = {"delivery_status": DeliveryStatus.DRAFT.value} if row.get("is_draft") else {}
        event = TicketEventRef.from_hub(row.get("ticket_event"))
        read, sender = bool(row.get("is_read")), row.get("sender_id")
        tags = {"mentions": row.get("mentions") or []}
        await store.save(FlowMessage(id=mid, text="", is_read=read, sender_id=sender, ticket_event=event, **tags, **status))

    entities = _project(case, {mid: _message(mid, m) for mid, m in case["messages"].items()})
    stored = _project(case, {m.id: m for m in await _stored(store, MessageRow)}, await _stored(store, ConversationRow))

    assert stored.total == case["expected"]
    assert stored == entities


ME = str(uuid.uuid4())
POINTERS = json.dumps([{"typeid": f"flow_message-{ME}", "ts": "2026-07-15T10:00:00Z"}])
#: Bodies as any earlier version may have left them, and what the rule reads of each.
STORED = {
    ConversationRow: (
        ("message_refs_newest_first", "latest_message_ref", "is_archived", "is_listed", "members"),
        [
            {},
            {"message_ids": "{broken", "archived_at": "2026-07-15 10:00:00"},
            {"message_ids": POINTERS, "archived_at": "2026-07-15T10:00:00Z"},
            {"message_ids": POINTERS, "archived_at": "2026-07-15T09:59:59Z", "blocked": True},
            {"members": [{"user_email": " Me@X.test", "status": "approved"}, {"id": ME, "status": "pending"}]},
        ],
    ),
    MessageRow: (
        ("is_draft", "sender", "ticket_event", "tags", "mentions"),
        [
            {},
            *({"sender_id": wire} for wire in (ME, f"agent:{ME}", "email:a@x.test", "email:unknown", "12345", " ")),
            {"sender_id": ME, "sender": {"kind": "agent", "id": ME}},
            {"sender_id": ME, "sender": {"kind": "user", "id": "somebody"}},
            {"ticket_event": {"event": "viewed", "by": "desk"}, "tags": ["Meeting Notes", "a.b"]},
            {"delivery_status": "draft", "tags": "a.b, c", "mentions": [ME]},
        ],
    ),
}


@pytest.mark.parametrize("row_class", STORED, ids=lambda c: c.__name__)
async def test_what_loading_an_entity_changes_the_row_changes_too(row_class, store):
    names, bodies = STORED[row_class]
    kind = row_class.entity.get_type()
    async with store._session_ctx() as session:
        for body in bodies:
            session.add(EntitySchema(id=str(uuid.uuid4()), type=kind, data=json.dumps({"text": "", **body})))

    entities = {entity.id: entity for entity in await store.get_all(QueryFilter(type=kind))}
    rows = await _stored(store, row_class)

    assert len(rows) == len(entities) == len(bodies)
    for row in rows:
        for name in names:
            ours, theirs = getattr(row, name), getattr(entities[row.id], name)
            assert (ours() if callable(ours) else ours) == (theirs() if callable(theirs) else theirs), name
