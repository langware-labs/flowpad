"""Save an icon somebody made, and put it on the thing it was made for (docs/icons.md, "An icon somebody makes").

One rule says where it goes: into the pack of the project that owns the thing, else into the person's own pack.
A tab's and a quick prompt's icon is the person's own look, so it goes to their pack wherever the thing lives.
Nothing is written before ``save_icon``: ``icon_places`` only answers, so whoever asks can show the place first.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import count
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from flow_sdk.assets.placement import AGENTIC_ASSETS_DIR
from flow_sdk.icons.registry import FAMILY, MANIFEST, icons, svg_text_problems
from flow_sdk.schema.data_spec.icon_spec import IconPackDocSpec

if TYPE_CHECKING:
    from flow_sdk.builtin.annotation import Annotation
    from flow_sdk.core import Entity

Owner = Literal["mine", "project"]

#: A paint in a lower-case SVG: an attribute, a ``style`` declaration or a rule of a ``<style>``. Not a ``url(#gradient)``:
#: its stops are paints themselves.
_PAINT = re.compile(r"\b(?:fill|stroke|stop-color)\s*[=:]\s*[\"']?\s*(?!url\()([^\"';}\s]+)")


@dataclass(frozen=True)
class IconPlace:
    """A pack an icon can be saved in."""

    to: Owner
    #: What a person calls it: ``My icons``, or the project's name.
    name: str
    root: Path
    #: The pack's folder name; also its tag namespace, unless somebody else's pack has it.
    pack: str


def _segment(name: str, fallback: str) -> str:
    """``name`` as one tag segment: ``Paper Plane!`` -> ``paper-plane``."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or fallback


async def icon_places(entity: "Entity", *, tab: bool = False) -> list[IconPlace]:
    """Where an icon made for ``entity`` (or for its ``tab``) can be saved, the default first."""
    from flow_sdk.builtin.annotation import Annotation  # noqa: PLC0415
    from flow_sdk.builtin.asset_publishing import owning_project  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.core import Entity  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    note = isinstance(entity, Annotation)
    about = await Entity.load_by_type(entity.target_type, entity.target_id) if note else entity
    project = about if isinstance(about, Project) else await owning_project(about) if about else None
    mine = IconPlace("mine", "My icons", get_instance_settings().user_asset_root, "my-icons")
    if project is None or not project.fs_storage_mount_path or project.hidden:
        return [mine]
    root = Path(project.fs_storage_mount_path)
    name = project.name or root.name
    theirs = IconPlace("project", name, root, f"{_segment(name, 'project')}-icons")
    return [mine, theirs] if tab or note else [theirs, mine]


def _numbered(name: str) -> Iterator[str]:
    """``name``, ``name-2``, ``name-3``, ..."""
    yield name
    yield from (f"{name}-{n}" for n in count(2))


def _pack_folder(place: IconPlace) -> tuple[Path, dict[str, Any]]:
    """The folder and manifest of ``place``'s pack; a new one takes a kind no other pack has."""
    family = place.root / AGENTIC_ASSETS_DIR / FAMILY
    taken = {pack.kind for pack in icons.packs}
    kind = next(k for k in _numbered(place.pack) if (family / k / MANIFEST).is_file() or k not in taken)
    file = family / kind / MANIFEST
    manifest = json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {"version": 1, "kind": kind}
    IconPackDocSpec.model_validate(manifest)
    manifest.setdefault("icons", [])
    return family / kind, manifest


def _tintable(svg: str) -> bool:
    """False when the drawing has colours of its own. Mixing them with ``currentColor`` raises: an icon that keeps its
    colours is drawn as a picture, where ``currentColor`` is black on a dark ground."""
    paints = set(_PAINT.findall(svg.lower())) - {"none", "inherit", "transparent"}
    if len(paints) > 1 and "currentcolor" in paints:
        own = ", ".join(sorted(paints - {"currentcolor"}))
        raise ValueError(f"the icon mixes currentColor with its own colours ({own}): use one or the other")
    return paints <= {"currentcolor"}


