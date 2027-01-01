"""Interpret a clicked reference, then delegate to the shared display resolver.

Only activation reaches this module. Detection never stats files or indexes assets.
"""

from __future__ import annotations

import asyncio
import os
import re
from itertools import islice
from pathlib import Path
from urllib.parse import unquote, urlsplit

from flow_sdk.api.api_types.identifier import IdentifierType
from flow_sdk.core.display_target import (
    DisplayTargetKind,
    DisplayTargetNotFound,
    InvalidDisplayTarget,
    SeveralFiles,
    resolve_display_target,
)
from flow_sdk.core.entity.entity_model import Entity
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.data_spec.file_choices_spec import FileChoice, FileChoices


async def resolve_display_link(link: str, *, source: Entity | None, discover: bool) -> dict:
    raw = link.strip()
    if not raw or "\x00" in raw:
        raise InvalidDisplayTarget("Missing or invalid link")

    if raw.startswith(("/dock/", "/win/", "/dev/")):
        from flow_sdk.core.dock_address import parse_dock_url

        address = parse_dock_url(raw)
        if address is None:
            raise InvalidDisplayTarget("Invalid dock link")
        # dock_target performs the existence and view validation too.
        from flow_sdk.core.dock_address import dock_url

        result = await resolve_display_target(dock=dock_url(
            address.view_type, pointer=address.pointer, options=address.options, page=address.page,
        ).removeprefix("/dock/"))
        return result

    # A Windows drive is a path, not a URI scheme.
    uri = urlsplit(raw) if not re.match(r"^[A-Za-z]:[/\\]", raw) else None
    if uri and uri.scheme in ("http", "https"):
        if not uri.hostname:
            raise InvalidDisplayTarget("URL needs a hostname")
        return {"kind": DisplayTargetKind.URL, "url": raw}
    if uri and uri.scheme == "file":
        if uri.netloc not in ("", "localhost"):
            raise InvalidDisplayTarget("Only local file URLs are supported")
        raw = unquote(uri.path)
        if re.match(r"^/[A-Za-z]:/", raw):
            raw = raw[1:]
    elif uri and uri.scheme:
        # file.py:12 is a source position, not a URI scheme.
        if not re.search(r":\d+(?::\d+)?$", raw):
            raise InvalidDisplayTarget(f"Unsupported link protocol: {uri.scheme}")

    position = re.search(r"(?::(?P<line>\d+)(?::(?P<column>\d+))?|#L(?P<fragment>\d+))$", raw)
    options = {}
    if position:
        raw = raw[:position.start()]
        options["line"] = int(position["line"] or position["fragment"])
        if position["column"]:
            options["column"] = int(position["column"])
        if any(value < 1 for value in options.values()):
            raise InvalidDisplayTarget("Source positions start at 1")

    # Use the existing TypeId grammar, including named references.
    if "/" not in raw and "\\" not in raw:
        try:
            tid = TypeId(raw)
        except (ValueError, IndexError):
            tid = None
        # `<type>-<uuid>` and `<type>-@name` are entities, as in the UI's `link-kind.ts`. The other
        # forms are file names: `dock-loading.md` parses as the `loading` property of a `dock`.
        if tid and tid.identifier_type in (IdentifierType.UUID, IdentifierType.NAMED):
            return {**await resolve_display_target(typeid=raw), **options}

    if source is not None:
        from flow_sdk.config import ComputeProviderType

        node = await source.link_node()
        if node is not None and node.node_provider_type != ComputeProviderType.LOCAL_MACHINE:
            raise InvalidDisplayTarget("File links on remote terminals are not supported yet")

    path = Path(raw).expanduser()
    if not path.is_absolute():
        roots = await source.link_roots() if source is not None else []
        path = _first_existing(path, roots) or await asyncio.to_thread(_find_by_name, path, roots)
    if not path.exists():
        raise DisplayTargetNotFound(f"File not found: {raw}")
    target = await resolve_display_target(path=str(path.resolve()), discover=discover)
    if path.is_dir() and target["kind"] == DisplayTargetKind.VFS:
        # A plain folder opens in the Files view, browsed at that folder.
        from flow_sdk.core.dock_address import ViewType, dock_url

        return await resolve_display_target(
            dock=dock_url(ViewType.EXPLORER, pointer=path.resolve().as_posix()).removeprefix("/dock/")
        )
    return {**target, **options}


def _first_existing(relative: Path, bases: list[str]) -> Path | None:
    """``relative`` under the first base where it exists."""
    candidates = (Path(base) / relative for base in dict.fromkeys(bases) if base)
    return next((candidate for candidate in candidates if candidate.exists()), None)


#: A base's search ends after this many folders (about a second); what it found by then is the answer.
_SEARCH_LIMIT = 30_000


def _find_by_name(relative: Path, bases: list[str]) -> Path:
    """The file named ``relative`` from any folder below the first base that has one.

    Raises ``SeveralFiles``, newest first, when that base has more than one. An agent names a file
    from the folder it moved to, which only the agent knows. Generated files count, so
    ``.gitignore`` is not read; dependency and build folders are skipped, and the home folder is
    never searched.
    """
    from flow_sdk.fs_store.gitignore import is_denylisted  # noqa: PLC0415
    from flow_sdk.fs_store.indexer.roots import is_home_or_ancestor  # noqa: PLC0415
    from flow_sdk.fs_store.indexer.walk import walk_entries  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    named = Path(*(part for part in Path(os.path.normpath(relative)).parts if part != ".."))
    home = Path(get_instance_settings().user_home)
    searched: set[Path] = set()  # a base is often a folder of the next one

    def skip(path: Path, _is_dir: bool, _stack: list) -> bool:
        return is_denylisted(path) or path in searched

    for base in dict.fromkeys(Path(base).resolve() for base in bases):
        if is_home_or_ancestor(base, home):
            continue
        walk = islice(walk_entries(base, gitignore=False, include_files=False, skip=skip), _SEARCH_LIMIT)
        found = [Path(file) for folder, *_ in walk if os.path.isfile(file := os.path.join(folder, named))]
        if len(found) > 1:
            found.sort(key=_modified, reverse=True)
            raise SeveralFiles(relative.name, FileChoices(files=[
                FileChoice(path=str(file), folder=file.parent.relative_to(base.parent).as_posix()) for file in found
            ]))
        if found:
            return found[0]
        searched.add(base)
    raise DisplayTargetNotFound(f"File not found in this session or project: {relative}")


def _modified(file: Path) -> float:
    try:
        return file.stat().st_mtime
    except OSError:
        return 0.0
