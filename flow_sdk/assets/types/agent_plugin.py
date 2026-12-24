"""``plugin.json`` read from disk: the manifest, and the row the index keeps of it."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from flow_sdk.assets.identity_carrier import JsonExtension
from flow_sdk.fs_store.fs_record import FSRecord
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.record_types import RecordType
from flow_sdk.schema.data_spec.agent_plugin_spec import FLOWPAD_EXTENSION, PluginManifestSpec

#: Another tool's ``plugin.json`` (Grafana, WordPress, ...) is told apart by this.
PLUGIN_IDENTITY = JsonExtension(namespace=FLOWPAD_EXTENSION, schema="agent-plugins.org/")


def manifest_of(data: Any) -> PluginManifestSpec:
    """The manifest in ``data``, with Flowpad's block lifted out of ``extensions``."""
    if not isinstance(data, dict):
        raise ValueError("plugin.json is not an object")
    extensions = data.get("extensions")
    block = extensions.get(FLOWPAD_EXTENSION) if isinstance(extensions, dict) else None
    author = data.get("author")
    return PluginManifestSpec.model_validate({
        **data,
        "author": author if isinstance(author, dict) else {"name": str(author or "")},
        "flowpad": block if isinstance(block, dict) else {},
    })


def read_manifest(path: Path) -> PluginManifestSpec | None:
    """The plugin in ``path``, or None when the file is not a readable plugin manifest."""
    if not PLUGIN_IDENTITY.accepts(path):
        return None
    try:
        return manifest_of(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, ValidationError):
        return None


def extract_agent_plugin(ref: FSRef, resolved_id: str) -> list[FSRecord]:
    path = Path(ref.path)
    manifest = read_manifest(path)
    if manifest is None:
        return []
    record = FSRecord(
        type=RecordType.AGENT_PLUGIN,
        id=resolved_id,
        name=manifest.name,
        description=manifest.description,
        status="active",
        content="\n".join(p for p in (manifest.name, manifest.description) if p),
        metadata={"version": manifest.version},
    )
    object.__setattr__(record, "_asset_ref", FSRef(path))
    return [record]
