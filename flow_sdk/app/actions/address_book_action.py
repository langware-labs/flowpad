"""Address-book actions: the user's own contacts.

* ``POST /api/v1/graph/contact-add`` — the user adds a contact (optionally trusted).
* ``POST /api/v1/graph/user/<id>/trust`` / ``add-profile`` / ``remove-profile`` — the user trusts a contact, or adds
  and removes an account of theirs.
* ``POST /api/v1/graph/user/<id>/match`` — the user answers the matcher: Match (``accept``) or Not them.
* ``GET  /api/v1/graph/user/<id>/conversations`` / ``graph/conversations-with`` — where the user and a person talk.
"""
from __future__ import annotations

import asyncio

from flow_sdk.actions import action
from flow_sdk.app.actions.flow_message_action import _truthy
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.project import Project, _hub_roster
from flow_sdk.builtin.user import User
from flow_sdk.contacts.identity import participant_keys
from flow_sdk.contacts.talks import conversations_with
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.address_book_spec import AddressBookPerson, AddressBookRoom
from flow_sdk.schema.data_spec.chat_room_spec import ChatRoom
from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile, fold_address

async def _body() -> dict:
    info = get_current_request_info()
    body = await info.get_post_data() if info is not None else None
    return body if isinstance(body, dict) else {}


def _text(body: dict, key: str) -> str:
    value = body.get(key)
    return value.strip() if isinstance(value, str) else ""


@action.post(action_name="contact-add", types=None)
async def contact_add() -> ApiResponse:
    """The user adds a contact: a name with a profile (``channel`` + ``address``), an ``email`` or a hub
    ``user_id``. ``trusted: true`` also trusts them — the participants line's "Trust" on somebody new."""
    body = await _body()
    channel, address = _text(body, "channel"), _text(body, "address")
    profile = ContactProfile(channel=channel, address=address, name=_text(body, "name") or None) if channel and address else None
    contact = await User.upsert_contact(user_id=_text(body, "user_id") or None, email=_text(body, "email") or None,
                                        name=_text(body, "name") or None, profile=profile)
    if contact is None:
        return ApiFailResponse(message="A contact needs an address, an email or a user id.", status_code=400)
    if body.get("trusted") is True:  # what was held from them runs
        contact = await contact.set_trusted(True)
        await contact.refresh_shown(set(contact.person_keys))
    else:
        await contact.accounts_added(contact.profiles)
    return ApiSuccessResponse(data=contact.model_dump(mode="json"))


@action.post(action_name="trust", types=["user"])
async def user_trust(self: User) -> ApiResponse:
    """The user trusts this contact, or stops (``trusted``). Trusting runs the messages held from them."""
    trusted = (await _body()).get("trusted")
    if not isinstance(trusted, bool):
        return ApiFailResponse(message="trusted must be true or false.", status_code=400)
    return ApiSuccessResponse(data=(await self.set_trusted(trusted)).model_dump(mode="json"))


@action.post(action_name="match", types=["user"])
async def user_match(self: User) -> ApiResponse:
    """The user answers the matcher's question on this contact: ``accept`` (Match) moves it onto its candidate,
    else (Not them) the candidate is never suggested again. Answers the contact the sender now is."""
    from flow_sdk.contacts.match import accept, refuse  # noqa: PLC0415

    answer = (await _body()).get("accept")
    if not isinstance(answer, bool):
        return ApiFailResponse(message="accept must be true or false.", status_code=400)
    if not self.match_candidate:
        return ApiFailResponse(message="This contact has no match to answer.", status_code=409)
    if not answer:
        return ApiSuccessResponse(data=(await refuse(self)).model_dump(mode="json"))
    target = await User.get_by_id(self.match_candidate)
    if target is None:
        await refuse(self)
        return ApiFailResponse(message="The matched contact is gone.", status_code=409)
    return ApiSuccessResponse(data=(await accept(self, target)).model_dump(mode="json"))


@action.post(action_name="block", types=["user"])
async def user_block(self: User) -> ApiResponse:
    """The user blocks this contact, or stops (``blocked``)."""
    blocked = (await _body()).get("blocked")
    if not isinstance(blocked, bool):
        return ApiFailResponse(message="blocked must be true or false.", status_code=400)
    return ApiSuccessResponse(data=(await self.set_blocked(blocked)).model_dump(mode="json"))


@action.post(action_name="add-profile", types=["user"])
async def user_add_profile(self: User) -> ApiResponse:
    """The user adds a way to reach this contact: ``channel`` and ``address``."""
    body = await _body()
    try:
        contact = await self.add_profile(_text(body, "channel"), _text(body, "address"), _text(body, "name") or None)
    except ValueError as error:
        return ApiFailResponse(message=str(error), status_code=400)
    return ApiSuccessResponse(data=contact.model_dump(mode="json"))


