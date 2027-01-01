"""Context relationship rows — the mirror of an entity's context, kept in step at save.

An entity's context is its two lists (``shared_context_entities``, ``private_context_entities_``)
plus any field its type declares in ``context_fields`` (a process's target, a frozen context's members). Those stay the
source of truth. On every save the driver hands the row's stored data and the data about to be
written to ``sync_context_rows``: unchanged context costs no SQL; changed context reads this
entity's outgoing ``context`` rows once and inserts / deletes / re-roles only what differs, so an
entry that stays keeps its ``created_date``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from functools import partial

from sqlalchemy import select

from flow_sdk.api.api_types.identifier import is_valid_uuid, mint_uuid
from flow_sdk.db.drivers.sqlite.connection import RelationshipSchema
from flow_sdk.flowpad_types.enums import BuiltInRelationshipTypes
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.data_spec.context_relation_spec import CONTEXT_CHANGED, CONTEXT_VIA_KEY, ContextVia

CONTEXT_TYPE = BuiltInRelationshipTypes.Context.value

#: list field -> (kind, side-data field holding each entry's role)
CONTEXT_LISTS: dict[str, tuple[str, str]] = {
    "shared_context_entities": ("shared", "shared_context_entity_data"),
    "private_context_entities_": ("private", "private_context_entity_data"),
}

Entries = dict[tuple[str, str, str], tuple[str, str]]  # (to_type, to_id, kind) -> (role, via)

#: How an entry came to be when nothing recorded it (``ContextVia``): a declared field is
#: structure; a list entry put there by a constructor (a launch's context) a person's action.
DECLARED_VIA: ContextVia = "static"
LIST_VIA: ContextVia = "user"


def _list_entry_via(tid: TypeId, entry: Mapping) -> str:
    """How a list entry came to be: as recorded, else read from what the entry carries — a harvested
    ``path`` means the system found it, a project is what the entity belongs to."""
    if entry.get(CONTEXT_VIA_KEY):
        return str(entry[CONTEXT_VIA_KEY])
    if entry.get("path"):
        return "dynamic"
    return DECLARED_VIA if tid.type == "project" else LIST_VIA


def declared_context_fields(cls: type | None) -> Mapping[str, str]:
    """The context fields an entity class declares (``Entity.context_fields``), ``{}`` for none."""
    return getattr(cls, "context_fields", None) or {}


def _is_entity(tid: TypeId) -> bool:
    """True when a reference has an entity's shape: a type name and a uuid. By shape, never by
    asking the registry — which classes are registered depends on what this process has imported,
    and a save in a lean process must not drop (and so delete) rows a full one wrote."""
    return is_valid_uuid(str(tid.id)) and tid.type.replace("_", "").isalnum()


def _typeid_of(ref: object, *, entity_only: bool = False) -> TypeId | None:
    """A stored reference as a TypeId: the object, its ``type-id`` string or its dict form.

    ``entity_only`` is for a declared context field, whose value may also be a path, a surface
    key or a synthetic id (``claude_session/<sid>``, ``capability-<kind>``): those name no
    entity and get no row."""
    if isinstance(ref, TypeId):
        tid = ref
    elif isinstance(ref, dict) and ref.get("type") and ref.get("id"):
        tid = TypeId(type=ref["type"], id=ref["id"])
    elif isinstance(ref, str) and TypeId.is_typeid(ref):
        tid = TypeId(ref)
    else:
        return None
    return tid if not entity_only or _is_entity(tid) else None


def _holds_no_context(raw: str, declared: Mapping[str, str]) -> bool:
    """True when stored entity JSON plainly holds no context — every context field absent or
    empty — so the caller can skip parsing it. Most saves are of such an entity."""
    for field in (*CONTEXT_LISTS, *declared):
        key = f'"{field}": '
        at = raw.find(key)
        while at != -1:  # every occurrence: the same key may sit in nested data too
            if not raw.startswith(("[]", "null", '""'), at + len(key)):
                return False
            at = raw.find(key, at + len(key))
    return True


def context_entries(data: Mapping | str | None, declared: Mapping[str, str]) -> Entries:
    """Every context entry the entity data holds, keyed by what it points at and how.
    ``data`` is the entity's data dict, or its stored JSON (parsed only when it holds context)."""
    out: Entries = {}
    if isinstance(data, str):
        data = None if _holds_no_context(data, declared) else json.loads(data)
    if not data:
        return out
    for field, (kind, side) in CONTEXT_LISTS.items():
        roles = data.get(side) or {}
        for ref in data.get(field) or []:
            tid = _typeid_of(ref)
            if tid is not None:
                entry = roles.get(str(tid)) if isinstance(roles, Mapping) else None
                entry = entry if isinstance(entry, Mapping) else {}
                out[(tid.type, str(tid.id), kind)] = (str(entry.get("role") or ""), _list_entry_via(tid, entry))
    for field, kind in declared.items():
        value = data.get(field)
        for ref in value if isinstance(value, list) else [value]:
            tid = _typeid_of(ref, entity_only=True)
            if tid is not None:
                out[(tid.type, str(tid.id), kind)] = ("", DECLARED_VIA)
    return out


