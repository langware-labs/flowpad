"""Calendar sources: what the family promises whatever the provider, and the sign-in of a source read through a
scope group of its provider.

* A pass lists the window whole, so what it no longer lists leaves Flowpad — and a failed pass removes nothing.
* A calendar is its person's: never saved in a project, never a message in the stream inbox.
* A scope group (Google's ``calendar``) has its own sign-in: checked by its own token, never by the provider's main one.
* A source no project holds has a setup of its own: its sign-in, then its Verify.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from flow_sdk.app.actions.source_setup_action import setup_action, setup_run_action
from flow_sdk.builtin import data_source, project_setup
from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import DataSource, SourceStatus
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.core.oauth import hub_oauth, provider_probe, provider_registry
from flow_sdk.dependencies.declared import dependencies_of_auth
from flow_sdk.ingest import poller
from flow_sdk.ingest.envelope_lift import CALENDAR_KIND
from flow_sdk.ingest.sync import sync_source
from flow_sdk.responses.response import ApiSuccessResponse
from flow_sdk.schema.data_spec.connection_need_spec import ConnectionRef
from flow_sdk.schema.data_spec.data_driver_spec import DataDriverSpec
from flow_sdk.sources.base import CollectionSource
from flow_sdk.sources.capabilities import Arrival, Seen
from flow_sdk.sources.errors import Rejected, SignInRefused, SourceUnavailable
from flow_sdk.sources.families import EventChannel
from flow_sdk.sources.protocols import EntryAnswering, Verdict
from flow_sdk.sources.testing.capabilities import no_event_capabilities
from flow_sdk.sources.values.items import CalendarAnswer, CalendarEntryData, SourceItemSpec
from flow_sdk.stream_inbox.projection import is_message

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.timeout(30),  # do not increase timeout without approval
    pytest.mark.usefixtures("fresh_user_scope"),
]

PROVIDER = "calendar-test"


class _Calendar(EventChannel, CollectionSource):
    """A calendar held in memory: ``entries`` maps a key to its title and start."""

    provider = PROVIDER
    capabilities = no_event_capabilities(arrival={Arrival.POLL}, deletes=Seen.POLL, verify=True)
    entries: dict = {}
    down = False

    async def _scan(self, query):
        if type(self).down:
            raise SourceUnavailable("the provider is down")
        return sorted(type(self).entries.items())

    async def _lookup(self, key):
        return type(self).entries.get(key)

    def _item(self, key, raw):
        title, start = raw
        data = CalendarEntryData(title=title, start=start, end=start + timedelta(hours=1))
        return SourceItemSpec(origin=self.origin(key), data=data)

    async def verify(self) -> Verdict:
        return Verdict(ready=True)


def _driver(cls=_Calendar, **auth) -> None:
    raw = {"schema": 1, "name": PROVIDER, "reflect": ["record"], **({"dependencies": dependencies_of_auth(auth)} if auth else {})}
    DataDriver.register(DataDriver.for_class(cls, DataDriverSpec.model_validate(raw), kind="datasource.calendar.test"))


@pytest.fixture
async def project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    row = Project(name="Calendar project", fs_storage_mount_path=str(root))
    await row.save()
    return row


@pytest.fixture
def calendar():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _Calendar.entries = {"past": ("Retro", now - timedelta(days=20)), "soon": ("Review", now), "far": ("Offsite", now + timedelta(days=60))}
    _Calendar.down = False
    _driver()
    return _Calendar


async def _source(**fields) -> DataSource:
    tag = uuid.uuid4().hex[:8]
    source = DataSource(**{"name": f"cal {tag}", "account_key": f"a-{tag}", "provider": PROVIDER, "status": "active", **fields})
    await source.save()
    return source


async def _stored(source: DataSource) -> dict[str, SourceItem]:
    rows = await SourceItem.get_all({"data_source_id": source.id})
    return {str(r.external_id): r for r in rows}


# ── the family ───────────────────────────────────────────────────────────────


async def test_the_whole_window_is_stored_as_calendar_entries_never_as_messages(calendar):
    source = await _source(window_days=1)
    await sync_source(source)
    rows = await _stored(source)
    assert sorted(rows) == ["far", "past", "soon"], "the family's window, never the row's since-last-pull floor"
    assert {r.kind for r in rows.values()} == {CALENDAR_KIND}
    assert not any(is_message(r) for r in rows.values())
    assert datetime.fromisoformat(str(rows["soon"].occurred_at)) == calendar.entries["soon"][1], "an entry's time is its start"


async def test_a_calendar_just_connected_is_read_at_once_and_a_second_check_keeps_that_read(calendar, monkeypatch):
    """No tick runs here: turning active starts the read. A landed sign-in and the open setup window both check the
    source, so a copy from before the read passes its own check after it."""
    monkeypatch.setattr(data_source, "_on_status_moved", [poller.read_once_active])
    source = await _source(status="setup")
    other = await DataSource.get_by_id(source.id)

    await source.verify()
    while len(await _stored(source)) < 3 or source.id in poller._inflight:
        await asyncio.sleep(0)
    read = await DataSource.get_by_id(source.id)
    assert (read.health, read.last_synced_at is not None) == ("ok", True)

    await other.verify()
    kept = await DataSource.get_by_id(source.id)
    assert (kept.health, kept.last_synced_at) == ("ok", read.last_synced_at)


async def test_a_pause_made_during_the_read_a_resume_started_is_kept(calendar, monkeypatch):
    monkeypatch.setattr(data_source, "_on_status_moved", [poller.read_once_active])
    source = await _source()
    await source.set_enabled(False)
    await source.set_enabled(True)
    while source.id not in poller._inflight:
        await asyncio.sleep(0)
    await (await DataSource.get_by_id(source.id)).set_enabled(False)
    while source.id in poller._inflight:
        await asyncio.sleep(0)
    assert (await DataSource.get_by_id(source.id)).status == SourceStatus.DISABLED.value


async def test_a_moved_entry_changes_in_place_and_a_deleted_one_leaves(calendar):
    source = await _source()
    await sync_source(source)
    before = await _stored(source)
    later = calendar.entries["soon"][1] + timedelta(hours=3)
    calendar.entries = {"past": calendar.entries["past"], "soon": ("Design review", later)}
    await sync_source(source)
    after = await _stored(source)
    assert sorted(after) == ["past", "soon"]
    assert after["soon"].id == before["soon"].id and after["soon"].name == "Design review"
    assert datetime.fromisoformat(str(after["soon"].occurred_at)) == later


async def test_a_failed_pass_removes_nothing_and_an_empty_calendar_clears_it(calendar):
    source = await _source()
    await sync_source(source)
    calendar.down = True
    await sync_source(source)
    assert len(await _stored(source)) == 3
    calendar.down, calendar.entries = False, {}
    source.next_poll_at = None
    await sync_source(source)
    assert await _stored(source) == {}


async def test_an_answer_is_stored_at_once_and_a_calendar_that_takes_none_says_so(calendar):
    source = await _source()
    await sync_source(source)
    item = (await _stored(source))["soon"]
    with pytest.raises(NotImplementedError):
        await source.answer_item(item.id, "accepted")

    class _Answering(_Calendar, EntryAnswering):
        async def answer_entry(self, target, answer, *, whole_series=False):
            written = self._item(target.key, self.entries[target.key])
            return written.model_copy(update={"data": written.data.model_copy(update={"my_answer": answer})})

    _driver(_Answering)
    with pytest.raises(ValueError):
        await source.answer_item(item.id, "none")
    await source.answer_item(item.id, "maybe")
    stored = await _stored(source)
    assert stored["soon"].id == item.id and stored["soon"].data.my_answer == "maybe"
    assert len(stored) == 3


class _Invited(_Calendar, EntryAnswering):
    """Every entry is an invitation, one date of the same repeating meeting. ``refuses`` is what it answers with."""

    refuses: Exception | None = None
    given: list = []
    said: dict = {}
    off: set = set()

    async def _scan(self, query):
        if isinstance(type(self).refuses, SignInRefused):
            raise type(self).refuses
        return await super()._scan(query)

    def _item(self, key, raw):
        entry = super()._item(key, raw)
        extra = {"my_answer": self.said.get(key, CalendarAnswer.NONE), "series": "weekly", "status": "cancelled" if key in self.off else "confirmed"}
        return entry.model_copy(update={"data": type(entry.data).model_validate({**entry.data.model_dump(), **extra})})

    async def answer_entry(self, target, answer, *, whole_series=False):
        if type(self).refuses:
            raise type(self).refuses
        self.given.append((target.key, str(answer), whole_series))
        self.said.update(dict.fromkeys(self.entries if whole_series else [target.key], answer))
        return self._item(target.key, self.entries[target.key])


SIGNED_OUT = SignInRefused("HTTP 401", connection=ConnectionRef(provider="google", group="calendar"))


@pytest.fixture
async def invited(calendar):
    """A read calendar that answers, and the entry "far" on it, in two months."""
    _Invited.refuses, _Invited.given, _Invited.said, _Invited.off = None, [], {}, set()
    _Invited.entries = calendar.entries
    _driver(_Invited)
    source = await _source()
    await sync_source(source)
    return source, str((await _stored(source))["far"].id)


@pytest.mark.parametrize("whole_series", [False, True])
async def test_a_refused_answer_is_held_with_the_sign_in_to_renew_and_goes_once_it_works(invited, monkeypatch, whole_series):
    source, far = invited
    monkeypatch.setattr(data_source, "_on_status_moved", [poller.read_once_active])
    _Invited.refuses = SIGNED_OUT
    with pytest.raises(SignInRefused):
        await source.answer_item(far, "accepted", whole_series=whole_series)
    kept = await DataSource.get_by_id(source.id)
    (held,), (need,) = kept.held_answers, kept.setup_needs
    assert (held.item_id, held.answer, bool(held.series), held.title, held.sends_itself) == (far, "accepted", whole_series, "Offsite", True)
    assert (kept.status, need.state, need.group) == ("setup", "refused", "calendar"), "the whole calendar is signed out, not this answer"

    _Invited.refuses = None
    await kept.verify()
    while (await DataSource.get_by_id(source.id)).held_answers or source.id in poller._inflight:
        await asyncio.sleep(0)
    await sync_source(kept)
    assert _Invited.given == [("soon" if whole_series else "far", "accepted", whole_series)], "sent once"
    assert (await _stored(source))["far"].data.my_answer == "accepted"


@pytest.mark.parametrize("since", ["gone", "called off", "over", "answered elsewhere"])
async def test_a_held_answer_with_nothing_left_to_answer_is_dropped(invited, since):
    source, far = invited
    _Invited.refuses = SourceUnavailable("the provider is down")
    with pytest.raises(SourceUnavailable):
        await source.answer_item(far, "accepted")
    _Invited.refuses, entries = None, dict(_Invited.entries)
    if since == "gone":
        del entries["far"]
    elif since == "over":
        entries["far"] = ("Offsite", datetime.now(timezone.utc) - timedelta(days=2))
    elif since == "called off":
        _Invited.off = {"far"}
    else:
        _Invited.said = {"far": CalendarAnswer.DECLINED}
    _Invited.entries = entries
    await sync_source(source)
    assert (_Invited.given, (await DataSource.get_by_id(source.id)).held_answers) == ([], [])


async def test_an_answer_the_calendar_refused_waits_for_the_person(invited):
    source, far = invited
    _Invited.refuses = Rejected("answers are closed")
    with pytest.raises(Rejected):
        await source.answer_item(far, "maybe")
    _Invited.refuses = None
    await sync_source(source)
    (held,) = (await DataSource.get_by_id(source.id)).held_answers
    assert (_Invited.given, held.sends_itself, "answers are closed" in held.detail) == ([], False, True)
    await source.answer_item(far, "maybe")
    assert (await DataSource.get_by_id(source.id)).held_answers == [], "given now"


async def test_a_calendar_is_saved_for_its_person_even_when_a_project_is_named(calendar, project):
    source = await _source(project_id=str(project.id))
    assert await source._resolve_scope_project() is None and await source.setup_project() is None
    assert str(project.fs_storage_mount_path) not in str(source.asset_ref)

    class Shared(_Calendar):
        supports_projects = True

    _driver(Shared)
    shared = await _source(project_id=str(project.id))
    assert str(project.fs_storage_mount_path) in str(shared.asset_ref), "a driver that supports projects is placed in one"


# ── the sign-in of a scope group ─────────────────────────────────────────────


@pytest.fixture
def google(monkeypatch):
    """This machine's Google tokens by name, what each call to the hub's test asked, and each local probe's token."""
    held: dict[str, str] = {}
    tested: list[tuple] = []
    probed: list[tuple] = []
    answer: dict = {"ok": True, "identity": "me@acme.test"}

    async def token_for(provider, *, name=None, group="", **_kw):
        return held.get(name or await group_credentials(provider, group) or "google_credentials")

    async def group_credentials(provider, group, account=""):
        return None if group in ("", "drive") else f"google_{group}_credentials"

    async def hub_test_provider(provider, group="", account=""):
        tested.append((provider, group))
        return answer or None

    async def run_probe(provider, token, url=None):
        probed.append((token, url))
        return provider_probe.ProbeResult(ok=True)

    monkeypatch.setattr(provider_registry, "token_for", token_for)
    monkeypatch.setattr(provider_registry, "group_credentials", group_credentials)
    monkeypatch.setattr(hub_oauth, "hub_test_provider", hub_test_provider)
    monkeypatch.setattr(provider_probe, "run_probe", run_probe)
    return held, tested, probed, answer