@action.post(action_name="remove-profile", types=["user"])
async def user_remove_profile(self: User) -> ApiResponse:
    """The user takes an account (``channel`` and ``address``) off this contact, or off their own profile."""
    body = await _body()
    contact = await self.remove_profile(_text(body, "channel"), _text(body, "address"))
    return ApiSuccessResponse(data=contact.model_dump(mode="json"))


def _limit() -> int | None:
    asked = _query("limit")
    return int(asked) if asked.isdigit() and int(asked) else None


@action.get(action_name="conversations", types=["user"])
async def user_conversations(self: User) -> ApiResponse:
    """Where the user and this contact talk, on every channel, newest first (``?limit=``)."""
    return ApiSuccessResponse(data=[c.model_dump(mode="json") for c in await self.conversations(_limit())])


@action.get(action_name="conversations-with", types=None)
async def person_conversations() -> ApiResponse:
    """``conversations``, for somebody who is no contact: ``?channel=&address=``, ``?email=`` or ``?user_id=``."""
    keys = participant_keys({k: _query(k) for k in ("channel", "address", "email", "user_id")})
    return ApiSuccessResponse(data=[c.model_dump(mode="json") for c in await conversations_with(keys, _limit())])


# ── the unified address book: people and rooms, a project's own first ─────────────────────────────

def _query(key: str) -> str:
    info = get_current_request_info()
    return str(info.request.query_params.get(key) or "").strip() if info is not None else ""


def _held_as(kind: str, entry) -> tuple[str, str, str]:
    """What a stakeholder is found by: this one account, or room, on its channel."""
    return kind, entry.channel, fold_address(entry.address)


def _holders(projects: list[Project]) -> dict[tuple[str, str, str], list[dict]]:
    """Which projects hold each stakeholder, by ``_held_as``."""
    holders: dict[tuple[str, str, str], list[dict]] = {}
    for project in projects:
        ref = {"id": str(project.id), "name": project.name}
        for kind, held in (("room", project.stakeholders.rooms), ("person", project.stakeholders.profiles)):
            for entry in held:
                holders.setdefault(_held_as(kind, entry), []).append(ref)
    return holders


def _attached(holders: dict, kind: str, entries) -> list[dict]:
    """The projects that hold any of ``entries`` (profiles or one room) as a stakeholder."""
    return list({ref["id"]: ref for e in entries for ref in holders.get(_held_as(kind, e), ())}.values())


def _standing(entry: dict, project_id: str, roster: set[str]) -> str | None:
    """What ``entry`` is to the project: a ``member``, a ``stakeholder``, or nothing."""
    if roster & participant_keys(entry):
        return "member"
    return "stakeholder" if any(p["id"] == project_id for p in entry["projects"]) else None


async def _people(holders: dict) -> list[dict]:
    """Every contact: one row is one person (``User.upsert_contact`` folds the others)."""
    rows = await User.get_all({}) or []
    me = {key for u in rows if u.is_local for key in u.person_keys}
    return [{
        "kind": "person", "id": str(u.id), "name": u.name, "email": u.email, "user_id": u.user_id,
        "trusted": u.trusted, "profiles": u.profiles, "projects": _attached(holders, "person", u.profiles),
    } for u in rows if not u.system and me.isdisjoint(u.person_keys)]


async def _known_rooms(projects: list[Project]) -> list[tuple[ChatRoom, str | None]]:
    """The rooms known here, each with its conversation if it has one: held by a conversation or attached to a project."""
    held = [(c.room, str(c.id)) for c in await Conversation.in_rooms()]
    return held + [(room, None) for project in projects for room in project.stakeholders.rooms]


async def _discovered_rooms(channel: str = "") -> list[tuple[ChatRoom, None]]:
    """The rooms every usable account (of ``channel``, when given) can post in — asked of the channels, so they may have no conversation yet."""
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

    sources = await DataSource.posting_to_rooms(channel)
    return [(room, None) for listed in await asyncio.gather(*(s.rooms() for s in sources)) for room in listed]


def _room_entries(holders: dict, seen: list[tuple[ChatRoom, str | None]]) -> list[dict]:
    """One entry a room, the first name and conversation seen for it."""
    found: dict[tuple[str, str], dict] = {}
    for room, conversation_id in seen:
        entry = found.setdefault((room.channel, fold_address(room.address)), {
            "kind": "room", "name": None, "channel": room.channel, "address": room.address, "conversation_id": None,
            "projects": _attached(holders, "room", [room])})
        entry["name"] = entry["name"] or room.name
        entry["conversation_id"] = entry["conversation_id"] or conversation_id
    return list(found.values())


def _matches(entry: dict, text: str) -> bool:
    words = [entry.get(k) for k in ("name", "email", "user_id", "address")]
    words += [v for p in entry.get("profiles") or [] for v in (p.address, p.name)]
    return any(text in str(w or "").lower() for w in words)


