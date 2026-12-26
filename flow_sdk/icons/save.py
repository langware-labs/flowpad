"""Save an icon somebody made, put it on the thing it was made for, and take it back (docs/icons.md, "An icon somebody
makes").

One rule says where it goes: into the pack of the project that owns the thing, else into the person's own pack.
A tab's and a quick prompt's icon is the person's own look, so it goes to their pack wherever the thing lives. So does an
icon made for nothing in particular, which is saved for the chat that drew it and put on nothing.
Nothing is written before ``save_icon``: ``icon_places`` only answers, so whoever asks can show the place first.
"""

from __future__ import annotations

import errno
import json
import re
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import count
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from flow_sdk.assets.placement import AGENTIC_ASSETS_DIR
from flow_sdk.icons.own import PACK_FIELD, icon_field, set_icon
from flow_sdk.icons.registry import FAMILY, MANIFEST, icons, my_pack_kind, personal_pack_title, svg_text_problems
from flow_sdk.schema.data_spec.icon_draft_spec import IconSavedSpec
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
    #: What others call the pack, when its name does not say it.
    title: str = ""

    def file_for(self, name: str) -> Path:
        """The file an icon called ``name`` would become here, with its number when the name is in use."""
        folder, manifest = _pack_folder(self)
        return folder / "assets" / f"{_free_leaf(manifest, name)}.svg"

    def shown(self, file: Path) -> str:
        """``file`` as a person reads it: from the project's name, or from ``~``."""
        if self.to == "project":
            return str(Path(self.name) / file.relative_to(self.root))
        with suppress(ValueError):
            return str(Path("~") / file.relative_to(Path.home()))
        return str(file)


def _segment(name: str, fallback: str) -> str:
    """``name`` as one tag segment: ``Paper Plane!`` -> ``paper-plane``."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or fallback


async def icon_places(entity: "Entity", *, tab: bool = False) -> list[IconPlace]:
    """Where an icon made for ``entity`` (or for its ``tab``) can be saved, the default first."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.builtin.annotation import Annotation  # noqa: PLC0415
    from flow_sdk.builtin.asset_publishing import owning_project  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.core import Entity  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    note = isinstance(entity, Annotation)
    about = await Entity.load_by_type(entity.target_type, entity.target_id) if note else entity
    project = about if isinstance(about, Project) else await owning_project(about) if about else None
    me = await User.get_local()
    title = personal_pack_title(me.name if me else "")
    mine = IconPlace("mine", "My icons", get_instance_settings().user_asset_root, my_pack_kind(), title)
    if project is None or not project.fs_storage_mount_path or project.hidden:
        return [mine]
    root = Path(project.fs_storage_mount_path)
    name = project.name or root.name
    theirs = IconPlace("project", name, root, f"{_segment(name, 'project')}-icons")
    return [mine, theirs] if tab or note or isinstance(entity, AgenticProcess) else [theirs, mine]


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
    manifest = json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {
        "version": 1, "kind": kind, **({"title": place.title} if place.title else {}),
    }
    IconPackDocSpec.model_validate(manifest)
    manifest.setdefault("icons", [])
    return family / kind, manifest


def _free_leaf(manifest: dict[str, Any], name: str) -> str:
    """The name an icon called ``name`` gets in this pack: one in use gets a number."""
    used = {icon.get("kind") for icon in manifest["icons"]}
    return next(kind for kind in _numbered(_segment(name, "icon")) if kind not in used)


def check_drawing(svg: str, name: str) -> bool:
    """Whether the drawing takes the text's colour. Raises ``ValueError`` with everything that keeps it from being an
    icon."""
    file = f"{_segment(name, 'icon')}.svg"
    problems = svg_text_problems(svg, file)
    if not problems and ("viewBox" not in svg or 'xmlns="http://www.w3.org/2000/svg"' not in svg):
        problems = [f"{file}: <svg> needs a viewBox and xmlns=\"http://www.w3.org/2000/svg\", or it does not draw"]
    if problems:
        raise ValueError("; ".join(problems))
    return _tintable(svg)


def _tintable(svg: str) -> bool:
    """False when the drawing has colours of its own. Mixing them with ``currentColor`` raises: an icon that keeps its
    colours is drawn as a picture, where ``currentColor`` is black on a dark ground."""
    paints = set(_PAINT.findall(svg.lower())) - {"none", "inherit", "transparent"}
    if len(paints) > 1 and "currentcolor" in paints:
        own = ", ".join(sorted(paints - {"currentcolor"}))
        raise ValueError(f"the icon mixes currentColor with its own colours ({own}): use one or the other")
    return paints <= {"currentcolor"}


def _write_manifest(folder: Path, manifest: dict[str, Any]) -> None:
    from flow_sdk.assets.identity_carrier import dump_json_document  # noqa: PLC0415
    from flow_sdk.capsules.atomic import atomic_write  # noqa: PLC0415

    atomic_write(folder / MANIFEST, dump_json_document(manifest).encode("utf-8"), new_mode=0o644)