async def test_only_the_calendar_connected_signs_in_the_calendar_and_not_drive(google):
    held, tested, probed, _ = google
    held["google_calendar_credentials"] = "cal"
    assert (await provider_probe.connection_answer("google", group="calendar"))["ok"] is True
    assert tested == [("google", "calendar")] and probed == [], "never the main sign-in's own probe, which reads Drive"
    assert (await provider_probe.connection_answer("google", group="drive"))["code"] == "missing_token"
    assert (await provider_probe.connection_answer("google"))["code"] == "missing_token"


async def test_only_drive_connected_does_not_sign_in_the_calendar(google):
    held, tested, probed, _ = google
    held["google_credentials"] = "drive"
    assert (await provider_probe.connection_answer("google", group="calendar"))["code"] == "missing_token"
    assert (await provider_probe.connection_answer("google", group="drive"))["ok"] is True
    assert (await provider_probe.connection_answer("google"))["ok"] is True
    assert probed == [("drive", None)] * 2 and tested == [], "the default group is the provider's own sign-in, as before"


async def test_the_check_behind_connect_tests_the_group_it_signed_in_to(google, monkeypatch):
    """What the sign-in button asks once the person approved: a calendar's sign-in is never tried on Drive."""
    from flow_sdk.app.actions import oauth_action

    monkeypatch.setattr(oauth_action, "group_credentials", provider_registry.group_credentials)
    held, tested, probed, _ = google
    held["google_calendar_credentials"] = "cal"
    assert (await oauth_action._handle_test("google", "calendar")).data["ok"] is True
    assert tested == [("google", "calendar")] and probed == []


