"""Shared fixtures for unit tests that resolve Claude session transcripts."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.builtin.shell import Shell
from flow_sdk.compute.providers.desktop.provider import LocalComputeProvider
from flow_sdk.flowpad_types import RuntimeEnvironment
from flow_sdk.fs_store.indexer.functions import claude_sessions as _claude_sessions
from flow_sdk.fs_store.record_paths import (
    get_default_records_data_root,
    get_default_records_root,
    set_default_records_data_root,
    set_default_records_root,
)

CLAUDE_SID = "11111111-1111-4111-8111-111111111111"


# ---------------------------------------------------------------------------
# Shared git fixtures
# ---------------------------------------------------------------------------
#
# ~20 test files grew their own copy of these two helpers. New git tests use
# these; the existing copies are left alone rather than churned. They are here
# because the setup carries two non-obvious requirements a copy gets wrong:
#
#   * ``tests/conftest.py`` sandboxes HOME, so ``~/.gitconfig`` is invisible:
#     ``user.name``/``user.email`` MUST be set per repo or every commit fails.
#   * ``init.defaultBranch`` is likewise unset, so ``-b main`` MUST be explicit
#     or a machine defaulting to ``master`` silently breaks the fixture.


class LocalNode:
    """The smallest compute node ``GitRepo`` accepts: it runs the shell string here."""

    compute_provider = None

    async def run_command(self, command: str, background: bool = False, env=None):
        from flow_sdk.compute.providers.env_prefix import command_environment

        p = subprocess.run(
            ["/bin/sh", "-c", command], capture_output=True, text=True, env={**os.environ, **command_environment(env)}
        )
        return SimpleNamespace(all_stdout=p.stdout, all_stderr=p.stderr, exit_code=p.returncode)

    async def exists(self, path: str) -> bool:
        return Path(path).exists()

    async def write_files(self, path: str, data: bytes) -> list[str]:
        Path(path).write_bytes(data)
        return [path]

    async def delete_files(self, path: str) -> None:
        Path(path).unlink(missing_ok=True)


def git_cmd(path: Path, *args: str) -> str:
    """Run git in ``path`` and return trimmed stdout; raises on failure."""
    result = subprocess.run(["git", *args], cwd=path, capture_output=True, text=True, check=True)
    return result.stdout.strip()


@pytest.fixture
def git_remote(tmp_path: Path):
    """A bare repo plus a factory for checkouts wired to it.

    ``make_checkout()`` returns a working clone whose ``origin`` is the bare
    repo. Pass ``github_url=...`` to additionally install an ``insteadOf``
    rewrite, so code that insists on a canonical GitHub remote (the publish
    path) can be exercised without touching the network.
    """
    remote = tmp_path / "remote.git"
    remote.mkdir()
    git_cmd(remote, "init", "--bare", "-q", "-b", "main")

    def make_checkout(name: str = "repo", *, github_url: str | None = None, seed: bool = True) -> Path:
        repo = tmp_path / name
        repo.mkdir()
        git_cmd(repo, "init", "-q", "-b", "main")
        git_cmd(repo, "config", "user.name", "Test User")
        git_cmd(repo, "config", "user.email", "test@example.com")
        origin = github_url or remote.as_uri()
        if github_url:
            git_cmd(repo, "config", f"url.{remote.as_uri()}.insteadOf", github_url)
        git_cmd(repo, "remote", "add", "origin", origin)
        if seed:
            (repo / "README.md").write_text("seed\n", encoding="utf-8")
            git_cmd(repo, "add", ".")
            git_cmd(repo, "commit", "-q", "-m", "initial")
            git_cmd(repo, "push", "-q", "-u", "origin", "main")
        return repo

    return SimpleNamespace(path=remote, uri=remote.as_uri(), make_checkout=make_checkout)


# ---------------------------------------------------------------------------
# Shared LocalComputeProvider helpers (compute streaming + env tests)
# ---------------------------------------------------------------------------


@pytest.fixture
async def node():
    """A started local compute node; yields ``(provider, node_id)``."""
    provider = LocalComputeProvider()
    node_id = await provider.create_node("unit-test-node", RuntimeEnvironment(name="unit-test"))
    await provider.startup(node_id)
    try:
        yield provider, node_id
    finally:
        await provider.shutdown(node_id)


@pytest.fixture(params=["local", "e2b"])
def compute_provider_kind(request):
    """Parameterizes a test across both providers we ship a node for.

    Mirrors the hub's ``test_compute_provider_type`` fixture, minus the
    credentials: the hub boots a real E2B sandbox, which we cannot do in the
    unit tier.
    """
    return request.param


@pytest.fixture
async def any_provider(compute_provider_kind):
    """``(provider, node_id)`` for the local provider AND for E2B.

    The E2B leg is a real ``E2BComputeProvider`` with one seam replaced —
    ``_get_or_boot_sandbox`` returns a :class:`FakeSandbox` instead of calling
    the E2B API. Everything the provider does with the command (prefix
    construction, quoting, ``background``, ``CLICommand`` wiring) still runs.
    What is NOT covered here: sandbox boot, pause/resume, PTY, and filesystem
    ops — those live in ``tests/long_tests`` behind the ``E2B_KEY`` gate.

    ``provider.fake_sandbox`` is attached so a test can inspect the exact
    command string that reached the shell.
    """
    if compute_provider_kind == "local":
        provider = LocalComputeProvider()
        node_id = await provider.create_node("unit-test-node", RuntimeEnvironment(name="unit-test"))
        await provider.startup(node_id)
        try:
            yield provider, node_id
        finally:
            await provider.shutdown(node_id)
        return

    from flow_sdk.compute.providers.e2b import provider as e2b_module
    from tests.unit.fakes.fake_e2b_sandbox import FakeSandbox

    # The provider's __init__ refuses to construct without the e2b SDK. The
    # module imports fine without it (AsyncSandbox is None), so bypass only
    # that guard — the class under test is otherwise untouched.
    provider = object.__new__(e2b_module.E2BComputeProvider)
    ComputeProviderBase = type(provider).__mro__[1]
    ComputeProviderBase.__init__(provider)
    provider._sandboxes = {}
    provider._pty_processes = {}
    provider._keepalive_tasks = {}

    sandbox = FakeSandbox()
    provider.fake_sandbox = sandbox

    async def _fake_boot(_provider_node_id):
        return sandbox

    provider._get_or_boot_sandbox = _fake_boot
    yield provider, "fake-sandbox"


def py_command(script: str, *, unbuffered: bool = False) -> str:
    """A shell command that runs ``script`` under this interpreter. Pass
    ``unbuffered=True`` for line-timely streaming (``python -u``)."""
    flag = " -u" if unbuffered else ""
    return f"{shlex.quote(sys.executable)}{flag} -c {shlex.quote(script)}"


# ---------------------------------------------------------------------------
# Shared Shell/PTY helpers (used by test_shell_proc_interface + test_shell_io_worker)
# ---------------------------------------------------------------------------


def make_shell(**kwargs) -> Shell:
    """A Shell with random id + compute_node_id (no DB, no server)."""
    return Shell(id=str(uuid.uuid4()), compute_node_id=str(uuid.uuid4()), **kwargs)


async def poll_read(shell: Shell, keyword: bytes, timeout: float = 10.0) -> bytes:
    """Poll ``shell.read()`` until *keyword* appears, or raise on timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        out = await shell.read()
        if keyword in out:
            return out
        await asyncio.sleep(0.1)
    out = await shell.read()
    raise TimeoutError(f"{keyword!r} not found within {timeout}s. last output: {out[-200:]!r}")


