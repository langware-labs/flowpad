"""A project's stakeholders: rooms and trusted people attached to it, kept on this machine, and the one
address book that lists people and rooms with the project's own first."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.app.actions import address_book_action as book
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.user import User
from flow_sdk.schema.data_spec.chat_room_spec import ChatRoom
from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile


async def _project(tmp_path, name):
    root = tmp_path / name
    root.mkdir()
    return await Project(id=mint_uuid(), name=f"{name}-{mint_uuid()}", fs_storage_mount_path=str(root)).save()


async def _contact(channel, name, trusted):
    address = f"U{mint_uuid()}"
    contact = await User.upsert_contact(name=name, profile=ContactProfile(channel=channel, address=address, name=name))
    return await contact.set_trusted(trusted), address


async def _book(monkeypatch, **query):
    monkeypatch.setattr(book, "_query", lambda key: str(query.get(key, "")))
    monkeypatch.setattr(book, "_hub_roster", lambda _id: asyncio.sleep(0, result=query.get("roster", [])))
    return (await book.contacts()).model_dump()["data"]["contacts"]


async def test_attach_needs_trust_and_stays_on_this_machine(tmp_path):
    ch = f"ch-{mint_uuid()}"
    one, two = await _project(tmp_path, "one"), await _project(tmp_path, "two")
    (_, stranger), (_, friend) = await _contact(ch, "Stranger", False), await _contact(ch, "Friend", True)

    with pytest.raises(PermissionError):
        await one.set_stakeholder("person", ch, stranger)
    await asyncio.gather(one.set_stakeholder("person", ch, friend), one.set_stakeholder("room", ch, "C1", "#dev"))
    await one.set_stakeholder("room", ch, "c1")  # the same room, again: nothing added
    await two.set_stakeholder("room", ch, "C1", "#dev")  # one room, two projects
    held = (await Project.get_one({"id": one.id})).stakeholders
    assert [r.name for r in held.rooms] == ["#dev"] and [p.name for p in held.profiles] == ["Friend"]

    assert "stakeholders" not in one._hub_body(), "never sent to the hub"
    files = [f for f in (tmp_path / "one").rglob("*") if f.is_file()]
    assert not any("C1" in f.read_text(errors="ignore") for f in files), "never in the project's files"

    await one.set_stakeholder("room", ch, "C1", attached=False)
    assert not (await Project.get_one({"id": one.id})).stakeholders.rooms
    assert (await Project.get_one({"id": two.id})).stakeholders.rooms, "detaching here leaves the other project"


async def test_the_address_book_lists_people_and_rooms_the_project_first(tmp_path, monkeypatch):
    ch = f"ch-{mint_uuid()}"
    project = await _project(tmp_path, "acme")
    (_, friend), _other = await _contact(ch, "Zed Friend", True), await _contact(ch, "Abe Other", False)
    member = await User.upsert_contact(email=f"m-{mint_uuid()}@example.test", name="Mem Ber")
    await project.set_stakeholder("person", ch, friend)
    await project.set_stakeholder("room", ch, "C-DEV", "#acme-dev")
    await Conversation(id=mint_uuid(), title="t", channel=ch, room=ChatRoom(channel=ch, address="C-OLD", name="#old")).save()

    entries = await _book(monkeypatch, project=str(project.id), roster=[{"email": member.email}])
    mine = [(e["name"], e["project"]) for e in entries if e["project"]]
    assert mine == [("Mem Ber", "member"), ("#acme-dev", "stakeholder"), ("Zed Friend", "stakeholder")]
    assert [e["project"] for e in entries[:3]] == ["member", "stakeholder", "stakeholder"], "the project's own come first"
    by_name = {e["name"]: e for e in entries}
    assert by_name["Zed Friend"]["profiles"][0]["address"] == friend and by_name["Zed Friend"]["trusted"]
    assert by_name["#old"]["has_conversation"] and not by_name["#acme-dev"]["has_conversation"]
    assert by_name["#acme-dev"]["projects"][0]["id"] == str(project.id)

    found = await _book(monkeypatch, text="acme-dev")
    assert [(e["kind"], e["channel"], e["address"]) for e in found] == [("room", ch, "C-DEV")]
    assert [e["name"] for e in await _book(monkeypatch, text=friend.lower())] == ["Zed Friend"], "found by a profile's address"


async def test_a_room_with_no_conversation_gets_one_from_its_first_message(tmp_path, monkeypatch):
    from flow_sdk.builtin.data_driver import DataDriver
    from flow_sdk.builtin.data_source import DataSource

    ch = f"ch-{mint_uuid()}"
    room = ChatRoom(channel=ch, address="C-NEW", name="#launch")
    project = await _project(tmp_path, "launch")
    await DataSource(name=f"s-{mint_uuid()}", provider="rss", config={"feed_url": "https://example.test/f"}, channel=ch).save()
    landed = await Conversation(id=mint_uuid(), title="t", channel=ch).save()
    sent = []

    async def start(self, *, to, body, **_):  # the source's own "send, then name the conversation it landed in"
        sent.append((to, body))
        return landed

    monkeypatch.setattr(DataSource, "start", start)
    monkeypatch.setattr(DataDriver, "loaded", classmethod(lambda cls, name: SimpleNamespace(sends=True, cls=SimpleNamespace(rooms=lambda: []))))
    conversation = await Conversation.start_in_room(room, "Kickoff on Monday", project_id=str(project.id))
    assert sent == [("C-NEW", "Kickoff on Monday")] and str(conversation.id) == str(landed.id)
    assert conversation.room.name == "#launch" and conversation.project_id == str(project.id)
    with pytest.raises(ValueError):
        await Conversation.start_in_room(room, "again")  # the room IS that conversation now
    assert len(sent) == 1
    assert (await _book(monkeypatch, text="#launch"))[0]["has_conversation"]
