"""P0 — golden snapshot of every field-sharing boundary, BEFORE the mechanism changes.

"Which fields cross which boundary" is spread across six hand-maintained name
lists (``_BASE_LOCAL_FIELDS``, ``TypeInfo.local_fields``, ``_hub_body``'s exclude
literal, ``LOCAL_ONLY_FIELDS`` + its subclass unions, ``HUB_AUTHORITATIVE_FIELDS``,
``_STALE_IGNORE_FIELDS``) plus two per-type ``_hub_body`` overrides. They are being
consolidated into one per-field ``Sharing`` declaration. This file pins today's
answers so the consolidation is provably content-preserving, and so the one
deliberate behaviour change lands as a reviewable diff.

It closes a real gap: every existing assertion is one-directional ("x not in
body"), so a field that starts travelling — the exact failure mode of a missed
annotation — passes the whole suite today.

WHAT IS PINNED, AND WHY IT IS THE POLICY AND NOT THE PAYLOAD
    The seams are ``model_dump(exclude=<policy>, exclude_none=True)``. We assert
    the POLICY (the exclude set each seam passes, plus what the per-type
    overrides remove on top) rather than the emitted keys. Emitted keys change
    whenever anyone adds an unrelated field — noise; the policy changes only when
    someone changes what crosses a boundary — signal.

WHY THE FIXTURES POPULATE EVERY FIELD
    ``exclude_none=True`` means a None-valued field is absent from the dump for a
    reason that has nothing to do with policy. That hid a real rule from an
    earlier draft of this very file: with a bare ``Folder()``, ``path`` is None,
    so ``Folder._hub_body``'s ``body.pop("path")`` looked like a no-op. Fields are
    therefore filled before any comparison, and ``_UNFILLABLE`` is asserted
    exactly — a new field the filler can't handle fails here rather than silently
    dropping out of coverage.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest

import flow_sdk.models.entities  # noqa: F401  — registers the entity types
from flow_sdk.core.entity.entity_model import Entity

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

_SENTINEL_DT = datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc)
_SENTINEL_UUID = "11111111-1111-4111-8111-111111111111"


def _fill(inst: Entity) -> list[str]:
    """Give every simply-typed field a non-None value; return what we couldn't.

    Deliberately dumb: it covers the scalar/list/dict shapes that carry sharing
    policy. Anything exotic (nested models, enums, env-var containers) is
    reported rather than guessed at, and the caller asserts that list.
    """
    unfilled: list[str] = []
    for name, f in type(inst).model_fields.items():
        if name in ("id", "type"):
            continue  # identity — always present, never policy-bearing
        ann = str(f.annotation)
        value: Any
        if f.annotation is str or ann in ("typing.Optional[str]", "str | None"):
            # Id-shaped fields are parsed (TypeId) by the API serializer, so they
            # need a real uuid — an arbitrary sentinel raises mid-dump.
            value = _SENTINEL_UUID if name.endswith("_id") else f"_{name}_"
        elif f.annotation is bool:
            value = True
        elif f.annotation is int:
            value = 7
        elif f.annotation is float:
            value = 1.5
        elif "datetime.datetime" in ann:
            value = _SENTINEL_DT
        elif ann in ("typing.List[str]", "list[str]", "typing.Optional[typing.List[str]]"):
            value = ["a"]
        elif ann in ("typing.List[dict]", "list[dict]", "typing.Optional[typing.List[dict]]"):
            value = [{"k": "v"}]
        elif ann.startswith("dict[") or ann.startswith("typing.Dict") or ann.startswith("typing.Optional[dict"):
            value = {"k": "v"}
        else:
            unfilled.append(name)
            continue
        try:
            setattr(inst, name, value)
        except Exception:  # noqa: BLE001 — a validator refused; report, don't guess
            unfilled.append(name)
    return sorted(unfilled)


def _base_hub_exclude(cls: type[Entity], inst: Entity) -> list[str]:
    """The exclude set the BASE ``_hub_body`` passes to ``model_dump``.

    Captured off the call rather than read from the literal, so it keeps working
    once the literal is replaced by the derived set.
    """
    captured: list[set[str]] = []
    original = cls.model_dump

    def spy(self, **kwargs):
        captured.append(set(kwargs.get("exclude") or ()))
        return original(self, **kwargs)

    cls.model_dump = spy  # type: ignore[method-assign]
    try:
        Entity._hub_body(inst)
    finally:
        cls.model_dump = original  # type: ignore[method-assign]
    return sorted(captured[0]) if captured else []


def _override_delta(inst: Entity) -> tuple[list[str], list[str]]:
    """(popped, added) — what a per-type ``_hub_body`` override does on top of the base."""
    base = set(Entity._hub_body(inst))
    final = set(inst._hub_body())
    return sorted(base - final), sorted(final - base)


# ── The base sender-local set, shared by every type ───────────────────────────
# ``git_origin`` is absent from both base lists below: `2259df26` flipped its base
# declaration PRIVATE → SHARED so secret-free Git provenance + repo-relative
# placement ride to the hub, which is what makes a git-backed body bundle restore
# under the receiver's repo (tests/hub_tests/test_git_origin_share_roundtrip.py).
# `Task` and `MessageAttachment` still re-declare it PRIVATE, so they carry it in
# `extra_private` per type instead.
BASE_BUNDLE_EXCLUDE = [
    "asset_occurrences",
    "asset_ref",
    "created_by",
    "cwd",
    "duplicate_count",
    "expand",
    "fetched_at",
    "fs_storage_mount_path",
    "installed_root",
    "members",
    "message_count",
    "origin_id",
    "path",
    "private_context_entities",
    "private_context_entities_",
    "private_context_entity_data",
    "project_id",
    "remote",
    "scope",
    "shared_context_entity_data",
    "system",
    "tags",
    "updated_by",
]
# The hub-push exclude as it stood BEFORE the seams were derived: it stripped the
# DATES but kept the placement fields, i.e. local paths were pushed to the hub —
# which is why the receiver defended with `sanitized.pop("asset_ref")`.
BASE_HUB_EXCLUDE = [
    "asset_occurrences",
    "created_by",
    "created_date",
    "duplicate_count",
    "fetched_at",
    "members",
    "message_count",
    "origin_id",
    "private_context_entities",
    "private_context_entities_",
    "private_context_entity_data",
    "project_id",
    "remote",
    "shared_context_entity_data",
    "system",
    "tags",
    "updated_by",
    "updated_date",
]
# Now WITHHELD from the hub as well as from bundles — the one intended behaviour
# change of this work. Each is a local path or a local projection the hub has no
# use for; a receiver cannot bind a sender's absolute path.
CONVERGED_TO_PRIVATE = {
    "asset_ref",
    "scope",
    "path",
    "cwd",
    "installed_root",
    "fs_storage_mount_path",
    "expand",
    "my_process_id",
    "project_root",
    "project_name",
}
# Declared PRIVATE after `BASE_BUNDLE_EXCLUDE` was frozen, so the literal cannot
# know about them. Two kinds land here. Converted: fields that carried NO policy
# at all (bare pydantic `Field`, so they resolved to SHARED and travelled) —
# `fs_storage_provider` was popped from the hub body by hand in
# `Project._hub_body`, and that pop was the policy; `visitor_role` is a
# per-request auth projection whose declaration even said "Use Field not
# APIField for security". Born private: fields added since, which were PRIVATE
# from their first line — `published` is a cache of the project manifest row,
# reconciled from a local FILE that no receiver has.
NEWLY_DECLARED_PRIVATE = {
    "fs_storage_provider",
    "published",
    "visitor_role",
    "public_roles",
    "authenticated_roles",
    "visitor_roles",
}
BASE_LOCAL_ONLY = ["asset_occurrences", "asset_ref", "fetched_at", "remote", "system"]
HUB_AUTHORITATIVE = ["updated_date"]


def _case(cls, **kwargs):
    inst = cls(**kwargs)
    return inst, _fill(inst)


def test_the_two_egress_seams_now_agree():
    """The drift this file was written to pin is CLOSED.

    Before: the bundle seam stripped the placement fields while `_hub_body` still
    pushed them, and `_hub_body` stripped the clocks while bundles kept them —
    two hand-maintained lists that had drifted apart in both directions. Both are
    derived from the same declarations now, so the only remaining difference is
    the one the model states on purpose: `HUB_READ` fields (the clocks) are
    withheld from the hub and ride bundles.
    """
    from flow_sdk.builtin.folder import Folder

    inst, _ = _case(Folder)
    declared = set(Folder.model_fields) | set(Folder.model_computed_fields)
    bundle = set(inst._local_fields()) & declared
    hub = set(_base_hub_exclude(Folder, inst)) & declared

    assert bundle - hub == set(), "a bundle-private field is still pushed to the hub"
    assert sorted(hub - bundle) == ["created_date", "updated_date"], "HUB_READ, by design"


# Fields a type takes FROM the hub under the hub's own name (HUB_READ): not private, never sent,
# owned by the hub — the conversation's owner (``initiated_by``), its roster (``members``) and who
# picked a ticket up, whether the desk's assistant answers on it, and since when the requester waits.
HUB_READ_BY_TYPE: dict[str, set[str]] = {
    "Conversation": {"initiated_by", "members", "picked_up_by", "staffed", "assistant_enabled", "waiting_since"},
}


@pytest.mark.parametrize(
    "module, name, kwargs, extra_private, local_only, unfillable",
    [
        (
            "flow_sdk.builtin.task",
            "Task",
            {"title": "x"},
            # Task is the ONLY type declaring TypeInfo.local_fields.
            # `git_origin`: re-declared PRIVATE here, so this type keeps the
            # pre-2259df26 answer while the base now shares it.
            # `placement`: where THIS machine keeps the row (repo folder vs instance-only) — a receiver decides its own.
            [
                "origin",
                "my_process_id",
                "project_name",
                "project_root",
                "placement",
                # A direct task invitation's receipt on THIS machine: never shared, never persisted.
                "received_by",
                "received_at",
                # This machine's recap of the task, written for its reader, and the run working on one.
                "recap",
                "recap_call",
            ],
            BASE_LOCAL_ONLY,
            [
                "artifacts",
                # A delegated task's ledger numbers (Optional[int|float]) — ordinary shared fields.
                "budget_turns",
                "budget_usd",
                "cost_usd",
                "env_vars",
                "expand",
                "fs_storage_provider",
                "origin",
                "last_active_at",
                "last_edited_at",
                "private_context_entities_",
                "recap",
                "recap_call",
                "shared_context_entities",
                "ttl",
            ],
        ),
        (
            "flow_sdk.builtin.folder",
            "Folder",
            {},
            [],
            BASE_LOCAL_ONLY,
            [
                "env_vars",
                "expand",
                "fs_storage_provider",
                "last_active_at",
                "last_edited_at",
                "origin",
                "private_context_entities_",
                "shared_context_entities",
            ],
        ),
        (
            "flow_sdk.builtin.flow_message",
            "FlowMessage",
            {"text": "t"},
            # `origin_local` holds the DataSource/SourceItem row ids behind a
            # cached cloud record. PRIVATE, while its sibling `origin` (channel +
            # permalink) stays SHARED so a received message keeps its badge.
            # `source_item_id` is its queryable twin — same row-id reasoning.
            # `sent_at` is the projection-owned EVENT time: locally re-derived
            # from the item, and a hub LWW refresh must never blank it. `envelope`
            # is its projection-owned sibling (sender, recipients, subject).
            # `sender` is the typed author, local only: the hub keeps the `sender_id` wire
            # string, so a hub refresh must never turn an agent's reply back into a person.
            # `reactions`: who reacted with what on a channel message, projected from the SourceItem.
            # `mark`: what a channel message did (a review's verdict), projected from the SourceItem.
            # `rsvp`: our answer to the calendar invite a channel message carries, projected from the SourceItem.
            # `outbound` / `delivery_failure`: this machine's outbox — "I wrote this to send" and why
            # the hub does not have it yet. Facts about this machine's sending, nowhere else.
            [
                "origin_local",
                "source_item_id",
                "sent_at",
                "envelope",
                "sender",
                "reactions",
                "rsvp",
                "mark",
                "outbound",
                "delivery_failure",
                # `it_reply`: re-derived from the hub-written metadata on every arrival, never sent back.
                "it_reply",
                # `it_request`: the ids of an IT send this machine made, kept here to match its answers.
                "it_request",
                # `issue_reply`: a Monitoring message's issue, re-derived from the hub's metadata on every arrival.
                "issue_reply",
                # `value`: what this machine wrote the message about, for the conversation's app; a sender's is dropped.
                "value",
                # `guest_message` / `steer`: a ticket team conversation's screening reference and steer status,
                # re-derived from the hub's metadata on every arrival.
                "guest_message",
                "steer",
                # `ticket_event`: an act on a help-desk ticket, re-derived from the hub's metadata like `steer`.
                "ticket_event",
                "desk_reply",
                # `app`: an app message's status and header line, written by this machine when it posts one.
                "app",
                # `message_processing`: this machine's classification, tag provenance and automation queue.
                "message_processing",
                # `draft_options`: an unsent draft's composer thread and send choices.
                "draft_options",
                # `share_config`: how this machine packs the body it sends; a receiver reads the bundle itself.
                "share_config",
            ],
            # Per-device stream inbox state: travels outward, but a hub refresh must not reset it.
            [
                "asset_occurrences",
                "asset_ref",
                "body_status",
                "fetched_at",
                "is_archived",
                "is_read",
                "prompt_auto_handled",
                "received_at",
                "remote",
                "system",
            ],
            # `body_status` is an enum the filler leaves None — it is still pinned by
            # the LOCAL_ONLY assertion above, just not by the leak guard.
            # `origin` is a nested CloudOrigin model the filler leaves None —
            # the cloud record this message caches, absent on Flowpad-native ones.
            # `delivery_failure` is a nested HubFailure, None until a send fails.
            # `mark` is a nested MessageMarkSpec, None on a message that did nothing.
            # `invite` is a nested MessageInvite, None on every message but an invite.
            # `message_processing` is a nested MessageProcessing, None until the message is enrolled.
            # `guest_message` / `steer` are a nested GuestMessageRef / SteerRef, None but on those two kinds.
            # `draft_options` is a nested MessageDraftOptions, None on every message but a draft.
            # `share_config` is a nested MessageShareConfig, None unless the send named its settings.
            # `app` is a nested MessageAppSpec, None on every message but an app message.
            # `value` is a value of any registered kind, None on every message this machine wrote about nothing.
            [
                "app",
                "attachment",
                "body_status",
                "delivery_failure",
                "draft_options",
                "env_vars",
                "expand",
                "fs_storage_provider",
                "envelope",
                "guest_message",
                "invite",
                "kind",
                "last_active_at",
                "last_edited_at",
                "mark",
                "message_processing",
                "origin",
                "origin_local",
                "private_context_entities_",
                "reactions",
                "sender",
                "share_config",
                "shared_context_entities",
                "steer",
                "ticket_event",
                "value",
            ],
        ),
        (
            "flow_sdk.builtin.claude_session",
            "ClaudeSession",
            {},
            [],
            ["asset_occurrences", "asset_ref", "fetched_at", "received", "remote", "system"],
            [
                "env_vars",
                "expand",
                "fs_storage_provider",
                "origin",
                "last_active_at",
                "last_edited_at",
                "private_context_entities_",
                "shared_context_entities",
            ],
        ),
        (
            # `git_origin`: re-declared PRIVATE here (see Task above).
            "flow_sdk.builtin.message_attachment",
            "MessageAttachment",
            {},
            # `kept_files`, `stands_for`, `published_by`: what this machine found and fetched when it installed.
            ["kept_files", "origin", "published_by", "stands_for"],
            BASE_LOCAL_ONLY,
            [
                "env_vars",
                "expand",
                "fs_storage_provider",
                "last_active_at",
                "last_edited_at",
                "origin",
                "private_context_entities_",
                "shared_context_entities",
            ],
        ),
        (
            # `hub_updated_date`: the hub revision this device last reconciled.
            # PRIVATE — a local sync watermark that must never travel back out.
            "flow_sdk.builtin.conversation",
            "Conversation",
            {},
            # `message_ids` joined `message_count` as PRIVATE: both are projections
            # of the pointer log, rebuilt locally and never accepted from the hub.
            # `owner`: whose stream inbox lists it — a fact about this machine's partition,
            # never the hub's (that is the roster's `owner` role).
            # `channel_source_id`: the local DataSource behind a source-backed
            # conversation — a row id in OUR database.
            # `is_unread`/`unread_count`/`archived`: this viewer's unread and archive, projected by
            # `stream_inbox.recompute_unread`.
            # `channel_spec`: the channel's traits, derived locally from `channel` — never travels.
            # `address`/`started_at`/`ended_at`: who a channel conversation is with and when it ran —
            # stamped by the local projection from the channel's own messages.
            # `room`: the room it is held in, as the channel names it — stamped by the local projection.
            # `participants`/`untrusted_count`: the same people with their names, and how many of them the
            # user has a held message from — trust is this machine's own.
            # `channel_provider`: the driver behind the channel (two drivers speak `whatsapp`) — local.
            # `awaits_hub`/`origin_project_id`: an ask for help captured here for the hub, and the
            # project it was asked from — this machine's bookkeeping until delivery.
            # `channel_answered`: whether anything here answers the channel — stamped by the local projection.
            # `updated_date`: local recency (the hub clock is `hub_updated_date`).
            # `archived_at`/`dismissed_at`: this viewer's own archive/dismiss — never travel.
            # `marks`: the chips a local source puts on the whole conversation — local.
            # `plan_sessions_indexed_at`: when this machine last linked plan sessions — local.
            # `required_app`: which app here is the one the conversation needs — this machine's.
            # `attachment_count`: a projection of the messages' files, like `message_count`.
            [
                "hub_updated_date",
                "message_ids",
                "attachment_count",
                "owner",
                "parent_conversation_id",
                "filing",
                "channel_source_id",
                "is_unread",
                "unread_count",
                "archived",
                "needs_you_message",
                "channel_spec",
                "address",
                "participants",
                "room",
                "untrusted_count",
                "blocked",
                "sender_contact",
                "started_at",
                "ended_at",
                "channel_provider",
                "awaits_hub",
                "origin_project_id",
                "channel_answered",
                "updated_date",
                "archived_at",
                "dismissed_at",
                "marks",
                "required_app",
                "plan_sessions_indexed_at",
            ],
            BASE_LOCAL_ONLY,
            # `message_count`/`message_ids` are projections; Conversation's setattr
            # guard refuses them, which is itself the policy under test elsewhere.
            [
                "env_vars",
                "expand",
                "fs_storage_provider",
                "origin",
                # `owner` is a TypeId: the harness cannot invent one, and nothing
                # should — it is stamped by the thread that mints the conversation.
                "owner",
                # StrEnums, like `kind`: the harness fills strings, not members.
                "kind",
                "status",
                "last_active_at",
                "last_edited_at",
                # A list of mark values: the harness fills strings, not specs.
                "marks",
                # Yes, no or unknown: the harness fills plain bools, not optional ones.
                "assistant_enabled",
                "message_count",
                "message_ids",
                "attachment_count",
                # Guarded like a projection: only `set_archived` may write it.
                "archived_at",
                # A projection like `message_count`: only `recompute_unread` may write it.
                "is_unread",
                "unread_count",
                "archived",
                "needs_you_message",
                # Stamped by the local projection with `channel_source_id`, never by a caller.
                "channel_answered",
                # A list of profile values, and a projection like `unread_count`: only the trust recount writes it.
                "participants",
                "room",
                "required_app",
                "untrusted_count",
                "blocked",
                "sender_contact",
                # A filing value: the harness fills strings, not specs.
                "filing",
                "private_context_entities_",
                "shared_context_entities",
            ],
        ),
    ],
)
def test_seam_policy_per_type(module, name, kwargs, extra_private, local_only, unfillable):
    import importlib

    cls = getattr(importlib.import_module(module), name)
    inst, could_not_fill = _case(cls, **kwargs)

    # The derived set contains only names the type DECLARES, where the old
    # literal was a global superset. That is behaviour-identical — pydantic
    # ignores `exclude` entries a model doesn't have, which is why the literal
    # could carry `path`/`cwd`/`installed_root` for types that never had them —
    # so assert the difference is exactly the undeclared names, not a loosening.
    hub_read = HUB_READ_BY_TYPE.get(name, set())
    literal = (set(BASE_BUNDLE_EXCLUDE + extra_private) | NEWLY_DECLARED_PRIVATE) - hub_read
    declared = set(cls.model_fields) | set(cls.model_computed_fields)
    assert set(inst._local_fields()) == literal & declared
    assert (literal - set(inst._local_fields())) <= (literal - declared)
    # Derived per type now, so compare against the literal narrowed to what this
    # type declares, plus the fields the convergence newly withholds.
    # `extra_private` is a per-type PRIVATE re-declaration, which withholds from
    # BOTH seams — so it narrows the hub set exactly as it narrows the bundle one.
    hub_expected = (
        set(BASE_HUB_EXCLUDE) | CONVERGED_TO_PRIVATE | NEWLY_DECLARED_PRIVATE | set(extra_private) | hub_read
    ) & declared
    assert set(_base_hub_exclude(cls, inst)) == hub_expected
    # Ingress protection is now derived: PRIVATE ∪ HUB_WRITE. It is a superset
    # of the old hand-written LOCAL_ONLY_FIELDS (which listed only the fields
    # someone remembered), so assert containment plus the type's own additions.
    blocked = cls.fields_not_accepted_from_hub()
    assert set(local_only) & declared - hub_read <= blocked
    assert cls.fields_owned_by_hub() == ({"created_date", "updated_date"} - set(extra_private) | hub_read) & declared
    # Coverage honesty: a new field the filler can't populate must be handled,
    # not silently excluded from every assertion above.
    assert could_not_fill == sorted(unfillable)


def test_flow_message_stale_ignore_is_derived_not_listed():
    """`_STALE_IGNORE_FIELDS` is gone — `is_stale` derives it.

    The per-device state a hub refresh must not reset (`is_read`, `body_status`,
    …) is exactly what a touch-vs-change comparison has to ignore, so the second
    list was always the first list plus the clocks.
    """
    from flow_sdk.builtin.flow_message import FlowMessage

    assert not hasattr(FlowMessage, "_STALE_IGNORE_FIELDS")
    blocked = FlowMessage.fields_not_accepted_from_hub()
    assert {"is_read", "body_status", "draft_options", "prompt_auto_handled"} <= blocked


def test_folder_no_longer_needs_an_override_to_hide_its_local_path():
    """`path` is withheld by its declaration, so the override's pop was deleted.

    The base seam must still withhold it — that is the whole point of moving the
    rule to the field.
    """
    from flow_sdk.builtin.folder import Folder

    inst, _ = _case(Folder)
    assert "path" in Folder.fields_not_sent_to_hub()
    assert "path" not in inst._hub_body()
    popped, added = _override_delta(inst)
    assert popped == [] and added == []


def test_project_hub_body_override_strips_local_project_state():
    """`name` travels VERBATIM — there is deliberately no name→title mapping
    (a project rename fell through that seam; see Project._hub_body)."""
    from flow_sdk.builtin.project import Project

    inst, could_not_fill = _case(Project, name="p")
    popped, added = _override_delta(inst)
    # Every one of the override's pops (`shared_context_origins` left the model
    # with context folders moving to flow.json). `fs_storage_provider` is an enum the filler
    # leaves None, so `exclude_none` removes it before the pop can — the same
    # blind spot that hid Folder's `path`, here made explicit instead of assumed.
    assert "fs_storage_provider" in could_not_fill
    # `locale` is NOT here: the language a project is worked in travels with it,
    # so a recipient opens it in the language its author chose (unlike
    # `last_mode`, which is per-device UI state and stays home).
    # `fs_storage_mount_path` has dropped off this list: the base seam now
    # withholds it, so the override's pop is a no-op. The override is shrinking
    # toward the remainder that genuinely is not per-field policy.
    # The local project state (presence overlay, session counters, `last_mode`, …) is withheld by
    # its declarations now, so the override pops only what is not a declared field.
    assert popped == [
        "context_dir_infos",
        # Local absolute paths — the same reason `include_dirs` is here. The
        # frontend reads it from the local API; it must never reach the hub.
        "context_roots",
        "include_dirs",
        # This machine's project status (core/project_status): read from its instance file, never sent.
        "local_status",
    ]
    assert added == []
    assert "name" in inst._hub_body(), "the hub hosts a project's name verbatim"


def test_no_policy_field_leaks_into_either_seam():
    """General leak guard, both directions, on a fully-populated instance."""
    from flow_sdk.builtin.task import Task

    inst, _ = _case(Task, title="Ship")
    bundle = inst.to_common_json()
    assert [f for f in inst._local_fields() if f in bundle] == []
    hub = inst._hub_body()
    # `expand` is the one exception, and it is NOT a policy failure: the API
    # serializer re-injects computed/projection outputs AFTER `exclude` has been
    # applied (`to_common_json` avoids this with `skip_api_serializer`). It was
    # in the hub body before this refactor and still is — declaring it PRIVATE
    # changed nothing here. Suppressing it means changing the serializer context
    # for the whole hub body, which is a broader change than this seam.
    leaked = [f for f in _base_hub_exclude(Task, inst) if f in hub]
    assert leaked == ["expand"], f"unexpected leak: {leaked}"