async def kill_pty(shell: Shell) -> None:
    """Tear down a shell's live PTY, if any."""
    pty = shell.compute_node.get_pty(shell.id) if shell.compute_node_id else None
    if pty:
        await pty.kill()


@pytest.fixture(autouse=True)
def _assets_stay_in_the_sandbox(tmp_path, monkeypatch):
    """No test writes an asset outside its own tmp directory.

    A scope root is a real machine path. Once any test seeds the @local project
    — several do, to establish a genuine precondition — asset creation resolves
    to PROJECT scope and lands under that project's mount, which is ``/tmp``:
    every later test then shares ``/tmp/agentic-assets``. It accumulated 247
    folders on this machine, and a name a snippet reuses ("Notes", "folder_src")
    collides with the folder some earlier RUN left there — which is why the
    failures grew run over run and vanished when a file was run alone.

    So a root that would land outside the pytest tmp tree is redirected into it.
    A root already inside (every fixture that builds its own) is left exactly as
    it is, which is what keeps the tests that assert on their project's mount
    working.
    """
    import flow_sdk.builtin.asset_placement as placement

    real = placement.root_for_scope
    sandbox = Path(tmp_path) / "scope-roots"
    base = str(Path(tempfile.gettempdir()).resolve())

    def root_for_scope(scope, *, project_mount=None, asset_class=None):
        root = real(scope, project_mount=project_mount, asset_class=asset_class)
        if root is None:
            return None
        resolved = Path(root).resolve()
        if str(resolved).startswith(base):
            # Already inside this machine's temp tree — every fixture that builds
            # its own root lands here, including the ones that ASSERT on the path.
            return root
        caged = sandbox / str(scope)
        caged.mkdir(parents=True, exist_ok=True)
        return caged

    monkeypatch.setattr(placement, "root_for_scope", root_for_scope)