@action.get(action_name="contacts", types=None)
async def contacts() -> ApiResponse:
    """GET /api/v1/graph/contacts — the address book: people (with their profiles) and rooms.

    ``?project=<id>`` says what each is to that project (``project``: ``member`` / ``stakeholder``) and
    lists those first. ``?text=`` keeps the entries naming it (an exact email or hub id wins outright).
    ``?discover=1`` also asks every channel for its rooms with no conversation yet; a search that finds
    nothing asks them by itself. ``?channel=`` narrows the asking to one channel. ``?kind=room`` lists the rooms only."""
    project_id, text, discover = _query("project"), _query("text").lower(), _truthy(_query("discover"))
    projects = await Project.holding_stakeholders()
    holders = _holders(projects)

    async def people() -> list[dict]:
        return await _people(holders) if _query("kind") != "room" else []

    async def roster_of() -> set[str]:
        return {key for m in await _hub_roster(project_id) for key in participant_keys(m)} if project_id else set()

    async def none() -> list:
        return []

    persons, known, listed, roster = await asyncio.gather(
        people(), _known_rooms(projects), _discovered_rooms(_query("channel")) if discover else none(), roster_of())
    entries = persons + _room_entries(holders, known + listed)
    if text:
        exact = [e for e in entries if text in (str(e.get("email") or ""), str(e.get("user_id") or "").lower())]
        kept = exact or [e for e in entries if _matches(e, text)]
        if not kept and not discover:
            kept = [e for e in _room_entries(holders, known + await _discovered_rooms()) if _matches(e, text)]
        entries = kept
    for entry in entries:
        entry["project"] = _standing(entry, project_id, roster) if project_id else None
    entries.sort(key=lambda e: (("member", "stakeholder", None).index(e["project"]), str(e.get("name") or "").lower()))
    shaped = [(AddressBookRoom if e["kind"] == "room" else AddressBookPerson)(**e) for e in entries]
    return ApiSuccessResponse(data={"contacts": [e.model_dump(mode="json") for e in shaped]})


@action.get(action_name="stakeholders", types=["project"])
async def project_stakeholders(self: Project) -> ApiResponse:
    """The rooms and people attached to this project (kept on this machine only)."""
    return ApiSuccessResponse(data=self.stakeholders.model_dump(mode="json"))


async def _set_stakeholder(project: Project, attached: bool) -> ApiResponse:
    body = await _body()
    try:
        await project.set_stakeholder(_text(body, "kind"), _text(body, "channel"), _text(body, "address"),
                                      _text(body, "name") or None, attached=attached)
    except PermissionError as error:
        return ApiFailResponse(message=str(error), status_code=409, data={"error_code": "UNTRUSTED"})
    except ValueError as error:
        return ApiFailResponse(message=str(error), status_code=400)
    return ApiSuccessResponse(data=project.stakeholders.model_dump(mode="json"))


@action.post(action_name="stakeholders-attach", types=["project"])
async def project_stakeholders_attach(self: Project) -> ApiResponse:
    """Attach ``{kind: room|person, channel, address, name?}`` to this project. A person must be trusted."""
    return await _set_stakeholder(self, True)


@action.post(action_name="stakeholders-detach", types=["project"])
async def project_stakeholders_detach(self: Project) -> ApiResponse:
    return await _set_stakeholder(self, False)


@action.post(action_name="start-in-room", types=None)
async def start_in_room() -> ApiResponse:
    """Open the conversation of a room that has none: ``{channel, address, name?, text, project_id?}``.
    Posts ``text`` to the room and answers the new conversation."""
    body = await _body()
    channel, address, text = _text(body, "channel"), _text(body, "address"), _text(body, "text")
    if not (channel and address and text):
        return ApiFailResponse(message="A room (channel and address) and a first message are needed.", status_code=400)
    try:
        conversation = await Conversation.start_in_room(
            ChatRoom(channel=channel, address=address, name=_text(body, "name") or None), text,
            project_id=_text(body, "project_id") or None)
    except (ValueError, RuntimeError, NotImplementedError) as error:
        return ApiFailResponse(message=str(error), status_code=409)
    return ApiSuccessResponse(data=conversation.model_dump(mode="json"))


@action.post(action_name="start-with-person", types=None)
async def start_with_person() -> ApiResponse:
    """Open a conversation with somebody on a channel: ``{channel, address, text, project_id?, source_id?, subject?}``.
    Writes ``text`` to them through that channel (from the account ``source_id``) and answers the new conversation."""
    body = await _body()
    channel, address, text = _text(body, "channel"), _text(body, "address"), _text(body, "text")
    if not (channel and address and text):
        return ApiFailResponse(message="A channel, an address and a first message are needed.", status_code=400)
    try:
        conversation = await Conversation.start_with_person(
            channel, address, text, project_id=_text(body, "project_id") or None,
            source_id=_text(body, "source_id"), subject=_text(body, "subject"))
    except (ValueError, RuntimeError, NotImplementedError) as error:
        return ApiFailResponse(message=str(error), status_code=409)
    return ApiSuccessResponse(data=conversation.model_dump(mode="json"))
