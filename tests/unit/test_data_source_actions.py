"""The operator controls: poll_now, reset, purge_items, replay, create.

These exist because the engine has no reset concept at all and ingestion had no
way to re-fetch. Several of the tests here are really about traps rather than
plumbing: that ``config_error`` is a permanent latch without ``poll_now``; that
``reset`` on its own is a deliberate no-op against existing records
because the natural key still resolves them and the digest gate is doing its
job; that a bounded ``replay`` must not delete undated rows; and that deleting a
source has to take its records with it, since nothing cascades.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.data_source import DataSource, SourceStatus, parse_since
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.fs_store.record_paths import shadow_dir_for
from flow_sdk.ingest.envelope_lift import origin_of
from flow_sdk.ingest.health import SourceHealth

NOW = datetime(2026, 7, 31, 12, 0, 0, tzinfo=timezone.utc)


async def _source(**kw) -> DataSource:
    base = dict(
        provider="rss",
        account_key=f"acct-{uuid.uuid4().hex[:8]}",
        name=f"Feed {uuid.uuid4().hex[:8]}",
        config={"feed_url": "http://127.0.0.1:1/feed"},
    )
    base.update(kw)
    src = DataSource(**base)
    await src.save()
    return src


def test_the_actions_are_reachable_over_http_not_just_callable():
    """Calling the methods directly proves nothing about the route.

    The dispatcher fills handler arguments by inspecting the signature, and it
    resolves an annotated `request` by IDENTITY (`param.annotation is Request`,
    server/routes/graph.py:194) — so under postponed evaluation the annotation
    is a string, no match is found, and every action 400s with "Missing required
    argument: request" while every direct-call test still passes. These actions
    need no request, so they declare none (the `capability.py` convention) and
    the trap cannot apply. This test pins both halves.
    """
    import inspect

    from flow_sdk.actions.action_registry import action as registry
    from flow_sdk.app.actions import source_route_action  # noqa: PLC0415 -- the app's actions register on import

    registered = set(registry.function_registry)
    for name in ("poll_now", "reset", "purge_items", "replay", "choices", "channels", "add_route", "sign_in"):
        assert f"data_source.{name}" in registered, f"{name} is not routable"

    # There is deliberately NO `create` override: the generic handler already
    # sanitizes fields, stamps the owner and expands permissions, and a bespoke
    # one silently drops any field it forgets to copy.
    assert "data_source.create" not in registered

    for name in (
        "poll_now_action",
        "reset_action",
        "purge_items_action",
        "replay_action",
        "choices_action",
        "channels_action",
        "add_route_action",
    ):
        handler = getattr(DataSource, name, None) or getattr(source_route_action, name)
        params = set(inspect.signature(handler).parameters) - {"self", "cls"}
        assert not params, (
            f"DataSource.{name} declares {sorted(params)}; the dispatcher must fill "
            "every declared parameter, and an annotated `request` only resolves when "
            "the annotation is the live class rather than a string"
        )


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_poll_now_is_the_only_unlatch_for_config_error():
    """`is_due` refuses a config_error source, and nothing else clears it."""
    src = await _source(
        health=SourceHealth.CONFIG_ERROR.value,
        error_code="unknown_provider",
        error_detail="boom",
        next_poll_at=NOW - timedelta(hours=1),
    )
    assert src.is_due(NOW) is False, (
        "precondition: a config_error source is parked even when its next poll is long past — that is the latch"
    )

    await src.poll_now_action()

    refreshed = await DataSource.get_one({"id": src.id})
    assert refreshed.health != SourceHealth.CONFIG_ERROR.value
    assert refreshed.error_code is None and refreshed.error_detail is None
    assert refreshed.is_due(NOW) is True, "still parked — the latch has no exit"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_poll_now_does_not_wake_a_disabled_source():
    """Disabled is a user decision; 'poll now' must not override it."""
    src = await _source(status=SourceStatus.DISABLED.value)
    await src.poll_now_action()
    refreshed = await DataSource.get_one({"id": src.id})
    assert refreshed.is_due(NOW) is False


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_reset_clears_the_position_including_the_opaque_cursor():
    """The opaque half matters most: an ETag left in the cursor means the next poll answers 304 and
    the 'reset' fetches nothing at all."""
    synced = NOW - timedelta(hours=1)
    src = await _source(
        cursor='resume:{"etag": "W/v1"}',
        manifest={"a.md": ["1", ""]},
        high_water="2026-07-30T10:00:00+00:00",
        last_synced_at=synced,
        next_poll_at=NOW + timedelta(hours=1),
    )
    await src.save_runtime()

    await src.reset_action()

    after = await DataSource.get_one({"id": src.id})
    assert (after.cursor, after.manifest, after.high_water) == (None, {}, None), (
        "the position survived — the re-fetch will 304"
    )
    assert after.last_synced_at is not None, "a reset forgets the POSITION, not that the source has run"
    assert after.is_due(NOW) is True


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_purge_items_removes_only_this_sources_records():
    mine = await _source()
    theirs = await _source()
    for src in (mine, theirs):
        item = SourceItem(
            data_source_id=src.id,
            provider="rss",
            kind="content.feed.item",
            external_id="x1",
            name="hello",
            body="body",
        )
        await item.save()

    result = await mine.purge_items_action()
    assert result.data["removed"] == 1

    assert await SourceItem.get_all({"data_source_id": mine.id}) == []
    assert len(await SourceItem.get_all({"data_source_id": theirs.id})) == 1, "purge crossed source boundaries"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_purged_records_are_rebuilt_and_local_state_is_the_cost():
    """Why purge is safe: identity is the natural key ``(source, stream,
    external_id)``, resolved by ``find_existing``, so a re-ingest converges on
    one row rather than duplicating it.

    The rebuilt row is a NEW entity with a new uuid4 — equivalent, not identical.
    Anything holding a SourceItem id across a purge is holding a dangling
    reference, which is exactly why the action's docstring says so.
    """
    src = await _source()
    header = dict(data_source_id=src.id, provider="rss", kind="content.feed.item", external_id="x1")
    origin = origin_of(src, SimpleNamespace(**header))
    item = SourceItem(**header, origin=origin, name="hello", body="body", read=True)
    await item.save()
    original = item.id

    await src.purge_items_action()
    assert await SourceItem.get_one({"id": original}) is None
    assert await SourceItem.find_existing(src.id, origin) is None

    rebuilt = SourceItem(**header, origin=origin, name="hello", body="body")
    await rebuilt.save()

    found = await SourceItem.find_existing(src.id, origin)
    assert found is not None and found.id == rebuilt.id, (
        "the natural key must resolve the rebuilt row — that lookup IS the "
        "idempotency guarantee now that ids are random"
    )
    assert rebuilt.id != original, "a rebuilt record is a new entity, not the old id"
    assert rebuilt.read is False, (
        "local state is the real cost of purging — say so rather than pretending the round trip is lossless"
    )


async def _item(src, *, external_id: str, occurred_at: str | None) -> SourceItem:
    row = SourceItem(
        data_source_id=src.id,
        provider="rss",
        kind="content.feed.item",
        external_id=external_id,
        name=external_id,
        body="body",
        occurred_at=occurred_at,
    )
    await row.save()
    return row


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_replay_without_a_date_drops_everything_and_makes_the_source_due():
    src = await _source(next_poll_at=NOW + timedelta(hours=1))
    await _item(src, external_id="a", occurred_at="2026-07-30T10:00:00+00:00")
    await _item(src, external_id="b", occurred_at=None)
    src.cursor = "c1"
    await src.save_runtime()

    result = await src.replay()

    assert result["removed"] == 2, "an unbounded replay drops every record"
    assert await SourceItem.get_all({"data_source_id": src.id}) == []
    assert (await DataSource.get_one({"id": src.id})).cursor is None
    assert src.is_due(NOW) is True


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_replay_since_a_date_keeps_older_and_undated_records():
    """The window is the point of the verb, and undated rows are not in it.

    `occurred_at` is the ordering key; a row without one cannot be shown to fall
    inside the requested range, so deleting it would silently discard data the
    operator never asked about.
    """
    src = await _source()
    await _item(src, external_id="old", occurred_at="2026-07-01T10:00:00+00:00")
    await _item(src, external_id="new", occurred_at="2026-07-30T10:00:00+00:00")
    await _item(src, external_id="undated", occurred_at=None)

    result = await src.replay(since=datetime(2026, 7, 20, tzinfo=timezone.utc))

    assert result["removed"] == 1
    kept = {r.external_id for r in await SourceItem.get_all({"data_source_id": src.id})}
    assert kept == {"old", "undated"}, f"bounded replay removed the wrong rows: kept {kept}"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_replay_since_widens_the_window_but_never_shrinks_it():
    """A replay older than the window would otherwise return nothing: the driver
    filters on the window floor, so the request has to reach that far back."""
    src = await _source(window_days=7)
    long_ago = datetime.now(timezone.utc) - timedelta(days=40)

    result = await src.replay(since=long_ago)
    assert result["window_widened"] is True
    assert src.window_days >= 40

    recent = datetime.now(timezone.utc) - timedelta(days=2)
    result = await src.replay(since=recent)
    assert result["window_widened"] is False
    assert src.window_days >= 40, (
        "a narrow replay must not shrink the window — that would quietly reduce "
        "what every FUTURE poll sees, which is a different decision"
    )


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_replay_un_latches_a_parked_source():
    src = await _source(health=SourceHealth.CONFIG_ERROR.value, error_code="unauthorized")
    assert src.is_due(NOW) is False

    await src.replay()

    assert src.health != SourceHealth.CONFIG_ERROR.value
    assert src.is_due(NOW) is True, "a parked source would accept the replay and then never poll to act on it"


def test_replay_rejects_a_date_it_cannot_parse():
    """Loudly, because the fallback would be catastrophic: reading an
    unparseable date as "no date" turns a bounded replay into a full one and
    deletes every record the operator meant to keep."""
    parsed, problem = parse_since("last tuesday")
    assert parsed is None and problem and "ISO-8601" in problem

    assert parse_since("") == (None, None), "no date is not an error — it means replay everything"

    naive, problem = parse_since("2026-07-20T00:00:00")
    assert problem is None and naive is not None and naive.tzinfo is not None, (
        "a naive date must be read as UTC, like every other timestamp here"
    )


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_delete_by_id_cascades_too_because_http_never_builds_the_instance():
    """THE path a UI delete takes, and the one an instance override misses.

    `handle_delete_by_id` calls the CLASSMETHOD `delete_by_id` and never
    constructs the entity — so hooking only `destroy()` leaves the records
    orphaned over the wire while every direct-call test still passes.
    This was caught in the browser, not by a unit test; hence this one.
    """
    src = await _source()
    await _item(src, external_id="a", occurred_at=None)

    shadow = shadow_dir_for("data_source", src.id)
    assert shadow.exists(), "precondition: the source has a record folder"

    await DataSource.delete_by_id(src.id)

    assert await DataSource.get_one({"id": src.id}) is None
    assert await SourceItem.get_all({"data_source_id": src.id}) == []
    assert not shadow.exists(), "the record folder outlived the row"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_destroy_takes_the_records_with_it():
    """Nothing cascades on its own — records are separate rows keyed by
    data_source_id, so deleting only the source leaves orphans pointing at an id
    that no longer resolves."""
    src = await _source()
    other = await _source()
    await _item(src, external_id="a", occurred_at=None)
    await _item(other, external_id="a", occurred_at=None)

    await src.destroy()

    assert await DataSource.get_one({"id": src.id}) is None
    assert await SourceItem.get_all({"data_source_id": src.id}) == []
    assert len(await SourceItem.get_all({"data_source_id": other.id})) == 1, "delete crossed sources"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_channel_is_stamped_at_create_not_first_poll():
    """The projection races the first fetch: items recorded by the worker
    mid-fetch project BEFORE sync's post-fetch save lands, and a source whose
    channel is still empty bakes origin.kind="agent" into every message
    (observed live on a disposable instance, 2026-09-01). Stamping at create closes the race."""

    src = await _source(provider="agent", config={"connector": "slack", "harness": "claude", "mailbox": "C1"})
    assert src.channel == "slack", "channel must be present before any poll"

    # A driver whose channel IS its provider name must not be mistaken for the
    # provider fallback — the first stamp implementation made exactly that
    # error and left agentmail sources channel-less at create.
    src = await _source(provider="agentmail", config={"inbox": "x@agentmail.to"})
    assert src.channel == "agentmail"


# ── the verbs under the routes ───────────────────────────────────────────────
#
# Each *_action is a thin route over a real method (the replay/replay_action
# split). An in-process caller — a block, a snippet — uses the verb and never
# unwraps an ApiResponse.


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_poll_now_is_a_verb_and_the_route_is_thin():
    src = await _source(
        health=SourceHealth.CONFIG_ERROR.value, error_code="auth_failed", next_poll_at=NOW - timedelta(hours=1)
    )
    result = await src.poll_now()
    assert result["status"] == "due"
    assert (await DataSource.get_one({"id": src.id})).is_due(NOW) is True
    assert (await src.poll_now_action()).data == await src.poll_now()


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_reset_is_a_verb():
    src = await _source(cursor="x")
    await src.save_runtime()
    await src.reset()
    assert (await DataSource.get_one({"id": src.id})).cursor is None
    assert (await DataSource.get_one({"id": src.id})).is_due(NOW) is True


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_purge_items_is_a_verb():
    src = await _source()
    await SourceItem(
        data_source_id=src.id, provider="rss", kind="content.feed.item", external_id="x1", name="h", body="b"
    ).save()
    assert await src.purge_items() == 1
    assert await SourceItem.get_all({"data_source_id": src.id}) == []
