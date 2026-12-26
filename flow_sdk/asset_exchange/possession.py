"""Which asset is meant, whether it is on this machine, and what it needs to work."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from flow_sdk.api.api_types.identifier import is_valid_entity_id
from flow_sdk.schema.data_spec.asset_exchange_spec import ExchangedAsset
from flow_sdk.tags.envelope import parse_target

if TYPE_CHECKING:
    from flow_sdk.builtin.message_attachment import MessageAttachment
    from flow_sdk.fs_store.schema_registry import TypeInfo


def exchangeable(type_name: str) -> "Optional[TypeInfo]":
    """The type, when its assets are files one person can give another."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    info = SchemaRegistry.get(type_name)
    return info if info is not None and info.main_subdir is not None and not info.singleton else None


def keeps_its_id(type_name: str) -> bool:
    info = exchangeable(type_name)
    return info is not None and info.keeps_its_id


def on_disk(entity: Any) -> bool:
    ref = str(getattr(entity, "asset_ref", "") or "")
    return bool(ref) and Path(ref).exists()


async def _origin_key(entity: Any) -> str:
    """``GitOrigin.key()`` of its place: the repository's address and the path in it, one git read."""
    from flow_sdk.fs_store.origin.git_origin import GitOrigin  # noqa: PLC0415
    from flow_sdk.utils.git import find_project_root, git_remote_url  # noqa: PLC0415

    def _key() -> str:
        place = Path(str(entity.asset_ref)).resolve()
        repo = find_project_root(str(place))
        url = git_remote_url(repo) if repo else ""
        origin = GitOrigin.from_url(url, rel_path=place.relative_to(repo).as_posix()) if url else None
        return origin.key() if origin is not None else ""

    return await asyncio.to_thread(_key)


async def describe(entity: Any) -> ExchangedAsset:
    """The asset as everyone in the conversation will speak of it."""
    if exchangeable(entity.get_type()) is None:
        raise ValueError(f"a {entity.get_type()} is not an asset people can give each other")
    shipped = entity.scope == "system"
    return ExchangedAsset(
        typeid=str(entity.typeid),
        name=str(getattr(entity, "name", None) or getattr(entity, "title", None) or entity.id),
        title=str(getattr(entity, "title", None) or ""),
        origin_key="" if shipped or keeps_its_id(entity.get_type()) else await _origin_key(entity),
        shipped=shipped,
    )


async def what_to_give(entity: Any) -> Any:
    """A configured message channel is somebody's account: what others can have is its channel type."""
    if entity.get_type() != "data_source":
        return entity
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    driver = await DataDriver.find(entity.provider or "")
    return driver if driver is not None and entity.channel and driver.sends else entity


async def entity_of(typeid: str) -> Any:
    """The row ``typeid`` names here, or None."""
    from flow_sdk.core import Entity  # noqa: PLC0415

    return await Entity.load_by_type(*parse_target(typeid))


async def copies_of(asset: ExchangedAsset) -> "list[MessageAttachment]":
    """The received copies of ``asset`` on this machine, from any conversation, installed or not."""
    from flow_sdk.builtin.message_attachment import MessageAttachment  # noqa: PLC0415

    rows = {
        str(row.id): row
        for query in ({"asset_type": asset.type, "asset_id": asset.id}, {"stands_for": asset.typeid})
        for row in await MessageAttachment.get_all(query) or []
    }
    return list(rows.values())


async def find_here(asset: ExchangedAsset) -> Any:
    """The asset on this machine, or None: by its id; by an install that says it is that asset; by its place in the
    same git repository; by its name when it ships with Flowpad."""
    from flow_sdk.app.actions.message_attachment_action import installed_entity  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    row = await entity_of(asset.typeid)
    if on_disk(row):
        return row
    for copy in await copies_of(asset):
        row = await installed_entity(copy) if copy.installed else None
        if on_disk(row):
            return row
    if not (asset.shipped or asset.origin_key):
        return None
    for row in await SchemaRegistry.get_entity_cls(asset.type).get_all({"name": asset.name}) or []:
        if not on_disk(row):
            continue
        if row.scope == "system" if asset.shipped else await _origin_key(row) == asset.origin_key:
            return row
    return None


def _inside(entity: Any, folder: Path) -> bool:
    return Path(str(entity.asset_ref)).resolve().is_relative_to(folder)


async def _named(type_name: str, name: str, near: Any) -> Any:
    """An asset another one names by its name: in the same project first, then the person's own."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    rows = [r for r in await SchemaRegistry.get_entity_cls(type_name).get_all({"name": name}) or [] if on_disk(r)]
    return next((r for r in rows if near.project_id and r.project_id == near.project_id), None) or next(
        (r for r in rows if r.scope in ("user", "system")), None
    )


async def _named_by(entity: Any) -> tuple[list[str], list[tuple[str, str]]]:
    """What ``entity`` says it uses: typeids, and ``(type, name)`` of what it names by name."""
    from flow_sdk.dependencies.resolve import asset_type_of, typeid_of  # noqa: PLC0415
    from flow_sdk.schema.data_spec.dependency_spec import DependencySpec  # noqa: PLC0415
    from flow_sdk.schema.data_spec.flow_json_spec import parse_id  # noqa: PLC0415

    typeids: list[str] = []
    names: list[tuple[str, str]] = []
    for type_name, field in (("skill", "skills"), ("mcp", "mcp_servers"), ("subagent", "subagents")):
        used = getattr(entity, field, None)
        for one in used if isinstance(used, (list, tuple)) else []:
            if is_valid_entity_id(str(one).removeprefix(f"{type_name}-")):
                typeids.append(str(one))
            elif isinstance(one, str):
                names.append((type_name, one))
    if getattr(entity, "icon_pack", None):  # its own icon was drawn by somebody, and is in their pack
        typeids.append(entity.icon_pack)
    if entity.get_type() == "data_source" and entity.provider:
        names.append(("data_driver", entity.provider))
    declared = getattr(entity, "dependencies", None)
    for dependency in (declared or {}).values() if isinstance(declared, dict) else []:
        ref = parse_id(DependencySpec.of(dependency).ref) if DependencySpec.of(dependency).ref else None
        if ref is not None and exchangeable(asset_type_of(ref) or ""):
            typeids.append(typeid_of(ref))
    return typeids, names


async def needs_of(entity: Any) -> tuple[list[Any], list[str]]:
    """What must come along for ``entity`` to work, all the way down: the assets that are here, and the typeids of
    those that are not. Left out: what lies in its own folder (it travels with it) and what ships with Flowpad."""
    root = Path(str(entity.asset_ref)).resolve()
    here: dict[str, Any] = {}
    missing: list[str] = []
    queue, seen = [entity], {str(entity.typeid)}
    while queue:
        one = queue.pop(0)
        typeids, names = await _named_by(one)
        found = [(t, await entity_of(t)) for t in typeids]
        found += [("", row) for type_name, name in names if (row := await _named(type_name, name, one)) is not None]
        for typeid, row in found:
            key = str(row.typeid) if row is not None else typeid
            if key in seen:
                continue
            seen.add(key)
            if not on_disk(row):
                missing.append(key)
                continue
            if row.scope == "system":
                continue
            queue.append(row)
            if not _inside(row, root):
                here[key] = row
    return list(here.values()), missing