async def announce_context_changed(ends: set[tuple[str, str]]) -> None:
    """Say ``context.changed`` for each of ``ends``."""
    from flow_sdk.tags import event_bus, ws_forward  # noqa: PLC0415
    from flow_sdk.tags.envelope import target_of  # noqa: PLC0415

    for end in ends:
        ws_forward.on_app_loop(partial(event_bus.emit, CONTEXT_CHANGED, target_of(*end), {}))


async def sync_context_rows(session, entity, stored: str | None, new_data: Mapping | str | None) -> set[tuple[str, str]]:
    """Bring ``entity``'s outgoing context rows in step with ``new_data`` (same session as the save).
    ``stored`` is the row's data JSON before this save, ``None`` for a new row. Answers both ends
    ``(type, id)`` of every entry added or removed, for ``announce_context_changed`` once it is committed.

    Writes ``RelationshipSchema`` rows directly, not through the relationship API: they must share
    the save's own transaction. Nothing caches these rows, so no cache is invalidated here."""
    declared = declared_context_fields(type(entity))
    wanted = context_entries(new_data, declared)
    if wanted == context_entries(stored, declared):
        return set()
    from_type, from_id = (entity.type or entity.get_type()).lower(), str(entity.id)
    wanted = {key: value for key, value in wanted.items() if key[1] != from_id}
    rows = (
        await session.execute(
            select(RelationshipSchema).where(RelationshipSchema.from_id == from_id, RelationshipSchema.type == CONTEXT_TYPE)
        )
    ).scalars().all()
    have = {(row.to_type, row.to_id, (json.loads(row.data) if row.data else {}).get("kind", "")): row for row in rows}
    now = datetime.now(UTC)
    by = getattr(entity, "updated_by", None) or getattr(entity, "created_by", None)
    moved = {key[:2] for key in have.keys() ^ wanted.keys()}
    for (to_type, to_id, kind), (role, via) in wanted.items():
        held = have.pop((to_type, to_id, kind), None)
        if held is None:
            session.add(RelationshipSchema(
                id=mint_uuid(), type=CONTEXT_TYPE, from_id=from_id, from_type=from_type, to_id=to_id, to_type=to_type,
                created_by=by, created_date=now, updated_by=by, updated_date=now, is_child=False, is_final=False,
                data=json.dumps({"kind": kind, "role": role, "via": via}),
            ))
        elif (extra := json.loads(held.data) if held.data else {}) != (updated := {**extra, "role": role, "via": via}):
            held.data, held.updated_date, held.updated_by = json.dumps(updated), now, by
    for row in have.values():
        await session.delete(row)
    return moved | {(from_type, from_id)} if moved else moved