def _write_icon(place: IconPlace, svg: str, name: str) -> tuple[Path, str]:
    """Add the drawing to ``place``'s pack; the file it became and the icon's tag."""
    from flow_sdk.capsules.atomic import atomic_write  # noqa: PLC0415

    tintable = check_drawing(svg, name)
    folder, manifest = _pack_folder(place)
    leaf = _free_leaf(manifest, name)
    file = folder / "assets" / f"{leaf}.svg"
    manifest["icons"].append({"kind": leaf, "asset": f"assets/{leaf}.svg", "tintable": tintable})
    atomic_write(file, svg.encode("utf-8"), new_mode=0o644)
    _write_manifest(folder, manifest)
    return file, f"{manifest['kind']}.{leaf}"


async def _index_pack(folder: Path) -> None:
    """``notify``: every open window reloads its icons, so a new one draws at once."""
    from flow_sdk.fs_store.resolve import index_one, resolve_asset  # noqa: PLC0415

    await index_one(await resolve_asset(folder, write=True, type_name=FAMILY), notify=True)


async def _remove_icon(file: Path) -> None:
    """Take the icon drawn by ``file`` out of its pack. A pack that has none left goes too: an empty one means a family of
    built-in icons."""
    from flow_sdk.assets.folder import remove_husk  # noqa: PLC0415
    from flow_sdk.builtin.icon_pack import IconPack  # noqa: PLC0415

    folder = file.parent.parent
    manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    manifest["icons"] = [icon for icon in manifest["icons"] if icon.get("asset") != f"assets/{file.name}"]
    if manifest["icons"]:
        _write_manifest(folder, manifest)
        file.unlink(missing_ok=True)
        await _index_pack(folder)
        return
    file.unlink(missing_ok=True)
    (folder / MANIFEST).unlink()
    with suppress(OSError):  # somebody's own files are in it: they stay
        file.parent.rmdir()
    remove_husk(folder)
    icons.remove_asset_pack(folder)
    if row := await IconPack.get_one({"asset_ref": str(folder)}):
        await row.delete()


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


async def put_icon(entity: "Entity", icon: str, *, pack: str = "", tab: bool = False) -> tuple[str, str]:
    """Show ``icon`` on ``entity`` or its ``tab`` (empty: as it was before anybody chose one). ``pack`` names the pack of
    an icon that is not here. Answers the icon and pack it showed before."""
    from flow_sdk.builtin.annotation import Annotation  # noqa: PLC0415

    holder = await _tab_mark(entity) if tab else entity
    if isinstance(holder, Annotation):
        data = holder.data or {}
        if not icon and tab and not data.get("color"):
            await holder.delete()  # a tab mark that says nothing: the tab is as it was
        else:
            # Empty, not None: a field that is not sent stays what it was in an open window.
            holder.data = {**data, "icon": icon}
            await holder.save()
        return data.get("icon") or "", ""
    before = getattr(holder, icon_field(holder), None) or "", getattr(holder, PACK_FIELD, None) or ""
    await set_icon(holder, icon or None, pack=pack)
    return before


async def save_icon(entity: "Entity", svg: str, name: str, *, to: Owner | None = None, tab: bool = False) -> IconSavedSpec:
    """Save the drawing in one of ``icon_places`` (the default without ``to``) and show it on ``entity`` or its ``tab``.

    Raises ``ValueError`` with the reason when it cannot; the drawing is then in no pack."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.builtin.annotation import Annotation  # noqa: PLC0415

    only_saved = isinstance(entity, AgenticProcess) and not tab
    if not (only_saved or tab or isinstance(entity, Annotation)):
        icon_field(entity)  # raises when it can have none
    place = next((p for p in await icon_places(entity, tab=tab) if to in (None, p.to)), None)
    if place is None:
        raise ValueError("it is in no project: save it in My icons")
    await icons.sync_indexed()
    try:
        file, icon = _write_icon(place, svg, name)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
            raise ValueError(f"The {place.name} folder is read-only.") from exc
        raise
    try:
        await _index_pack(file.parent.parent)
        before, before_pack = ("", "") if only_saved else await put_icon(entity, icon, tab=tab)
    except Exception:
        await _remove_icon(file)
        raise
    return IconSavedSpec(icon=icon, to=place.to, place=place.name, file=str(file), before=before, before_pack=before_pack)


async def undo_save(entity: "Entity", saved: IconSavedSpec, *, tab: bool = False) -> None:
    """Put back what ``entity`` showed before ``saved``, and remove the file it became."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415

    if tab or not isinstance(entity, AgenticProcess):
        await put_icon(entity, saved.before, pack=saved.before_pack, tab=tab)
    if saved.file and Path(saved.file).is_file():
        await _remove_icon(Path(saved.file))
