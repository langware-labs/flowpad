"""Indexer function: AGENT_PLUGIN discovery, the plugins a project makes."""
from __future__ import annotations

from pathlib import Path

from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.indexer.index_function import IndexerOptions
from flow_sdk.fs_store.record_types import RecordType


def plugin_files(root: Path) -> list[Path]:
    """The project's own ``plugin.json``, then one per ``plugins/<name>/``. The one place these paths are said."""
    from flow_sdk.schema.data_spec.agent_plugin_spec import PLUGIN_JSON  # noqa: PLC0415

    return [p for p in (root / PLUGIN_JSON, *sorted((root / "plugins").glob(f"*/{PLUGIN_JSON}"))) if p.is_file()]


def agent_plugin_fn(nodes: list[FSRef], opts: IndexerOptions) -> list[FSRef]:
    """Register on REAL_PROJECT_CWD and CWD_ROOT -> AGENT_PLUGIN. A release a project uses is not one it makes."""
    from flow_sdk.assets.types.agent_plugin import PLUGIN_IDENTITY  # noqa: PLC0415
    from flow_sdk.plugins.package import is_release  # noqa: PLC0415

    return [
        FSRef(path, record_type=RecordType.AGENT_PLUGIN, parent=node)
        for node in nodes
        for path in plugin_files(Path(node.path))
        if PLUGIN_IDENTITY.accepts(path) and not is_release(path.parent)
    ]
