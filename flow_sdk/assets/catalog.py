"""Filesystem asset catalog and transport values; callers supply scope context."""
from __future__ import annotations

import asyncio
import collections
import contextvars
from concurrent.futures import Future, ThreadPoolExecutor
from enum import Enum
from pathlib import Path

from pydantic import Field

from flow_sdk.assets.scanning import AssetScanIssue
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.schema.types import EntityType


class AssetSource(str, Enum):
    EMBEDDED = 'embedded'
    INLINE = 'inline'
    PROJECT_DIR = 'project_dir'
    USER_DIR = 'user_dir'
    WORKDIR = 'workdir'
    ADDITIONAL_DIR = 'additional_dir'
    CONTEXT_DIR = 'context_dir'
    SYSTEM = 'system'
    EXTERNAL = 'external'


class AssetUsageKind(str, Enum):
    TRANSCRIPT_FILE_READ = 'transcript_file_read'
    SKILL_INVOKED = 'skill_invoked'


class AssetEvidence(DataSpec):
    kind: AssetUsageKind
    path: str | None = None
    entry_id: str | None = None
    timestamp: str | None = None
    label: str | None = None


class AssetDescriptor(DataSpec):
    typeid: str
    source: AssetSource
    posix_path: str | None
    source_dir: str | None = None
    project_id: str | None = None
    usage: list[AssetEvidence] = Field(default_factory=list)
    remote: bool | None = None
    name: str | None = None
    invocation_name: str | None = None
    attached: bool = False
    available: bool = False
    present: bool = True
    parent_type_id: str | None = None
    attachable: bool | None = None

    def to_row(self) -> dict:
        return self.model_dump(mode='json')


class AssetCatalog(DataSpec):
    assets: list[AssetDescriptor]
    issues: list[AssetScanIssue] = Field(default_factory=list)


EXECUTABLE_ASSET_TYPES = (EntityType.SKILL, EntityType.SUBAGENT, EntityType.MCP)
READONLY_ASSET_SOURCES = frozenset(set(AssetSource) - {AssetSource.EMBEDDED, AssetSource.INLINE})


def is_readonly_source(source: AssetSource) -> bool:
    return source in READONLY_ASSET_SOURCES


def add_source_dir(pairs, seen, path, source):
    if path:
        key = str(Path(path).expanduser().resolve())
        if key not in seen:
            pairs.append((key, source))
            seen.add(key)


def source_match_for_asset(asset_path, ranked_sources):
    from fnmatch import fnmatchcase

    from flow_sdk.fs_store.schema_registry import SchemaRegistry

    path = Path(asset_path)
    for root, source in sorted(ranked_sources, key=lambda pair: -len(pair[0])):
        directory = Path(root)
        if path != directory and directory not in path.parents:
            continue
        if source == AssetSource.USER_DIR:
            # A home prefix alone does not make arbitrary checkouts user assets.
            relative = path.relative_to(directory).parts
            mounts = [Path(mount).parts for name in SchemaRegistry.get_all_types()
                      for mount in SchemaRegistry.get(name).scan_mounts]
            if not any(len(relative) >= len(parts) and all(fnmatchcase(value, pattern)
                       for value, pattern in zip(relative, parts)) for parts in mounts):
                continue
        return root, source
    return None


def descriptor_from_asset(asset, sources=(), *, attached=False, issues=None):
    from flow_sdk.assets.serialization import read_asset_parent

    match = source_match_for_asset(asset.path, sources)
    root, source = match if match else (None, AssetSource.EXTERNAL)
    try:
        parent = read_asset_parent(asset.path, asset.info)
    except (OSError, ValueError) as error:
        parent = None
        if issues is not None:
            issues.append(AssetScanIssue(path=asset.path, message=str(error)))
    return AssetDescriptor(typeid=str(asset.typeid), source=AssetSource.EMBEDDED if attached else source,
                           posix_path=str(asset.path), source_dir=root, project_id=asset.project_id,
                           name=asset.name, attached=attached, parent_type_id=str(parent) if parent else None)


def folders_for_sources(sources, project_id=None):
    from flow_sdk.assets.folder import AssetFolder
    return [AssetFolder(path=Path(path), project_id=project_id if source == AssetSource.PROJECT_DIR else None,
                        recursive=source in (AssetSource.PROJECT_DIR, AssetSource.CONTEXT_DIR))
            for path, source in sorted(sources, key=lambda pair: -len(pair[0])) if source != AssetSource.SYSTEM]


def catalog_from_folders(folders, sources, types):
    from flow_sdk.assets.folder import collect_asset_scan
    wanted = sorted({str(t) for t in types})
    result = collect_asset_scan([folder.model_copy(update={"types": wanted}) for folder in folders])
    issues = list(result.issues)
    assets = [descriptor_from_asset(asset, sources, issues=issues) for asset in result.assets
              if asset.typeid.type in types]
    return AssetCatalog(assets=assets, issues=issues)


# What makes two scans the same scan: the folders walked, the sources they are attributed to, the types kept.
ScanKey = collections.namedtuple("ScanKey", "folders sources types")

InflightScan = collections.namedtuple("InflightScan", "job future")

_inflight_scans: dict[ScanKey, InflightScan] = {}

# Callers awaiting each scan. A scan still queued when its last caller goes away is dropped.
_scan_waiters: collections.Counter[Future] = collections.Counter()

# One scan at a time, on a worker of its own: several at once take turns on the interpreter
# lock and starve the event loop (docs/breadcrumbs/asset_scan_one_at_a_time.md).
_scan_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="asset-scan")


async def scan_catalog(folders, sources, types) -> AssetCatalog:
    """Run one filesystem scan per distinct folder set at a time.

    A scan of a real checkout is seconds of thread-pool work, and every
    consumer that opens at once (asset manager, picker, project menu) asks for
    the same folders. Callers that arrive while a scan is running await that
    scan instead of starting another; nothing is cached past its completion,
    so a later call still sees the disk as it is. Scans of different folder
    sets or types queue behind each other (``_scan_worker``); a queued scan
    whose callers were all cancelled is dropped before it starts.
    """
    key = ScanKey(folders=tuple((str(f.path), f.project_id, f.recursive) for f in folders),
                  sources=tuple((str(p), s) for p, s in sources), types=tuple(sorted(map(str, types))))
    loop = asyncio.get_running_loop()
    scan = _inflight_scans.get(key)
    if scan is None or scan.future.cancelled() or scan.future.get_loop() is not loop:
        # ``copy_context().run`` keeps what ``asyncio.to_thread`` gave the scan: the caller's context.
        job = _scan_worker.submit(contextvars.copy_context().run, catalog_from_folders, folders, sources, types)
        scan = InflightScan(job=job, future=asyncio.wrap_future(job, loop=loop))
        _inflight_scans[key] = scan
        scan.future.add_done_callback(lambda done: _inflight_scans.pop(key, None) if _inflight_scans.get(key) is scan else None)
    _scan_waiters[scan.job] += 1
    try:
        return await asyncio.shield(scan.future)
    finally:
        _scan_waiters[scan.job] -= 1
        if not _scan_waiters[scan.job]:
            del _scan_waiters[scan.job]
            # Nobody is waiting any more: a scan that has not started never runs (a running or
            # finished one is left alone), so abandoned requests do not pile up before fresh ones.
            scan.job.cancel()


async def scan_path_asset_descriptors(sources, own_project_id, types, limit=10000, offset=0):
    result = await scan_catalog(folders_for_sources(sources, own_project_id), sources, types)
    return result.model_copy(update={"assets": result.assets[offset:offset + limit] if limit else result.assets[offset:]})
