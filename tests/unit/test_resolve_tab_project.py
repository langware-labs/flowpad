"""``resolve_tab_project`` — the ONE rule order a tab's project is decided by.

One row per scenario, real entities (session SQLite fixture), run through the
function itself and through ``target_project_id`` (``tab_owner_project``). The
frontend's ``resolveTabProject`` (ts_sdk/src/entities/tab.ts) mirrors this order.
Lens tabs are covered by test_lens_tab_project.py (needs on-disk recovery).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.claude_memory_entities import Docs
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.tab import Tab, _build_tab_list, ensure_tab, reconcile_tab_project, resolve_tab_project, tab_owner_project
from flow_sdk.core import Entity
from flow_sdk.fs_store.path_utils import canonical_posix_path

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval


def _ptr(view_type: str, pointer: str = "", **extra: object) -> str:
    return json.dumps({"viewType": view_type, "pointer": pointer, **extra})


def _vfs(path: Path) -> str:
    return f"vfs/compute_node-@local/{canonical_posix_path(str(path)).lstrip('/')}"


@dataclass
class World:
    a: Project  # owns doc_a; mount tmp/a
    b: Project  # a second project (caller / consumer)
    inner: Project  # nested mount tmp/a/inner
    doc_a: Docs
    folder_doc: Docs  # stamped with a project id that names no project (a non-project folder's)
    a_dir: Path
    inner_dir: Path


@pytest.fixture
async def world(tmp_path: Path) -> World:
    a_dir, b_dir = tmp_path / "a", tmp_path / "b"
    inner_dir = a_dir / "inner"
    inner_dir.mkdir(parents=True)
    b_dir.mkdir()
    tag = uuid.uuid4().hex[:8]
    # Projects refuse to nest unless the outer one is hidden (a system project —
    # the shape a nested mount takes in practice, e.g. the workspace root).
    a = Project(name=f"a-{tag}", fs_storage_mount_path=str(a_dir), system=True)
    b = Project(name=f"b-{tag}", fs_storage_mount_path=str(b_dir))
    inner = Project(name=f"inner-{tag}", fs_storage_mount_path=str(inner_dir))
    for p in (a, b, inner):
        await p.save()
    doc_a = Docs(title=f"doc a {tag}", project_id=a.id)
    await doc_a.save()
    folder_doc = Docs(title=f"folder doc {tag}", project_id=str(uuid.uuid4()))
    await folder_doc.save()
    return World(a=a, b=b, inner=inner, doc_a=doc_a, folder_doc=folder_doc, a_dir=a_dir, inner_dir=inner_dir)


# (name, build(world) -> (pointer, target_type, target_id, opened_in), expected, expected_owner)
# ``expected*`` are attribute names on World ("a", "b", "inner"), "hint", or None.
TAG_CHARS = 8

SCENARIOS = [
    (
        "typeid asset plain open → asset's project",
        lambda w: (_ptr("assets", f"editor/markdown/typeid/markdown-{w.doc_a.id}"), "markdown", w.doc_a.id, None),
        "a", "a",
    ),
    (
        "vfs asset open → asset's project",
        lambda w: (_ptr("assets", f"editor/markdown/{_vfs(w.a_dir / 'x.md')}"), "markdown", w.doc_a.id, w.b.id),
        "a", "a",
    ),
    (
        "a stamp naming no project (a non-project folder) → its path decides",
        lambda w: (_ptr("assets", f"editor/markdown/{_vfs(w.inner_dir / 'x.md')}"), "markdown", w.folder_doc.id, None),
        "inner", "inner",
    ),
    (
        "a typeid asset stamped with a non-project folder id → Global",
        lambda w: (_ptr("assets", f"editor/markdown/typeid/markdown-{w.folder_doc.id}"), "markdown", w.folder_doc.id, w.b.id),
        None, None,
    ),
    (
        "unminted file in nested mount → deepest project",
        lambda w: (_ptr("assets", f"editor/code/{_vfs(w.inner_dir / 'deep' / 'f.py')}"), None, None, None),
        "inner", "inner",
    ),
    (
        "raw editor file path → enclosing project",
        lambda w: (_ptr("editor", canonical_posix_path(str(w.a_dir / "notes.txt"))), None, None, None),
        "a", "a",
    ),
    (
        "flow show: rebased asset of another project → presenting project, guest",
        lambda w: (_ptr("project", f"{w.b.id}/editor/markdown/typeid/markdown-{w.doc_a.id}"), "markdown", w.doc_a.id, None),
        "b", "a",
    ),
    (
        "flow show: raw unminted file of another project → presenting project, guest",
        lambda w: (_ptr("project", f"{w.b.id}/editor/code/{_vfs(w.a_dir / 'new.py')}"), None, None, None),
        "b", "a",
    ),
    (
        "assets list scoped to a project → that project",
        lambda w: (_ptr("assets", "", tabHash=f"assets|project:{w.a.id}"), None, None, w.b.id),
        "a", None,
    ),
    (
        "assets list scope all → Global, even with a stale target",
        lambda w: (_ptr("assets", "", tabHash="assets|all"), "markdown", w.doc_a.id, w.b.id),
        None, "a",
    ),
    (
        "hosted child assets|all|@host → Global (host suffix stripped)",
        lambda w: (_ptr("assets", "", tabHash="assets|all|@agentic_process-x"), "markdown", w.doc_a.id, None),
        None, "a",
    ),
    (
        "hosted child assets|project:B|@host → B, not the target's",
        lambda w: (_ptr("assets", "", tabHash=f"assets|project:{w.b.id}|@agentic_process-x"), "markdown", w.doc_a.id, None),
        "b", "a",
    ),
    (
        "scoped Assets EDITOR is content: its asset wins, not the scope",
        lambda w: (
            _ptr("assets", f"editor/markdown/typeid/markdown-{w.doc_a.id}", tabHash=f"assets|project:{w.b.id}"),
            "markdown", w.doc_a.id, None,
        ),
        "a", "a",
    ),
    (
        "project home (Project target) → that project",
        lambda w: (_ptr("project", w.a.id), "project", w.a.id, w.b.id),
        "a", "a",
    ),
    (
        "project landing pointer, no target → that project",
        lambda w: (_ptr("project", w.a.id), None, None, None),
        "a", None,
    ),
    (
        "dependency home → consumer project",
        lambda w: (
            _ptr("assets", f"editor/markdown/typeid/markdown-{w.doc_a.id}",
                 options={"providerProject": w.a.id, "consumerProject": w.b.id},
                 tabHash=f"dependency-home|{w.a.id}|{w.b.id}"),
            "markdown", w.doc_a.id, None,
        ),
        "b", "a",
    ),
    (
        "deleted project in pointer → falls through to the target",
        lambda w: (_ptr("project", f"{uuid.uuid4()}/editor/markdown/typeid/markdown-{w.doc_a.id}"), "markdown", w.doc_a.id, None),
        "a", "a",
    ),
    (
        "web page (target-less) → the client's active project",
        lambda w: (_ptr("web-app", "https://example.com"), None, None, w.b.id),
        "hint", None,
    ),
    (
        "existing projectless target ignores the client hint → Global",
        lambda w: ("__projectless_doc__", "markdown", "__projectless_doc__", w.b.id),
        None, None,
    ),
]


async def _resolve(pointer, target_type, target_id, *, opened_in):
    """A caller's shape: load the target, compute its owner, then apply the rule."""
    target = await Entity.load_by_type(target_type, target_id)
    owner = await tab_owner_project(pointer, target_type, target_id, target=target)
    return await resolve_tab_project(
        pointer, target_type, target_id, owner=owner, target_exists=target is not None, opened_in=opened_in
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "build", "expected", "expected_for_target"), SCENARIOS, ids=[s[0] for s in SCENARIOS])
async def test_rule_order(world: World, name, build, expected, expected_for_target) -> None:
    pointer, target_type, target_id, hint = build(world)
    if target_id == "__projectless_doc__":
        loose = Docs(title=f"loose {uuid.uuid4().hex[:8]}")
        await loose.save()
        target_id = loose.id
        pointer = _ptr("assets", f"editor/markdown/typeid/markdown-{loose.id}")

    def want(key):
        return hint if key == "hint" else (getattr(world, key).id if key else None)

    got = await _resolve(pointer, target_type, target_id, opened_in=hint)
    got_target = await tab_owner_project(pointer, target_type, target_id)
    assert (got, got_target) == (want(expected), want(expected_for_target)), name


