"""Process catalog tests use filesystem truth, independently of indexed rows."""

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.assets.catalog import READONLY_ASSET_SOURCES, AssetSource, is_readonly_source, scan_path_asset_descriptors
from flow_sdk.assets.usage import AssetUsage, UsageResolution
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.instance_settings import reset_instance_settings


@pytest.fixture
def home(tmp_path, monkeypatch):
    path = tmp_path / 'home'
    path.mkdir()
    monkeypatch.setenv('FLOW_INSTANCE', 'test')
    monkeypatch.setenv('FLOWPAD_TEST_SANDBOX', str(path))
    reset_instance_settings()
    yield path
    reset_instance_settings()


def skill(root, name='probe', identity=None):
    path = root / '.claude/skills' / name
    path.mkdir(parents=True)
    (path / 'SKILL.md').write_text(f'---\nid: {identity or mint_uuid()}\nname: {name}\ndescription: Probe\n---\nInstructions.')
    return path


def process(root, **kwargs):
    return AgenticProcess(id=mint_uuid(), workdir=str(root), load_flowpad_assistant=False, **kwargs)


# User / workdir / added-folder attribution straight from disk lives in
# test_asset_board_scopes.py, with the rest of the source-per-scope world.


@pytest.mark.asyncio
async def test_nested_foreign_project_under_home_is_not_user_asset(home):
    personal = skill(home)
    skill(home / 'Documents/foreign-project')
    rows = await process(home).get_asset_descriptors()
    assert [r.posix_path for r in rows] == [str(personal)]


@pytest.mark.asyncio
async def test_inline_persona_is_configuration_not_fake_asset(home):
    value = process(home, cli_config={'agents_json': {'inline': {'prompt': 'Instructions'}}})
    assert await value.get_embedded_assets() == []
    assert await value.get_asset_descriptors() == []


@pytest.mark.asyncio
async def test_same_id_copies_and_overlapping_sources(home, tmp_path):
    identity = mint_uuid()
    paths = [skill(home, identity=identity), skill(tmp_path / 'work', identity=identity)]
    value = process(tmp_path / 'work', additional_dirs=[str(tmp_path / 'work')])
    rows = await value.get_asset_descriptors()
    assert {r.posix_path for r in rows} == set(map(str, paths))
    assert len({r.typeid for r in rows}) == 1


@pytest.mark.asyncio
async def test_removed_additional_scope_disappears(home, tmp_path):
    path = skill(tmp_path / 'extra')
    value = process(home, additional_dirs=[str(tmp_path / 'extra')])
    assert [r.posix_path for r in await value.get_asset_descriptors()] == [str(path)]
    value.additional_dirs = []
    assert await value.get_asset_descriptors() == []


@pytest.mark.asyncio
async def test_project_and_context_source_attribution_and_pagination(tmp_path):
    left = skill(tmp_path / 'project')
    right = skill(tmp_path / 'context')
    sources = [(str(tmp_path / 'project'), AssetSource.PROJECT_DIR), (str(tmp_path / 'context'), AssetSource.CONTEXT_DIR)]
    rows = (await scan_path_asset_descriptors(sources, 'project-id', ['skill'])).assets
    assert {r.posix_path: (r.project_id, r.source_dir) for r in rows} == {str(left): ('project-id', str(tmp_path / 'project')), str(right): (None, str(tmp_path / 'context'))}
    assert (await scan_path_asset_descriptors(sources, 'project-id', ['skill'], limit=1, offset=1)).assets == rows[1:]


@pytest.mark.asyncio
async def test_executable_list_excludes_ordinary_documents(home):
    (home / 'note.md').write_text('# Notes')
    assert await process(home).get_asset_descriptors() == []


@pytest.mark.asyncio
async def test_public_asset_folders_carry_explicit_roots(home, tmp_path):
    extra = tmp_path / 'extra'
    value = process(home, additional_dirs=[str(extra)])
    assert {folder.path for folder in await value.get_asset_folders()} == {home, extra}