async def test_a_refused_group_is_refused_and_an_unreachable_hub_refuses_nothing(google):
    held, _tested, _probed, answer = google
    held.update(google_credentials="drive", google_calendar_credentials="cal")
    answer.update(ok=False, code="invalid_grant", detail="Token has been revoked")
    assert (await provider_probe.connection_answer("google", group="calendar"))["code"] == "invalid_grant"
    answer.clear()
    assert (await provider_probe.connection_answer("google", group="calendar"))["ok"] is None


async def test_a_source_with_an_address_of_its_own_is_probed_there_with_its_groups_token(google):
    held, tested, probed, _ = google
    held["google_calendar_credentials"] = "cal"
    await provider_probe.connection_answer("google", "http://127.0.0.1:1/list", group="calendar")
    assert probed == [("cal", "http://127.0.0.1:1/list")] and tested == []


# ── the setup of a source no project holds ───────────────────────────────────


@pytest.fixture
def setup_ready(monkeypatch):
    from flow_sdk.core.wizard import first_run

    async def done():
        return True

    async def granted(*_a, **_kw):
        return ()

    monkeypatch.setattr(first_run, "first_run_done", done)
    monkeypatch.setattr(provider_registry, "granted_scopes", granted)
    _driver(connector="google", group="calendar", scopes=["cal"])