def _write_icon(place: IconPlace, svg: str, name: str) -> tuple[Path, str]:
    """Add the drawing to ``place``'s pack; the pack's folder and the icon's tag. A name in use gets a number."""
    from flow_sdk.assets.identity_carrier import dump_json_document  # noqa: PLC0415
    from flow_sdk.capsules.atomic import atomic_write  # noqa: PLC0415

    leaf = _segment(name, "icon")
    problems = svg_text_problems(svg, f"{leaf}.svg")
    if not problems and ("viewBox" not in svg or 'xmlns="http://www.w3.org/2000/svg"' not in svg):
        problems = [f"{leaf}.svg: <svg> needs a viewBox and xmlns=\"http://www.w3.org/2000/svg\", or it does not draw"]
    if problems:
        raise ValueError("; ".join(problems))
    tintable = _tintable(svg)
    folder, manifest = _pack_folder(place)
    used = {icon.get("kind") for icon in manifest["icons"]}
    leaf = next(kind for kind in _numbered(leaf) if kind not in used)
    manifest["icons"].append({"kind": leaf, "asset": f"assets/{leaf}.svg", "tintable": tintable})
    atomic_write(folder / "assets" / f"{leaf}.svg", svg.encode("utf-8"), new_mode=0o644)
    atomic_write(folder / MANIFEST, dump_json_document(manifest).encode("utf-8"), new_mode=0o644)
    return folder, f"{manifest['kind']}.{leaf}"


async def _tab_mark(entity: "Entity") -> "Annotation":
    """The entity's tab mark, new when it has none: the row the tab's icon picker writes
    (``ui/src/hooks/use-entity-notes.ts``)."""
    from flow_sdk.builtin.annotation import Annotation  # noqa: PLC0415

    target = {"target_type": entity.get_type(), "target_id": str(entity.id), "subkind": "note"}
    marks = [note for note in await Annotation.get_all({"match": target}) if (note.data or {}).get("tab_color")]
    return max(marks, key=lambda note: note.iso_timestamp, default=None) or Annotation(
        **target,
        iso_timestamp=datetime.now(timezone.utc).isoformat(),
        data={"tab_color": True, "color": None, "icon_color": None},
    )


def _icon_field(entity: "Entity") -> str:
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    info = SchemaRegistry.get(entity.get_type())
    if info is None or not info.icon_field:
        raise ValueError(f"a {entity.get_type()} has no icon of its own; its tab does")
    return info.icon_field


async def save_icon(entity: "Entity", svg: str, name: str, *, to: Owner | None = None, tab: bool = False) -> dict[str, str]:
    """Save the drawing in one of ``icon_places`` (the default without ``to``) and show it on ``entity`` or its ``tab``.

    Raises ``ValueError`` with the reason, before anything is written, when it cannot."""
    from flow_sdk.builtin.annotation import Annotation  # noqa: PLC0415
    from flow_sdk.fs_store.reindex import reparse_entity  # noqa: PLC0415
    from flow_sdk.fs_store.resolve import index_one, resolve_asset  # noqa: PLC0415

    holder = await _tab_mark(entity) if tab else entity
    field = None if isinstance(holder, Annotation) else _icon_field(holder)
    place = next((p for p in await icon_places(entity, tab=tab) if to in (None, p.to)), None)
    if place is None:
        raise ValueError("it is in no project: save it in My icons")
    await icons.sync_indexed()
    folder, icon = _write_icon(place, svg, name)
    # `notify`: every open window reloads its icons, so the new one draws at once.
    await index_one(await resolve_asset(folder, write=True, type_name=FAMILY), notify=True)
    if field is None:
        holder.data = {**(holder.data or {}), "icon": icon}
        await holder.save()
    elif getattr(holder, "asset_ref", None):  # its file says it
        await asyncio.to_thread(holder.frontmatter.set, field, icon)
        await reparse_entity(holder, write=False)
    else:
        setattr(holder, field, icon)
        await holder.save()
    return {"icon": icon, "to": place.to, "place": place.name, "folder": str(folder)}