def test_readonly_source_partition():
    assert READONLY_ASSET_SOURCES == frozenset(source for source in AssetSource if is_readonly_source(source))
    assert not is_readonly_source(AssetSource.EMBEDDED)
    assert is_readonly_source(AssetSource.EXTERNAL)


@pytest.mark.asyncio
async def test_pending_worker_configuration_keeps_unresolved_history(home, monkeypatch):
    from flow_sdk.assets.catalog import AssetEvidence, AssetUsageKind
    value = process(home, pty_mode=True, restart_required=True, shell_id=mint_uuid())
    usage = AssetUsage(reference='plugin:deleted', resolution=UsageResolution.UNBOUND,
                       evidence=[AssetEvidence(kind=AssetUsageKind.SKILL_INVOKED)])
    async def used(self): return [usage]
    monkeypatch.setattr(AgenticProcess, 'get_used_assets', used)
    result = (await value.get_assets_action()).data
    assert result['assets'] == []
    assert result['unresolved_usage'][0]['reference'] == 'plugin:deleted'
    assert result['availability_error']


def test_legacy_embedded_agent_ids_key_is_adopted():
    value = AgenticProcess.model_validate({'id': mint_uuid(), 'embedded_agent_ids': ['persona']})
    assert value.embedded_subagent_ids == ['persona']


@pytest.mark.asyncio
async def test_system_root_attribution_is_explicit_and_own_project_remains_visible(tmp_path):
    from flow_sdk.assets.asset import Asset
    from flow_sdk.assets.catalog import descriptor_from_asset
    root = tmp_path / 'assistant'
    path = skill(root)
    sources = [(str(tmp_path), AssetSource.USER_DIR), (str(root), AssetSource.SYSTEM)]
    assert descriptor_from_asset(Asset.from_path(path), sources).source == AssetSource.SYSTEM
    assert (await scan_path_asset_descriptors(sources, '', ['skill'])).assets == []
    rows = (await scan_path_asset_descriptors([(str(root), AssetSource.PROJECT_DIR)], 'assistant-project', ['skill'])).assets
    assert rows[0].source == AssetSource.PROJECT_DIR and rows[0].project_id == 'assistant-project'


@pytest.mark.asyncio
async def test_folder_scan_diagnostics_do_not_erase_historical_usage(home, monkeypatch):
    from flow_sdk.assets.catalog import AssetEvidence, AssetUsageKind
    from flow_sdk.assets.folder import AssetScanError, AssetScanIssue
    value = process(home)
    usage = AssetUsage(reference='deleted', resolution=UsageResolution.MISSING, evidence=[AssetEvidence(kind=AssetUsageKind.SKILL_INVOKED)])
    async def used(self): return [usage]
    async def descriptors(self, **kwargs): raise AssetScanError([AssetScanIssue(path=home / 'bad', message='Malformed header')])
    monkeypatch.setattr(AgenticProcess, 'get_used_assets', used)
    monkeypatch.setattr(AgenticProcess, 'get_asset_catalog', descriptors)
    result = (await value.get_assets_action()).data
    assert result['unresolved_usage'][0]['reference'] == 'deleted'
    assert 'Malformed header' in result['availability_error']


@pytest.mark.asyncio
async def test_catalog_keeps_valid_assets_beside_scan_diagnostics(home):
    valid = skill(home)
    broken = valid.parent / 'broken'
    broken.symlink_to(home / 'missing', target_is_directory=True)
    catalog = await process(home).get_asset_catalog()
    assert [row.posix_path for row in catalog.assets] == [str(valid)]
    assert any(issue.path == broken for issue in catalog.issues)