@pytest.mark.asyncio
async def test_a_process_tab_follows_its_project_then_its_workdir(world: World) -> None:
    stamped = AgenticProcess(project_id=world.a.id, pty_mode=False)
    by_dir = AgenticProcess(workdir=str(world.inner_dir), pty_mode=False)
    for p in (stamped, by_dir):
        await p.save()
    for proc, expected in ((stamped, world.a.id), (by_dir, world.inner.id)):
        sub = f"agentic_process-{proc.id}"
        pointer = _ptr("shell", sub, tabHash=f"shell|{sub}")
        assert await _resolve(pointer, "agentic_process", proc.id, opened_in=world.b.id) == expected


@pytest.mark.asyncio
async def test_ensure_tab_stamps_the_rule_not_the_client(world: World) -> None:
    pointer = _ptr("assets", f"editor/markdown/typeid/markdown-{world.doc_a.id}")
    tab = await ensure_tab(pointer, target_type="markdown", target_id=world.doc_a.id, project_id=world.b.id)
    assert tab.project_id == world.a.id


@pytest.mark.asyncio
async def test_reconcile_leaves_a_scope_keyed_row_on_its_scope(world: World) -> None:
    """C2: a target re-stamp moves a plain tab, never a scope-keyed browser row."""
    scoped = await ensure_tab(
        _ptr("assets", "", tabHash=f"assets|project:{world.b.id}"),
        target_type="markdown", target_id=world.doc_a.id,
    )
    plain = await ensure_tab(
        _ptr("assets", f"editor/markdown/typeid/markdown-{world.doc_a.id}"),
        target_type="markdown", target_id=world.doc_a.id,
    )
    assert (scoped.project_id, plain.project_id) == (world.b.id, world.a.id)

    world.doc_a.project_id = world.inner.id
    await world.doc_a.save()  # Entity.save → reconcile_tab_project
    await reconcile_tab_project("markdown", world.doc_a.id, world.inner.id)

    assert (await Tab.get_by_id(scoped.id)).project_id == world.b.id
    assert (await Tab.get_by_id(plain.id)).project_id == world.inner.id