@pytest.fixture
def fresh_user_scope(tmp_path, monkeypatch):
    """The user scope rooted at ``tmp_path/home`` for one test. NON-autouse.

    The session shares one home, and a data source is a folder named after its source there: a
    test (or a doc snippet) that reuses a readable name collides with the folder an earlier test
    left. Opt in where names are fixed; the folder goes away with ``tmp_path``.
    """
    import flow_sdk.builtin.asset_placement as placement
    from flow_sdk.assets.placement import Scope

    real = placement.root_for_scope
    home = tmp_path / "home"

    def root_for_scope(scope, *, project_mount=None, asset_class=None):
        return home if scope == Scope.USER else real(scope, project_mount=project_mount)

    monkeypatch.setattr(placement, "root_for_scope", root_for_scope)
    return home


@pytest.fixture
def home(fresh_user_scope):
    """A user scope of this test's own, created — for fences that look assets up by name."""
    fresh_user_scope.mkdir(exist_ok=True)
    return fresh_user_scope


@pytest.fixture
def no_shipped_layers(tmp_path, monkeypatch):
    """Empty the shipped system-prompt layers: ``common`` / ``common_ui`` and the browser driver's own.

    For tests that pin another layer's exact text, or the "nothing to say → write-free"
    contract; where the shipped layers land is ``tests/unit/system_prompt_matrix``'s job.
    """
    from flow_sdk.builtin.agentic_process import system_prompt
    from flow_sdk.core import browser_drivers

    monkeypatch.setattr(system_prompt, "SHIPPED_INSTRUCTIONS_DIR", tmp_path / "no-shipped-layers")
    monkeypatch.setattr(browser_drivers, "instructions_for", lambda name: "")


@pytest.fixture
def mock_driver(monkeypatch, tmp_path):
    """Install the mock worker at the driver-resolution seam: ``mock_driver(behavior, **kw) -> MockDriver``."""
    from tests.utils.mock_worker import MockDriver

    def install(behavior=None, **kw) -> MockDriver:
        driver = MockDriver(tmp_path / "mock-transcripts", behavior=behavior, **kw)
        monkeypatch.setattr("flow_sdk.builtin.agentic_process.agentic_process.get_driver", lambda _t: driver)
        return driver

    return install


@pytest.fixture
def tmp_records_root(tmp_path, monkeypatch):
    """Redirect the records root at every binding site. NON-autouse: files that
    want it opt in with a module-level ``autouse`` wrapper (so it does not apply
    to unrelated unit tests).

    ``set_default_records_data_root`` rebinds only the lambda inside
    ``flow_sdk.fs_store.record``; modules that did ``from … import
    get_default_records_data_root`` keep their own binding, so patch those too.
    """
    orig_root = get_default_records_root()
    orig_data_root = get_default_records_data_root()
    set_default_records_root(tmp_path)
    set_default_records_data_root(tmp_path)
    import flow_sdk.builtin.shell as _shell_mod

    monkeypatch.setattr(
        _shell_mod,
        "get_default_records_data_root",
        lambda: tmp_path,
        raising=False,
    )
    yield tmp_path
    set_default_records_root(orig_root)
    set_default_records_data_root(orig_data_root)