@pytest.mark.asyncio
async def test_inventory_failure_keeps_valid_catalog_assets(home, monkeypatch):
    from flow_sdk.assets.asset_inventory import AssetInventoryError
    valid = skill(home)
    value = process(home)

    async def unavailable(self, process):
        raise AssetInventoryError('Provider inventory unavailable')

    monkeypatch.setattr(type(value.driver), 'available_assets', unavailable)
    payload = (await value.get_assets_action()).data
    assert [row['posix_path'] for row in payload['assets']] == [str(valid)]
    assert not payload['assets'][0]['available']
    assert payload['availability_error'] == 'Provider inventory unavailable'


@pytest.mark.asyncio
async def test_real_project_process_aggregates_project_and_context_folders(home, tmp_path):
    from flow_sdk.builtin.project import Project
    from tests.unit._project_deps import link_context_dirs
    project_root, context_root = tmp_path / 'project', tmp_path / 'context'
    project_skill, context_skill = skill(project_root), skill(context_root)
    project = await Project(id=mint_uuid(), name=f'assets-{mint_uuid()}', fs_storage_mount_path=str(project_root)).save()
    await link_context_dirs(project, [context_root])
    try:
        rows = await process(project_root, project_id=project.id).get_asset_descriptors()
        assert {r.posix_path: (r.source, r.project_id) for r in rows} == {
            str(project_skill): (AssetSource.PROJECT_DIR, str(project.id)), str(context_skill): (AssetSource.CONTEXT_DIR, None)}
    finally:
        await project.delete()


@pytest.mark.asyncio
async def test_transcript_only_document_retains_project_occurrence_context(home, tmp_path):
    from flow_sdk.builtin.project import Project
    from flow_sdk.transcript_analyzer.entries.file_read import FileReadEntry
    from tests.unit.test_process_used_assets import entry, transcript
    root = tmp_path / 'project'
    doc = root / 'docs/guide.md'
    doc.parent.mkdir(parents=True)
    doc.write_text('# Guide')
    project = await Project(id=mint_uuid(), name=f'assets-{mint_uuid()}', fs_storage_mount_path=str(root)).save()
    try:
        value = process(root, project_id=project.id)
        usages = await value.get_used_assets(transcript=transcript(tmp_path, entry(FileReadEntry, path=str(doc))))
        rows = await value.get_asset_descriptors(usages=usages)
        assert usages[0].asset.project_id == str(project.id)
        assert rows[0].source == AssetSource.PROJECT_DIR and rows[0].project_id == str(project.id)
    finally:
        await project.delete()


def test_home_prefix_does_not_claim_arbitrary_native_asset(home):
    from flow_sdk.assets.asset import Asset
    from flow_sdk.assets.catalog import descriptor_from_asset
    path = home / 'embedded-source'
    path.mkdir()
    (path / 'SKILL.md').write_text(f'---\nid: {mint_uuid()}\nname: source\ndescription: Source\n---\nBody')
    assert descriptor_from_asset(Asset.from_path(path), [(str(home), AssetSource.USER_DIR)]).source == AssetSource.EXTERNAL


@pytest.mark.asyncio
async def test_scan_failure_retains_usage_occurrence_name_and_source(home, tmp_path, monkeypatch):
    from flow_sdk.assets.asset import Asset
    from flow_sdk.assets.catalog import AssetEvidence, AssetUsageKind
    from flow_sdk.assets.folder import AssetScanError, AssetScanIssue
    first = skill(tmp_path / 'work', 'copy-one')
    second = skill(tmp_path / 'work', 'copy-two', identity=Asset.from_path(first).typeid.id)
    value = process(tmp_path / 'work')
    usage = AssetUsage(asset=Asset.from_path(second), reference=str(second / 'SKILL.md'), resolution=UsageResolution.RESOLVED,
                       evidence=[AssetEvidence(kind=AssetUsageKind.TRANSCRIPT_FILE_READ)])
    async def used(self): return [usage]
    async def descriptors(self, **kwargs): raise AssetScanError([AssetScanIssue(path=tmp_path / 'broken', message='Malformed')])
    monkeypatch.setattr(AgenticProcess, 'get_used_assets', used)
    monkeypatch.setattr(AgenticProcess, 'get_asset_catalog', descriptors)
    result = (await value.get_assets_action()).data
    assert 'Malformed' in result['availability_error']
    assert result['assets'][0]['source'] == AssetSource.WORKDIR.value
    assert result['assets'][0]['name'] == 'copy-two'