@pytest.mark.asyncio
async def test_a_tab_nested_in_a_session_is_in_the_sessions_project(world: World) -> None:
    """A click on another project's document inside a session named no project, so its tab
    was filed under the document's, and clicking it took the window out of the session's."""
    session = AgenticProcess(project_id=world.b.id, pty_mode=False)
    await session.save()
    sub = f"agentic_process-{session.id}"
    host = await ensure_tab(
        _ptr("vibe", sub, tabHash=f"shell|{sub}"), target_type="agentic_process", target_id=session.id
    )
    nested = await ensure_tab(
        _ptr("assets", f"editor/markdown/typeid/markdown-{world.doc_a.id}", tabHash=f"assets|all|@{sub}"),
        target_type="markdown", target_id=world.doc_a.id, parent_tab_id=host.id,
    )
    assert nested.project_id == world.b.id
    await reconcile_tab_project("markdown", world.doc_a.id, world.a.id)
    await ensure_tab(nested.pointer, target_type="markdown", target_id=world.doc_a.id)
    assert (await Tab.get_by_id(nested.id)).project_id == world.b.id

    # A row saved before this rule is listed right, as a guest of the session's project.
    await Tab._db.update_existing_data_fields(nested.id, Tab.get_type(), {"project_id": world.a.id})
    row = next(t for t in await _build_tab_list(world.b.id) if t.id == nested.id)
    assert (row.project_id, row.target_project_id) == (world.b.id, world.a.id)


@pytest.mark.asyncio
async def test_a_shown_app_opens_in_the_showing_sessions_project(world: World) -> None:
    """`flow show` of an app from another project, session not in Vibe: the UI asks
    for the session's project (placement.project_id). The tab must land in that
    strip, or it is created where the person isn't looking while show reports success."""
    from flow_sdk.builtin.faas.micro_app import WebApp  # noqa: PLC0415

    app = WebApp(name=f"demo-{uuid.uuid4().hex[:6]}", project_id=world.a.id)  # the app's own project
    await app.save()
    # The pointer `placeDockInProject` stores for the show (DockPointer.toJSON).
    pointer = _ptr("app", f"micro_app-{app.id}", presentedIn=world.b.id)  # the session's project
    tab = await ensure_tab(pointer, target_type="micro_app", target_id=app.id, project_id=world.a.id)
    assert tab.project_id == world.b.id
    assert tab.id in {t.id for t in await _build_tab_list(world.b.id)}  # the session's strip lists it