@pytest.fixture
def records_root(tmp_path):
    """The records root alone, at ``tmp_path / "records"``; the data root is left where it is."""
    original = get_default_records_root()
    root = tmp_path / "records"
    set_default_records_root(root)
    yield root
    set_default_records_root(original)


@contextmanager
def _blob_fallback(path: Path):
    """Blob-storage fallback so a blob field saves outside a service context —
    the hook ``get_embedded_storage`` falls back to."""
    from flow_sdk.config import default_service_config
    from flow_sdk.request_context import methods as _ctx
    from flow_sdk.storage.local_fs_driver import LocalStorageDriver

    prev_dev = default_service_config.development
    default_service_config.development = True
    _ctx.set_default_test_storage_fallback(LocalStorageDriver(str(path)))
    try:
        yield
    finally:
        _ctx.set_default_test_storage_fallback(None)
        default_service_config.development = prev_dev


@pytest.fixture
def blob_storage(tmp_path):
    with _blob_fallback(tmp_path / "blobs"):
        yield


@pytest.fixture
def sandbox_env(tmp_path: Path, monkeypatch):
    """A sandbox user home (``tmp_path / "home"``), records root (``tmp_path / "records"``)
    and blob fallback, so the repo-asset walker has a real root to scan. Yields ``tmp_path``."""
    from flow_sdk.instance_settings import reset_instance_settings

    home = tmp_path / "home"
    home.mkdir()
    records = tmp_path / "records"
    records.mkdir()
    orig_root, orig_data = get_default_records_root(), get_default_records_data_root()
    set_default_records_root(records)
    set_default_records_data_root(records)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("FLOW_INSTANCE", "test")
    monkeypatch.setenv("FLOWPAD_TEST_SANDBOX", str(home))
    try:
        with _blob_fallback(records / "blobs"):
            reset_instance_settings()
            yield tmp_path
    finally:
        set_default_records_root(orig_root)
        set_default_records_data_root(orig_data)
        reset_instance_settings()


def write_claude_transcript(proj: Path, sid: str = CLAUDE_SID, *, n_lines: int = 1) -> Path:
    """Write a Claude JSONL transcript of ``n_lines`` user messages under ``proj``.

    ``n_lines=1`` is the cheap resolvable-session case; a large count produces a
    realistically-heavy transcript for parse-cost tests.
    """
    lines = [
        json.dumps(
            {
                "parentUuid": None,
                "isSidechain": False,
                "type": "user",
                "message": {"role": "user", "content": "hello world " * 40 + f" line {i}"},
                "uuid": f"00000000-0000-4000-8000-{i:012d}",
                "timestamp": "2026-04-26T13:12:32.389Z",
                "cwd": "/repo",
                "sessionId": sid,
                "version": "2.1.119",
                "gitBranch": "main",
            }
        )
        for i in range(n_lines)
    ]
    p = proj / f"{sid}.jsonl"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


async def settle_transcript_flushes() -> None:
    """Await every pending transcript flush.

    A delivered transcript routes to a freshly loaded process whose debounced
    flush (``AgenticProcess._flush_transcript_change``) the test holds no
    handle to; the task name is the only stable way to find it.
    """
    import asyncio

    await asyncio.gather(*(t for t in asyncio.all_tasks() if t.get_name().startswith("ap-flush-")))


@pytest.fixture
def claude_projects(tmp_path, monkeypatch) -> Path:
    """A tmp ``claude_projects_dir`` (get_instance_settings patched); returns the project dir.

    Pair with :func:`write_claude_transcript` to drop a resolvable session under it.
    """
    proj = tmp_path / "-repo"
    proj.mkdir()
    monkeypatch.setattr(
        _claude_sessions,
        "get_instance_settings",
        lambda: SimpleNamespace(claude_projects_dir=tmp_path),
    )
    return proj