@pytest.mark.asyncio
@pytest.mark.parametrize("header", ["tags: [unclosed", "parent_type_id: not-a-typeid"])
async def test_bad_optional_metadata_retains_catalog_and_reports_issue(home, tmp_path, header):
    root = tmp_path / "work"
    healthy = skill(root, "healthy")
    malformed = skill(root, "malformed")
    body = malformed / "SKILL.md"
    original = f"---\nname: malformed\n{header}\n---\nReadable body\n"
    body.write_text(original)
    catalog = await process(root).get_asset_catalog(usages=[])
    assert {row.posix_path for row in catalog.assets} == {str(healthy), str(malformed)}
    assert any(issue.path == malformed for issue in catalog.issues)
    assert next(row for row in catalog.assets if row.posix_path == str(malformed)).parent_type_id is None
    assert body.read_text() == original


@pytest.mark.asyncio
async def test_project_dir_scan_skips_gitignored_and_vendor_trees(tmp_path):
    # A live worker's workdir is scanned as a recursive PROJECT_DIR; a real
    # checkout puts most of its files under ignored build/vendor trees.
    def bare_skill(path):
        path.mkdir(parents=True)
        (path / 'SKILL.md').write_text(f'---\nid: {mint_uuid()}\nname: {path.name}\ndescription: Probe\n---\nInstructions.')
        return path
    project = tmp_path / 'project'
    kept = bare_skill(project / 'src' / 'kept')
    (project / '.gitignore').write_text('generated/\n')
    bare_skill(project / 'generated' / 'ignored')
    bare_skill(project / 'ui' / 'node_modules' / 'pkg' / 'vendored')
    rows = (await scan_path_asset_descriptors([(str(project), AssetSource.PROJECT_DIR)], 'project-id', ['skill'])).assets
    assert [r.posix_path for r in rows] == [str(kept)]


@pytest.mark.asyncio
async def test_concurrent_scans_of_one_folder_set_share_a_single_walk(tmp_path):
    import asyncio

    from flow_sdk.assets.catalog import folders_for_sources, scan_catalog
    skill(tmp_path / 'project')
    sources = [(str(tmp_path / 'project'), AssetSource.PROJECT_DIR)]
    folders = folders_for_sources(sources, 'project-id')
    first, second = await asyncio.gather(scan_catalog(folders, sources, ['skill']), scan_catalog(folders, sources, ['skill']))
    assert first is second and len(first.assets) == 1
    # Nothing is cached past completion: a later call walks the disk again.
    later = await scan_catalog(folders, sources, ['skill'])
    assert later is not first and later.assets == first.assets


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.asset_scan_one_at_a_time.rules: FAILING? two catalog scans ran at
#       once - read this tag's rules before touching scan_catalog or _scan_worker
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_scans_of_different_types_run_one_at_a_time(tmp_path, monkeypatch):
    # Different type sets are different scans (no sharing), started together the way the
    # asset navigator starts them. They must queue: several at once starve the event loop.
    import asyncio
    import threading

    from flow_sdk.assets import catalog
    skill(tmp_path / 'project')
    sources = [(str(tmp_path / 'project'), AssetSource.PROJECT_DIR)]
    folders = catalog.folders_for_sources(sources, 'project-id')
    real_scan = catalog.catalog_from_folders
    guard = threading.Lock()
    all_started = threading.Event()
    running: list[int] = []
    peaks: list[int] = []

    def watched_scan(*args):
        # The real scan, with a count of how many are inside it at once. It holds its place
        # until every scan has been asked for, so scans allowed to overlap do overlap here.
        with guard:
            running.append(1)
            peaks.append(len(running))
        try:
            all_started.wait()
            return real_scan(*args)
        finally:
            with guard:
                running.pop()

    monkeypatch.setattr(catalog, 'catalog_from_folders', watched_scan)
    wanted = [['skill'], ['skill', 'subagent'], ['skill', 'markdown'], ['skill', 'spec']]
    scans = [asyncio.ensure_future(catalog.scan_catalog(folders, sources, types)) for types in wanted]
    # The loop runs callbacks in order: this one comes after the four scans were handed to their
    # worker, and (were they on the loop's default pool) queues behind them there.
    loop = asyncio.get_running_loop()
    loop.call_soon(loop.run_in_executor, None, all_started.set)
    results = await asyncio.gather(*scans)
    assert [len(result.assets) for result in results] == [1, 1, 1, 1]
    assert peaks == [1, 1, 1, 1]