@pytest.mark.asyncio
async def test_a_shown_session_stays_until_it_is_opened_in_its_own_project(world: World) -> None:
    """A session shown in another project's strip is a guest there. Visiting its address moves
    nothing; "Open in <project>" (presented in its own project) takes the tab home for good."""
    session = AgenticProcess(project_id=world.a.id, pty_mode=False)
    await session.save()
    sub = f"agentic_process-{session.id}"

    async def visit(**extra: object) -> Tab:
        tab = await ensure_tab(_ptr("shell", sub, **extra), target_type="agentic_process", target_id=session.id)
        listed = await _build_tab_list(tab.project_id)
        return next(t for t in listed if t.id == tab.id)

    shown = await visit(presentedIn=world.b.id)
    assert (shown.project_id, shown.target_project_id) == (world.b.id, world.a.id)
    assert (await visit()).project_id == world.b.id
    assert (await visit(presentedIn=world.a.id)).project_id == world.a.id
    assert (await visit()).project_id == world.a.id


@pytest.mark.asyncio
async def test_a_shown_session_that_was_closed_reopens_where_it_is_opened(world: World) -> None:
    session = AgenticProcess(project_id=world.a.id, pty_mode=False)
    await session.save()
    sub = f"agentic_process-{session.id}"
    opened = {"target_type": "agentic_process", "target_id": session.id}
    shown = await ensure_tab(_ptr("shell", sub, presentedIn=world.b.id), **opened)
    await shown._soft_hide()
    assert (await ensure_tab(_ptr("shell", sub), **opened)).project_id == world.a.id
    assert shown.id in {t.id for t in await _build_tab_list(world.a.id)}


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.tab_uname_project.rules: FAILING? @uname project refs must resolve
#       to UUID before tab persistence/reap — read rules before editing
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_uname_addressed_project_tab_resolves_to_uuid_and_survives_reap(tmp_path: Path) -> None:
    """Opening ``/dock/project/@<uname>`` (e.g. ``@flowpad_assistant``) sends the
    ``@uname`` string as ``target_id`` and ``project_id``. Both ``resolve_tab_project``
    and ``ensure_tab`` must resolve ``@uname`` to the Project's canonical UUID so
    ``_reap_orphans`` (which checks ``Project.id IN (...)``) does not delete the tab."""
    tag = uuid.uuid4().hex[:TAG_CHARS]
    proj_dir = tmp_path / f"assistant-{tag}"
    proj_dir.mkdir()
    uname = f"assistant_{tag}"
    proj = Project(name=f"assistant-{tag}", uname=uname, fs_storage_mount_path=str(proj_dir))
    await proj.save()

    uname_ref = f"@{uname}"
    pointer = _ptr("project", uname_ref)

    # Direct rule checks (with target and landing-pointer-only).
    assert await tab_owner_project(pointer, "project", uname_ref) == proj.id
    assert await _resolve(pointer, "project", uname_ref, opened_in=uname_ref) == proj.id
    assert await _resolve(pointer, None, None, opened_in=None) == proj.id

    # Real new_tab call path: ensure_tab followed immediately by _build_tab_list (runs _reap_orphans).
    tab = await ensure_tab(pointer, target_type="project", target_id=uname_ref, project_id=uname_ref)
    assert tab.project_id == proj.id
    assert tab.target_id == proj.id
    listed = await _build_tab_list(tab.project_id)
    assert tab.id in {t.id for t in listed}



@pytest.mark.asyncio
async def test_the_flowpad_assistant_ref_resolves_to_the_project_id(tmp_path: Path) -> None:
    proj = await Project.get_by_uname("flowpad_assistant")
    if proj is None:
        proj = Project(name="flowpad_assistant", uname="flowpad_assistant", fs_storage_mount_path=str(tmp_path))
        await proj.save()
    ref = "@flowpad_assistant"

    loaded = await Entity.load_by_type("project", ref)
    assert loaded is not None and loaded.id == proj.id
    assert await _resolve(_ptr("project", ref), None, None, opened_in=None) == proj.id