@pytest.fixture
def worker_session_stores(claude_projects, tmp_path, monkeypatch):
    """Isolated session stores for all four workers: Claude (``claude_repo``, the
    ``claude_projects`` dir), Codex and Copilot (under ``settings``), OpenCode (``opencode_db``)."""
    from flow_sdk.instance_settings import get_instance_settings, reset_instance_settings

    from .test_opencode_live_transcript_freshness import _make_store

    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("FLOWPAD_COPILOT_HOME", str(tmp_path / "copilot"))
    monkeypatch.setenv("FLOWPAD_TEST_SANDBOX", str(tmp_path / "sandbox"))
    reset_instance_settings()
    opencode_db = tmp_path / "opencode.db"
    _make_store(opencode_db)
    monkeypatch.setattr(
        "flow_sdk.builtin.agentic_process.cli_drivers.opencode.session_history.opencode_db_path",
        lambda: opencode_db,
    )
    yield SimpleNamespace(claude_repo=claude_projects, settings=get_instance_settings(), opencode_db=opencode_db)
    reset_instance_settings()


@pytest.fixture(autouse=True)
def _path_is_restored(monkeypatch):
    """Every test ends with the PATH it started with: a capability sweep adopts the login shell's."""
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))


@pytest.fixture
def unarmed_box():
    """An UNARMED box, which signs in without the gate secret; an armed one refuses.
    Another test may have left this instance's local gate token; set it aside and put it back."""
    from flow_sdk.instance_settings import cookie_gate

    path = cookie_gate._token_path()
    saved = path.read_bytes() if path.exists() else None
    cookie_gate.clear_cookie_gate()
    yield
    if saved is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(saved)


@pytest.fixture(autouse=True)
def _clean_activity_monitor():
    """Empty the activity monitor around every unit test.

    ``ActivityProgressMonitor`` is a process-global singleton, so an activity a test leaves
    running is visible to every test after it — and six activity test modules had each
    grown their own copy of this fixture, which is the point at which it stops being a
    coincidence. Clearing is a dict clear on an empty map for the tests that never touch
    it, so it costs nothing to make it the default.
    """
    from flow_sdk.activity import monitor

    monitor.clear()
    yield
    monitor.clear()


@pytest.fixture
def isolated_kinds(monkeypatch):
    """The kinds a test's shapes register live for that test only. A docs page run in order declares
    the same kind more than once, as a reader re-running a cell would, and a kind names exactly one shape."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry
    from flow_sdk.schema.data_spec import declared

    for attr in ("_kinds", "_kind_of_shape"):
        monkeypatch.setattr(SchemaRegistry, attr, getattr(SchemaRegistry, attr).copy())
    # Folder-defined kinds remember what they built and that the shipped ones are loaded. Restoring
    # the registry without restoring that memory leaves a later test with a latch that says
    # "loaded" over a registry that no longer holds them ("kind 'navigation.map' is not registered").
    for attr in ("_READ", "_PENDING", "_OWNER", "_BUILT", "_ERRORS"):
        monkeypatch.setattr(declared, attr, getattr(declared, attr).copy())
    monkeypatch.setattr(declared, "_shipped_loaded", declared._shipped_loaded)


from tests.utils.decision_double import decision_double  # noqa: E402, F401 — the doubled Decision API, a fixture


@pytest.fixture(autouse=True)
def _restore_data_drivers():
    """A test's fake data drivers (``DataDriver.register``) must not outlive it: a later
    ``flow source list`` lists every registered driver and fails on a fake one."""
    from flow_sdk.ingest.driver_runtime import DRIVERS

    DRIVERS.ensure()  # the shipped drivers load lazily: take the snapshot with them in it
    saved = dict(DRIVERS._items)
    yield
    DRIVERS._items.clear()
    DRIVERS._items.update(saved)


@pytest.fixture
def owner(monkeypatch):
    """The local user the Stream Inbox belongs to, as the tests' own."""
    from flow_sdk.api.api_types.identifier import mint_uuid
    from flow_sdk.fs_store.type_id import TypeId

    local = TypeId(f"user-{mint_uuid()}")

    async def default_owner():
        return local

    monkeypatch.setattr("flow_sdk.stream_inbox.projection.default_owner", default_owner)
    return str(local)