@pytest.mark.asyncio
async def test_queued_scan_nobody_waits_for_never_runs(tmp_path, monkeypatch):
    # The navigator re-asks on navigation and the old requests are cancelled. A scan still
    # queued then must not run, or abandoned scans pile up in front of the fresh one.
    import asyncio
    import threading

    from flow_sdk.assets import catalog
    skill(tmp_path / 'project')
    sources = [(str(tmp_path / 'project'), AssetSource.PROJECT_DIR)]
    folders = catalog.folders_for_sources(sources, 'project-id')
    real_scan = catalog.catalog_from_folders
    first_started = threading.Event()
    release = threading.Event()
    scanned: list[list[str]] = []

    def watched_scan(scan_folders, scan_sources, types):
        scanned.append(types)
        first_started.set()
        release.wait()
        return real_scan(scan_folders, scan_sources, types)

    monkeypatch.setattr(catalog, 'catalog_from_folders', watched_scan)
    loop = asyncio.get_running_loop()
    running = asyncio.ensure_future(catalog.scan_catalog(folders, sources, ['skill']))
    queued = asyncio.ensure_future(catalog.scan_catalog(folders, sources, ['skill', 'subagent']))
    # Both were asked for before this wait is handed to a thread: one runs, one is queued.
    await loop.run_in_executor(None, first_started.wait)
    queued.cancel()
    with pytest.raises(asyncio.CancelledError):
        await queued
    release.set()
    assert len((await running).assets) == 1
    # The worker has one thread: once this runs, anything queued before it has run too.
    await loop.run_in_executor(catalog._scan_worker, release.is_set)
    assert scanned == [['skill']]


@pytest.mark.asyncio
async def test_live_worker_snapshot_scan_of_a_checkout_prunes_ignored_trees(home, tmp_path):
    # The live-worker branch: inventory_process_view freezes the launched
    # workdir as a RECURSIVE project source. On a checkout-shaped tree that is
    # where an unpruned walker turns a poll into a node_modules scan.
    from flow_sdk.builtin.agentic_process import session_status as ss
    from flow_sdk.builtin.agentic_process.asset_availability import inventory_process_view
    from flow_sdk.builtin.project import Project
    from tests.fixtures.checkout_tree import build_checkout_tree

    tree = build_checkout_tree(tmp_path / 'checkout')
    project = Project(id=Project.derive_id_for_path(str(tree.root)), name='checkout', fs_storage_mount_path=str(tree.root))
    await project.save()
    try:
        value = process(tree.root, project_id=str(project.id), pty_mode=True, shell_id=mint_uuid(), status=ss.READY)
        value.last_started_snapshot = value._restart_snapshot_payload()
        inspection = await inventory_process_view(value)
        assert inspection.__dict__.get('_asset_inventory_snapshot')
        catalog = await inspection.get_asset_catalog()
        found = {row.posix_path for row in catalog.assets}
        assert found == {str(path) for path in tree.visible}
        assert not found & {str(path) for path in tree.hidden}
    finally:
        await project.delete()
