"""Filesystem contracts independent of application entities."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from flow_sdk.fs_store.fs_record import FSRecord
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.icons.own import own_icon

MANIFEST = "template.json"


LAYOUTS_DIR = "layouts"


COMMON_DIR = "common"


MEDIA_DIR = "media"


def _load_manifest(template_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read template.json as ``(metadata, data)``; both ``{}`` when absent,
    malformed, or flat (the two-section structure is mandatory)."""
    try:
        obj = json.loads((template_dir / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}, {}
    if not isinstance(obj, dict):
        return {}, {}
    meta, data = obj.get("metadata"), obj.get("data")
    return (
        meta if isinstance(meta, dict) else {},
        data if isinstance(data, dict) else {},
    )


def _scan_layouts(path: Path) -> list[str]:
    """Layout names = sorted ``layouts/*.html`` file stems."""
    layouts_dir = path / LAYOUTS_DIR
    if not layouts_dir.is_dir():
        return []
    return sorted(
        p.stem for p in layouts_dir.iterdir() if p.is_file() and p.suffix == ".html"
    )


def extract_deck_template(ref: FSRef, resolved_id: str) -> list[FSRecord]:
    """Parse a deck-template folder into a single FSRecord with denormalized
    layout data. The layouts on disk are the truth; the manifest's declared
    ``page_types`` ride along as semantic metadata."""
    path = ref._path
    if not path.is_dir() or not (path / MANIFEST).is_file():
        return []
    tpl_meta, tpl_data = _load_manifest(path)

    # Capsule wins (gen_id stamped it), else manifest id, else uuid5(path) — the
    # same precedence as the TypeInfo reader, so direct extraction agrees.
    layouts = _scan_layouts(path)
    raw_page_types = tpl_meta.get("page_types")
    page_types = (
        [str(p) for p in raw_page_types] if isinstance(raw_page_types, list) else []
    )

    name = tpl_meta.get("title") or path.name
    description = (
        tpl_meta.get("description")
        if isinstance(tpl_meta.get("description"), str)
        else ""
    )
    content = "\n".join(p for p in (name, description, *layouts) if p)

    metadata = {
        **tpl_meta,  # known template fields from the metadata section
        "layouts": layouts,
        "page_types": page_types,
        "num_layouts": len(layouts),
        "data": tpl_data,  # free template-level `data` section (use-case-owned)
    }
    # A manifest `id` is adopted (or ignored) into the authoritative record id
    # above; don't let a stale/foreign copy linger in stored metadata.
    metadata.pop("id", None)

    rec_kwargs: dict[str, Any] = {
        "type": RecordType.DECK_TEMPLATE,
        "id": resolved_id,
        "name": name,
        "status": "active",
        "content": content,
        "metadata": metadata,
        **own_icon(tpl_meta),
    }
    if description:
        rec_kwargs["description"] = description
    rec = FSRecord(**rec_kwargs)
    object.__setattr__(rec, "_asset_ref", FSRef(path.resolve()))
    return [rec]


def deck_template_asset_hash(ref: FSRef) -> int:
    """mtime across the template's authored content.

    A folder's own mtime does not move when a child file's *content* is edited,
    so stat the manifest plus every file under ``layouts/`` and ``common/``.
    ``media/`` can be arbitrarily large (video), so only its directory mtimes
    are statted — adding/removing media re-indexes; in-place binary edits are
    assumed not to happen. Mirrors ``dataset_asset_hash``.
    """
    base = ref._path
    ts = 0
    try:
        ts = max(ts, (base / MANIFEST).stat().st_mtime_ns)
    except OSError:
        pass
    for subdir in (LAYOUTS_DIR, COMMON_DIR):
        inner_dir = base / subdir
        if not inner_dir.is_dir():
            continue
        for inner in inner_dir.rglob("*"):
            try:
                ts = max(ts, inner.stat().st_mtime_ns)
            except OSError:
                pass
    media_dir = base / MEDIA_DIR
    if media_dir.is_dir():
        try:
            ts = max(ts, media_dir.stat().st_mtime_ns)
        except OSError:
            pass
        for inner in media_dir.iterdir():
            try:
                ts = max(ts, inner.stat().st_mtime_ns)
            except OSError:
                pass
    return ts
