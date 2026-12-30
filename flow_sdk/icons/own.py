"""A thing's own icon: what its file says, and the one place that writes it (docs/icons.md, "A thing with an icon of
its own").

Two keys travel together: the icon, and the icon pack it comes from when Flowpad does not ship that pack. The second is
what makes an icon somebody drew shareable: the asset needs the pack, so sharing the asset brings it along.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Optional

from flow_sdk.icons.registry import FAMILY, icons

if TYPE_CHECKING:
    from flow_sdk.core import Entity

PACK_FIELD = "icon_pack"
#: Scopes nobody edits: what comes with Flowpad or with a plugin. An update would undo the change.
_SHIPPED = {"system": "Flowpad", "plugin": "a plugin"}


def own_icon(header: Mapping[str, Any]) -> dict[str, str]:
    """The two keys a document's ``header`` says, for a parser of a type with no ``asset_spec``. A key it does not say is
    empty, so a row whose file lost its icon loses it too."""
    said = {key: header.get(key) for key in ("icon", PACK_FIELD)}
    return {key: value if isinstance(value, str) else "" for key, value in said.items()}


def icon_field(entity: "Entity") -> str:
    """The field that holds ``entity``'s own icon. Raises ``ValueError`` when it can have none."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    info = SchemaRegistry.get(entity.get_type())
    if info is None or not info.icon_field:
        raise ValueError(f"a {entity.get_type()} has no icon of its own; its tab does")
    scope = getattr(entity, "scope", None) or entity._scope_from_path(getattr(entity, "page", ""))
    if owner := _SHIPPED.get(scope or ""):
        raise ValueError(f"it comes with {owner}, so its icon cannot change; its tab's can")
    return info.icon_field


async def set_icon(entity: "Entity", icon: Optional[str], *, pack: str = "") -> None:
    """Make ``icon`` the entity's own icon, in its file when it has one; without ``icon`` it shows its type's again.
    ``pack`` is the pack of an icon that is not here (its typeid); an icon that is here says its own."""
    from flow_sdk.assets.document import DocumentPatch, update_document  # noqa: PLC0415
    from flow_sdk.core.webapp import nano, page_access  # noqa: PLC0415
    from flow_sdk.fs_store.reindex import reparse_entity  # noqa: PLC0415

    field = icon_field(entity)
    await icons.sync_indexed()
    here = icons.pack_id(icon) if icon else ""
    said = {field: icon or "", PACK_FIELD: f"{FAMILY}-{here}" if here else pack}
    if page := getattr(entity, "page", ""):  # a nano-app: its page says it, and from now on which app it is
        before, after = await asyncio.to_thread(nano.write_manifest, Path(page), {"id": entity.id, **said})
        await page_access.follow_content(entity, before, after)
        await nano.app_at(page)
        return
    if getattr(entity, "asset_ref", None):  # its file says it
        main = entity.type_info.body_path_for(Path(str(entity.asset_ref)).resolve())
        patch = DocumentPatch(
            set_fields={key: value for key, value in said.items() if value},
            drop_fields=tuple(key for key, value in said.items() if not value),
        )
        await asyncio.to_thread(update_document, main, patch)
        if await reparse_entity(entity, write=False) is None:
            raise ValueError(f"{main.name} has a mistake in it, so Flowpad cannot show the new icon: fix the file first")
        return
    for key, value in said.items():
        if key in type(entity).model_fields:
            setattr(entity, key, value)
    await entity.save()