async def _set_up(source: DataSource) -> dict:
    answer = await setup_action(source)
    assert isinstance(answer, ApiSuccessResponse), answer.message
    await asyncio.wait_for(project_setup._RUNS[("", str(source.typeid))], 20)
    return (await setup_run_action(source)).data


def _states(node: dict) -> dict[str, str]:
    out = {node["id"].split(":")[0] if ":" in node["id"] else "source": node["state"]}
    for child in node["children"]:
        out |= _states(child)
    return out


async def test_a_source_saved_for_me_is_set_up_by_signing_in(calendar, google, setup_ready):
    held, *_ = google
    source = await _source(status="new")

    run = await _set_up(source)
    states = _states(run["tree"]["root"])
    assert states["provider"] == states["group"] == "done"
    assert states["connection"] != "done" and states["source"] != "done", "it waits for the sign-in"
    connection = run["tree"]["root"]["children"][0]
    assert (connection["id"], connection["label"]) == ("connection:google:calendar", "Google sign-in")

    held["google_calendar_credentials"] = "cal"
    run = await _set_up(source)
    assert set(_states(run["tree"]["root"]).values()) == {"done"} and run["running"] is False
    assert (await DataSource.get_by_id(source.id)).status == SourceStatus.ACTIVE.value


async def test_a_drive_sign_in_does_not_set_up_a_calendar(calendar, google, setup_ready):
    google[0]["google_credentials"] = "drive"
    source = await _source(status="new")
    await source.verify()
    assert [(n.group, n.state) for n in source.setup_needs] == [("calendar", "missing")]
    assert _states((await _set_up(source))["tree"]["root"])["connection"] != "done"


async def test_a_scope_group_the_provider_does_not_have_is_said(monkeypatch):
    async def resolve_group(provider, group):
        return hub_oauth.ScopeGroup(hub_name="x", local_name="x", refusal=f"{provider} has no scope group {group!r}")

    monkeypatch.setattr(hub_oauth, "resolve_group", resolve_group)
    ok, detail = await project_setup.requirement_step("", "group:google:calendar", check=True)
    assert ok is False and "no scope group" in detail
